# -*- coding: utf-8 -*-
"""
UNILAG Library Authentication, Cybersecurity, Email Alerts & Activity Monitoring
Python 3.6.9+ stdlib-only (sqlite3, hashlib, hmac, smtplib, email, secrets/os.urandom).
"""

import base64
import datetime
import email.mime.multipart
import email.mime.text
import hashlib
import hmac
import html
import json
import os
import random
import re
import smtplib
import sqlite3
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, 'data')
CONFIG_FILE = os.path.join(DATA_DIR, 'ogbon_config.json')
DB_FILE = os.path.join(DATA_DIR, 'unilag_auth.db')

DB_LOCK = threading.RLock()
RATE_LOCK = threading.Lock()
_RATE_BUCKETS = {}

UNILAG_FACULTIES = [
    'Architecture',
    'Arts',
    'Basic Clinical Sciences',
    'Basic Medical Sciences',
    'Clinical Sciences',
    'Communication & Media Studies',
    'Computing & Informatics',
    'Creative Arts',
    'Dental Sciences',
    'Education',
    'Engineering',
    'Environmental Sciences',
    'Health Professions',
    'Law',
    'Life Sciences',
    'Management Sciences',
    'Pharmacy',
    'Physical & Earth Sciences',
    'Social Sciences'
]

EMAIL_RE = re.compile(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}$')
MATRIC_RE = re.compile(r'^[a-zA-Z0-9/\-]{4,32}$')


def _now_iso():
    return datetime.datetime.utcnow().isoformat() + 'Z'


def _load_config():
    cfg = {}
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            cfg = {}
    # Ensure a persistent HMAC signing secret exists in ogbon_config.json
    if not cfg.get('auth_secret'):
        cfg['auth_secret'] = base64.b64encode(os.urandom(32)).decode('ascii')
        try:
            if not os.path.exists(DATA_DIR):
                os.makedirs(DATA_DIR)
            with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
                json.dump(cfg, f, indent=2)
        except Exception:
            pass
    return cfg


def _get_secret():
    cfg = _load_config()
    sec = os.environ.get('UNILAG_AUTH_SECRET') or cfg.get('auth_secret') or 'unilag-lib-fallback-secret'
    return sec.encode('utf-8')


def _get_conn():
    if not os.path.exists(DATA_DIR):
        os.makedirs(DATA_DIR)
    conn = sqlite3.connect(DB_FILE, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA journal_mode=WAL;')
        conn.execute('PRAGMA foreign_keys=ON;')
    except Exception:
        pass
    return conn


def init_db():
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    matric_number TEXT DEFAULT '',
                    faculty TEXT DEFAULT '',
                    institution TEXT DEFAULT '',
                    purpose TEXT DEFAULT '',
                    account_type TEXT NOT NULL DEFAULT 'EXTERNAL',
                    password_hash TEXT NOT NULL,
                    password_salt TEXT NOT NULL,
                    is_verified INTEGER NOT NULL DEFAULT 0,
                    verify_code_hash TEXT DEFAULT '',
                    verify_expires_at REAL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ACTIVE',
                    failed_attempts INTEGER NOT NULL DEFAULT 0,
                    locked_until REAL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    last_login_at TEXT DEFAULT '',
                    last_ip TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    csrf_token TEXT NOT NULL,
                    ip_address TEXT DEFAULT '',
                    user_agent TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS activity_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER,
                    user_email TEXT DEFAULT '',
                    user_name TEXT DEFAULT '',
                    matric_number TEXT DEFAULT '',
                    account_type TEXT DEFAULT 'GUEST',
                    action TEXT NOT NULL,
                    page TEXT DEFAULT '',
                    detail TEXT DEFAULT '',
                    ip_address TEXT DEFAULT '',
                    user_agent TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS used_challenges (
                    nonce TEXT PRIMARY KEY,
                    used_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS saved_chats (
                    id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    mode TEXT DEFAULT 'auto',
                    messages_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_logs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_users_type ON users(account_type);
                CREATE INDEX IF NOT EXISTS idx_saved_chats_user ON saved_chats(user_id, updated_at DESC);
            """)
            # Safe schema migration for existing DBs
            cols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
            if 'institution' not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN institution TEXT DEFAULT ''")
            if 'purpose' not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN purpose TEXT DEFAULT ''")
            conn.commit()
        finally:
            conn.close()


init_db()


# ---------------------------------------------------------------------------
# Rate Limiting & Cryptographic Helpers
# ---------------------------------------------------------------------------

def check_rate_limit(bucket, key, max_requests=20, window_seconds=60):
    """Thread-safe sliding-window rate limiter. Returns (allowed_bool, retry_after_sec)."""
    now = time.time()
    bkey = (bucket, str(key or 'unknown'))
    with RATE_LOCK:
        arr = _RATE_BUCKETS.get(bkey, [])
        cutoff = now - window_seconds
        arr = [t for t in arr if t > cutoff]
        if len(arr) >= max_requests:
            retry_after = max(1, int(window_seconds - (now - arr[0])))
            _RATE_BUCKETS[bkey] = arr
            return False, retry_after
        arr.append(now)
        _RATE_BUCKETS[bkey] = arr
        # Prevent unbounded memory growth
        if len(_RATE_BUCKETS) > 4000:
            stale = [k for k, v in list(_RATE_BUCKETS.items()) if not v or (now - v[-1]) > 600]
            for k in stale:
                _RATE_BUCKETS.pop(k, None)
    return True, 0


def _hash_password(password, salt_hex=None):
    if not salt_hex:
        salt_bytes = os.urandom(32)
        salt_hex = salt_bytes.hex()
    else:
        salt_bytes = bytes.fromhex(salt_hex)
    dk = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt_bytes, 200000)
    return dk.hex(), salt_hex


def _verify_password(password, stored_hash, salt_hex):
    cand_hash, _ = _hash_password(password, salt_hex)
    return hmac.compare_digest(cand_hash, stored_hash)


def _sha256_hex(text):
    return hashlib.sha256((text or '').encode('utf-8')).hexdigest()


def is_unilag_email(email_addr):
    em = (email_addr or '').strip().lower()
    if '@' not in em:
        return False
    domain = em.split('@', 1)[1]
    return domain in ('unilag.edu.ng', 'live.unilag.edu.ng', 'students.unilag.edu.ng') or domain.endswith('.unilag.edu.ng')


def _validate_password_strength(pw):
    if not pw or len(pw) < 8:
        return 'Password must be at least 8 characters long.'
    if len(pw) > 128:
        return 'Password is too long.'
    if not re.search(r'[A-Z]', pw):
        return 'Password must include at least one uppercase letter.'
    if not re.search(r'[a-z]', pw):
        return 'Password must include at least one lowercase letter.'
    if not re.search(r'[0-9]', pw):
        return 'Password must include at least one number.'
    return None


# ---------------------------------------------------------------------------
# Human Verification (Stateless HMAC + Single-Use Nonce + SVG Visual + Honeypot + Timing)
# ---------------------------------------------------------------------------

def create_human_challenge():
    """Create a human-only SVG challenge signed with server HMAC and 5-minute TTL."""
    nonce = os.urandom(12).hex()
    issued_at = int(time.time())
    kind = random.choice(['add', 'sub', 'mul'])
    if kind == 'add':
        a = random.randint(4, 19)
        b = random.randint(3, 15)
        prompt = '{0} + {1} = ?'.format(a, b)
        ans = str(a + b)
    elif kind == 'sub':
        a = random.randint(12, 29)
        b = random.randint(2, 11)
        prompt = '{0} - {1} = ?'.format(a, b)
        ans = str(a - b)
    else:
        a = random.randint(2, 9)
        b = random.randint(2, 7)
        prompt = '{0} x {1} = ?'.format(a, b)
        ans = str(a * b)

    ans_hash = hmac.new(_get_secret(), (nonce + ':' + ans.strip().lower()).encode('utf-8'), hashlib.sha256).hexdigest()
    payload_str = '{0}|{1}|{2}'.format(nonce, issued_at, ans_hash)
    sig = hmac.new(_get_secret(), payload_str.encode('utf-8'), hashlib.sha256).hexdigest()
    token = base64.urlsafe_b64encode((payload_str + '|' + sig).encode('utf-8')).decode('ascii')

    # Render an SVG image with subtle distortion lines so naive scrapers cannot just grab raw text
    y1 = random.randint(10, 38)
    y2 = random.randint(10, 38)
    rot = random.randint(-4, 4)
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="190" height="48" viewBox="0 0 190 48">'
        '<rect width="190" height="48" rx="8" fill="#F7F3E9" stroke="#D9CEB4"/>'
        '<line x1="8" y1="{y1}" x2="182" y2="{y2}" stroke="#C59B27" stroke-opacity="0.45" stroke-width="1.5"/>'
        '<line x1="12" y1="{y2}" x2="178" y2="{y1}" stroke="#6C0000" stroke-opacity="0.22" stroke-width="1.2"/>'
        '<text x="95" y="31" text-anchor="middle" font-family="IBM Plex Mono, monospace" '
        'font-size="20" font-weight="700" fill="#6C0000" transform="rotate({rot} 95 24)">{txt}</text>'
        '</svg>'
    ).format(y1=y1, y2=y2, rot=rot, txt=html.escape(prompt))
    svg_b64 = 'data:image/svg+xml;base64,' + base64.b64encode(svg.encode('utf-8')).decode('ascii')

    return {
        'challenge_token': token,
        'svg_data_uri': svg_b64,
        'expires_in': 300
    }


def verify_human_challenge(token, answer, honeypot='', ip_address='', user_agent=''):
    """Verify honeypot, minimum human fill time, HMAC integrity, TTL, single-use nonce, and answer."""
    if str(honeypot or '').strip():
        log_activity(None, '', '', '', 'GUEST', 'BOT_BLOCKED', 'login.html', 'Honeypot field filled', ip_address, user_agent)
        return False, 'Automated submission detected.'

    if not token or not str(answer or '').strip():
        return False, 'Please complete the human verification challenge.'

    try:
        decoded = base64.urlsafe_b64decode(str(token).encode('ascii')).decode('utf-8')
        nonce, issued_str, ans_hash, sig = decoded.split('|')
        issued_at = int(issued_str)
    except Exception:
        log_activity(None, '', '', '', 'GUEST', 'BOT_BLOCKED', 'login.html', 'Malformed challenge token', ip_address, user_agent)
        return False, 'Invalid verification challenge. Please refresh and try again.'

    payload_str = '{0}|{1}|{2}'.format(nonce, issued_at, ans_hash)
    expected_sig = hmac.new(_get_secret(), payload_str.encode('utf-8'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected_sig, sig):
        log_activity(None, '', '', '', 'GUEST', 'BOT_BLOCKED', 'login.html', 'Tampered challenge signature', ip_address, user_agent)
        return False, 'Challenge signature invalid. Please reload challenge.'

    now = time.time()
    age = now - issued_at
    if age > 300:
        return False, 'Verification challenge expired. Please click Refresh Challenge.'
    if age < 1.2:
        log_activity(None, '', '', '', 'GUEST', 'BOT_BLOCKED', 'login.html', 'Instant bot submit ({0:.2f}s)'.format(age), ip_address, user_agent)
        return False, 'Submission was too fast. Please verify you are human and try again.'

    # Enforce single-use nonce (anti-replay)
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute('DELETE FROM used_challenges WHERE used_at < ?', (now - 3600,))
            row = conn.execute('SELECT nonce FROM used_challenges WHERE nonce = ?', (nonce,)).fetchone()
            if row:
                log_activity(None, '', '', '', 'GUEST', 'BOT_BLOCKED', 'login.html', 'Challenge nonce replay attempt', ip_address, user_agent)
                return False, 'This verification challenge was already used. Please request a new one.'
            conn.execute('INSERT INTO used_challenges(nonce, used_at) VALUES (?, ?)', (nonce, now))
            conn.commit()
        finally:
            conn.close()

    supplied_hash = hmac.new(_get_secret(), (nonce + ':' + str(answer).strip().lower()).encode('utf-8'), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(supplied_hash, ans_hash):
        return False, 'Incorrect human verification answer. Please try a new challenge.'

    return True, 'OK'


# ---------------------------------------------------------------------------
# UNILAG Library Official Email Notifications (Gmail SMTP SSL)
# ---------------------------------------------------------------------------

def send_library_email(to_email, subject, plain_body, html_body=None):
    """Send an official University of Lagos Library email via Gmail SMTP SSL."""
    cfg = _load_config()
    smtp_host = cfg.get('smtp_host', 'smtp.gmail.com')
    smtp_port = int(cfg.get('smtp_port', 465))
    smtp_user = (os.environ.get('UNILAG_SMTP_USER') or cfg.get('smtp_user', '')).strip()
    smtp_pass = (os.environ.get('UNILAG_SMTP_APP_PASSWORD') or cfg.get('smtp_app_password', '')).replace(' ', '').strip()

    if not smtp_user or not smtp_pass:
        return False, 'SMTP credentials not configured'
    if not EMAIL_RE.match(str(to_email or '').strip()):
        return False, 'Invalid recipient email address'

    msg = email.mime.multipart.MIMEMultipart('alternative')
    msg['Subject'] = subject
    msg['From'] = 'University of Lagos Library <{0}>'.format(smtp_user)
    msg['To'] = to_email.strip()

    msg.attach(email.mime.text.MIMEText(plain_body, 'plain', 'utf-8'))
    if not html_body:
        html_body = (
            '<div style="font-family:Inter,Arial,sans-serif;max-width:600px;margin:0 auto;border:1px solid #e5dfd3;border-radius:12px;overflow:hidden;">'
            '<div style="background:#6C0000;color:#fff;padding:18px 24px;border-bottom:3px solid #C59B27;">'
            '<strong style="font-size:18px;">University of Lagos Library</strong><br>'
            '<span style="font-size:12px;color:#F7E5AE;">Akoka, Yaba, Lagos &bull; Official Portal Notification</span>'
            '</div>'
            '<div style="padding:22px 24px;color:#1e1916;font-size:14px;line-height:1.6;">'
            '{body}'
            '</div>'
            '<div style="background:#F7F4EC;padding:12px 24px;font-size:11.5px;color:#6b6058;border-top:1px solid #e5dfd3;">'
            'University of Lagos Main Library, P.M.B 1012, Akoka, Lagos &bull; library@unilag.edu.ng'
            '</div></div>'
        ).format(body='<p>' + html.escape(plain_body).replace('\n\n', '</p><p>').replace('\n', '<br>') + '</p>')
    msg.attach(email.mime.text.MIMEText(html_body, 'html', 'utf-8'))

    try:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
            server.login(smtp_user, smtp_pass)
            server.sendmail(smtp_user, [to_email.strip()], msg.as_string())
        return True, 'Sent'
    except Exception as ex:
        return False, str(ex)


def _send_email_async(to_email, subject, plain_body, html_body=None):
    t = threading.Thread(target=send_library_email, args=(to_email, subject, plain_body, html_body), daemon=True)
    t.start()


# ---------------------------------------------------------------------------
# Activity Logging & Storage Pruning
# ---------------------------------------------------------------------------

def log_activity(user_id, user_email, user_name, matric_number, account_type,
                 action, page='', detail='', ip_address='', user_agent=''):
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute(
                """INSERT INTO activity_logs
                   (user_id, user_email, user_name, matric_number, account_type, action, page, detail, ip_address, user_agent, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    user_id,
                    str(user_email or '')[:160],
                    str(user_name or '')[:120],
                    str(matric_number or '')[:40],
                    str(account_type or 'GUEST')[:20],
                    str(action or 'EVENT')[:40],
                    str(page or '')[:120],
                    str(detail or '')[:300],
                    str(ip_address or '')[:64],
                    str(user_agent or '')[:180],
                    _now_iso()
                )
            )
            # Keep DB compact: cap at latest 5,000 rows
            conn.execute(
                "DELETE FROM activity_logs WHERE id NOT IN (SELECT id FROM activity_logs ORDER BY id DESC LIMIT 5000)"
            )
            conn.commit()
        except Exception:
            pass
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# User Registration, Verification, Login & Session Management
# ---------------------------------------------------------------------------

def signup_user(full_name, email_addr, matric_number, faculty, password,
                challenge_token, challenge_answer, honeypot='', ip_address='', user_agent='',
                signup_type='auto', institution='', purpose=''):
    ok_rl, retry = check_rate_limit('auth_signup', ip_address, max_requests=6, window_seconds=300)
    if not ok_rl:
        log_activity(None, email_addr, full_name, matric_number, 'GUEST', 'RATE_LIMITED', 'login.html', 'Signup rate limit hit', ip_address, user_agent)
        return {'error': 'Too many sign-up attempts. Please try again in {0} seconds.'.format(retry)}, 429

    ok_human, msg_human = verify_human_challenge(challenge_token, challenge_answer, honeypot, ip_address, user_agent)
    if not ok_human:
        return {'error': msg_human}, 403

    name = re.sub(r'\s+', ' ', str(full_name or '').strip())
    em = str(email_addr or '').strip().lower()
    matric = str(matric_number or '').strip().upper()
    fac = str(faculty or '').strip()
    inst = re.sub(r'\s+', ' ', str(institution or '').strip())[:120]
    purp = re.sub(r'\s+', ' ', str(purpose or '').strip())[:200]
    stype = str(signup_type or 'auto').strip().lower()

    if len(name) < 2 or len(name) > 100:
        return {'error': 'Please enter your full name (2-100 characters).'}, 400
    if not EMAIL_RE.match(em):
        return {'error': 'Please enter a valid email address.'}, 400

    pw_err = _validate_password_strength(password)
    if pw_err:
        return {'error': pw_err}, 400

    unilag = is_unilag_email(em)
    if stype == 'unilag' and not unilag:
        return {'error': 'Please use an official UNILAG email (@unilag.edu.ng or @live.unilag.edu.ng) here, or switch to the External / Visitor Sign Up tab.'}, 400
    if stype == 'external' and unilag:
        return {'error': 'You entered a UNILAG institutional email. Please register on the UNILAG Student / Staff Sign Up tab.'}, 400

    account_type = 'UNILAG' if unilag else 'EXTERNAL'
    if unilag:
        if not matric or not MATRIC_RE.match(matric):
            return {'error': 'UNILAG students and staff must provide a valid Matric Number or Staff ID.'}, 400
        inst = 'University of Lagos'
    else:
        if matric and not MATRIC_RE.match(matric):
            return {'error': 'ID / reference format contains invalid characters.'}, 400
        if not inst:
            inst = 'External / Independent Patron'

    pw_hash, salt_hex = _hash_password(password)
    verify_code = '{0:06d}'.format(random.randint(100000, 999999))
    verify_hash = _sha256_hex(em + ':' + verify_code)
    verify_exp = time.time() + 900  # 15 minutes

    with DB_LOCK:
        conn = _get_conn()
        try:
            existing = conn.execute('SELECT id FROM users WHERE email = ?', (em,)).fetchone()
            if existing:
                return {'error': 'An account with this email already exists. Please sign in.'}, 409
            cur = conn.execute(
                """INSERT INTO users
                   (full_name, email, matric_number, faculty, institution, purpose, account_type,
                    password_hash, password_salt, is_verified, verify_code_hash, verify_expires_at,
                    status, created_at, last_ip)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'ACTIVE', ?, ?)""",
                (name, em, matric, fac, inst, purp, account_type, pw_hash, salt_hex, verify_hash, verify_exp, _now_iso(), ip_address)
            )
            uid = cur.lastrowid
            conn.commit()
        finally:
            conn.close()

    log_activity(
        uid, em, name, matric, account_type,
        'SIGNUP_UNILAG' if unilag else 'SIGNUP_EXTERNAL',
        'login.html',
        'New {0} account ({1})'.format(account_type, fac if unilag else inst),
        ip_address, user_agent
    )

    # Send verification code via UNILAG Library Mail
    notice_line = (
        'Your email is recognized as an official University of Lagos account.'
        if unilag else
        'Note: Because you signed up with a non-UNILAG email address, your account has been placed on the External / Guest Patron Registry for library oversight.'
    )
    plain = (
        'Hello {0},\n\n'
        'Welcome to the University of Lagos Library Digital Portal & Ogbon AI.\n\n'
        'Your 6-digit email verification code is: {1}\n'
        '(This code expires in 15 minutes.)\n\n'
        '{2}\n\n'
        'If you did not create this account, please ignore this email or contact library@unilag.edu.ng.'
    ).format(name, verify_code, notice_line)
    _send_email_async(em, 'UNILAG Library — Email Verification Code ({0})'.format(verify_code), plain)

    return {
        'success': True,
        'requires_verification': True,
        'account_type': account_type,
        'email': em,
        'message': (
            'Account created! A 6-digit verification code has been sent to {0} from library@unilag.edu.ng.'
        ).format(em)
    }, 201


def verify_email_code(email_addr, code, ip_address='', user_agent=''):
    em = str(email_addr or '').strip().lower()
    cd = str(code or '').strip()
    if not em or not cd:
        return {'error': 'Email and 6-digit verification code are required.'}, 400

    with DB_LOCK:
        conn = _get_conn()
        try:
            user = conn.execute('SELECT * FROM users WHERE email = ?', (em,)).fetchone()
            if not user:
                return {'error': 'Account not found.'}, 404
            if user['is_verified']:
                return {'success': True, 'message': 'Email is already verified. You can sign in now.'}, 200
            if time.time() > float(user['verify_expires_at'] or 0):
                return {'error': 'Verification code expired. Please request a new code.'}, 400
            expected = _sha256_hex(em + ':' + cd)
            if not hmac.compare_digest(expected, user['verify_code_hash'] or ''):
                return {'error': 'Invalid verification code.'}, 400
            conn.execute('UPDATE users SET is_verified = 1, verify_code_hash = "" WHERE id = ?', (user['id'],))
            conn.commit()
        finally:
            conn.close()

    log_activity(user['id'], em, user['full_name'], user['matric_number'], user['account_type'], 'EMAIL_VERIFIED', 'login.html', 'Email verified via 6-digit OTP', ip_address, user_agent)
    return {'success': True, 'message': 'Email verified successfully! You may now sign in.'}, 200


def resend_verification_code(email_addr, ip_address='', user_agent=''):
    em = str(email_addr or '').strip().lower()
    ok_rl, retry = check_rate_limit('email_resend', em or ip_address, max_requests=3, window_seconds=300)
    if not ok_rl:
        return {'error': 'Please wait {0} seconds before requesting another code.'.format(retry)}, 429

    verify_code = '{0:06d}'.format(random.randint(100000, 999999))
    verify_hash = _sha256_hex(em + ':' + verify_code)
    verify_exp = time.time() + 900

    with DB_LOCK:
        conn = _get_conn()
        try:
            user = conn.execute('SELECT * FROM users WHERE email = ?', (em,)).fetchone()
            if not user:
                return {'error': 'Account not found.'}, 404
            if user['is_verified']:
                return {'success': True, 'message': 'This email is already verified.'}, 200
            conn.execute('UPDATE users SET verify_code_hash = ?, verify_expires_at = ? WHERE id = ?', (verify_hash, verify_exp, user['id']))
            conn.commit()
        finally:
            conn.close()

    plain = (
        'Hello {0},\n\nYour new UNILAG Library verification code is: {1}\n'
        'This code expires in 15 minutes.'
    ).format(user['full_name'], verify_code)
    _send_email_async(em, 'UNILAG Library — New Verification Code ({0})'.format(verify_code), plain)
    return {'success': True, 'message': 'A new verification code has been sent to {0}.'.format(em)}, 200


def login_user(email_addr, password, challenge_token, challenge_answer, honeypot='', ip_address='', user_agent=''):
    ok_rl, retry = check_rate_limit('auth_login', ip_address, max_requests=12, window_seconds=300)
    if not ok_rl:
        return {'error': 'Too many login attempts from this network. Retry in {0}s.'.format(retry)}, 429, None

    ok_human, msg_human = verify_human_challenge(challenge_token, challenge_answer, honeypot, ip_address, user_agent)
    if not ok_human:
        return {'error': msg_human}, 403, None

    em = str(email_addr or '').strip().lower()
    if not EMAIL_RE.match(em) or not password:
        return {'error': 'Invalid email or password.'}, 401, None

    now = time.time()
    with DB_LOCK:
        conn = _get_conn()
        try:
            user = conn.execute('SELECT * FROM users WHERE email = ?', (em,)).fetchone()
            if not user:
                log_activity(None, em, '', '', 'GUEST', 'LOGIN_FAILED', 'login.html', 'Unknown email login attempt', ip_address, user_agent)
                return {'error': 'Invalid email or password.'}, 401, None

            if user['status'] == 'SUSPENDED':
                log_activity(user['id'], em, user['full_name'], user['matric_number'], user['account_type'], 'LOGIN_BLOCKED', 'login.html', 'Suspended account login attempt', ip_address, user_agent)
                return {'error': 'This account has been suspended. Contact library@unilag.edu.ng.'}, 403, None

            if float(user['locked_until'] or 0) > now:
                mins = max(1, int((float(user['locked_until']) - now) / 60))
                return {'error': 'Account temporarily locked after repeated failed logins. Try again in {0} min.'.format(mins)}, 423, None

            if not _verify_password(password, user['password_hash'], user['password_salt']):
                fails = int(user['failed_attempts'] or 0) + 1
                lock_until = (now + 900) if fails >= 5 else 0
                conn.execute('UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?', (fails, lock_until, user['id']))
                conn.commit()
                if fails >= 5:
                    log_activity(user['id'], em, user['full_name'], user['matric_number'], user['account_type'], 'LOCKOUT_TRIGGERED', 'login.html', '5 failed passwords; locked 15m', ip_address, user_agent)
                    alert_plain = (
                        'Security Alert — University of Lagos Library Portal\n\n'
                        'Hello {0},\n\n'
                        'We detected 5 consecutive failed sign-in attempts on your account ({1}) from IP {2} at {3}.\n'
                        'For your protection, your account has been temporarily locked for 15 minutes.\n\n'
                        'If this was not you, please contact UNILAG Library Systems Support immediately at library@unilag.edu.ng.'
                    ).format(user['full_name'], em, ip_address or 'Unknown', _now_iso())
                    _send_email_async(em, 'Security Alert: Failed Sign-In Attempts on Your UNILAG Library Account', alert_plain)
                    return {'error': 'Account locked for 15 minutes after 5 failed attempts. A security alert has been emailed to you.'}, 423, None
                log_activity(user['id'], em, user['full_name'], user['matric_number'], user['account_type'], 'LOGIN_FAILED', 'login.html', 'Bad password ({0}/5)'.format(fails), ip_address, user_agent)
                return {'error': 'Invalid email or password.'}, 401, None

            # Password valid!
            if not user['is_verified']:
                return {
                    'error': 'Please verify your email address first using the 6-digit code sent to ' + em,
                    'requires_verification': True,
                    'email': em
                }, 403, None

            raw_token = base64.urlsafe_b64encode(os.urandom(32)).decode('ascii').rstrip('=')
            token_hash = _sha256_hex(raw_token)
            csrf_tok = os.urandom(16).hex()
            expires = now + (7 * 86400)

            conn.execute(
                'UPDATE users SET failed_attempts = 0, locked_until = 0, last_login_at = ?, last_ip = ? WHERE id = ?',
                (_now_iso(), ip_address, user['id'])
            )
            conn.execute(
                """INSERT INTO sessions (token_hash, user_id, csrf_token, ip_address, user_agent, created_at, expires_at, revoked)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
                (token_hash, user['id'], csrf_tok, ip_address, str(user_agent or '')[:180], _now_iso(), expires)
            )
            conn.commit()
        finally:
            conn.close()

    log_activity(user['id'], em, user['full_name'], user['matric_number'], user['account_type'], 'LOGIN_SUCCESS', 'login.html', 'Signed in successfully', ip_address, user_agent)
    return {
        'success': True,
        'csrf_token': csrf_tok,
        'user': {
            'id': user['id'],
            'full_name': user['full_name'],
            'email': user['email'],
            'matric_number': user['matric_number'],
            'faculty': user['faculty'],
            'account_type': user['account_type']
        }
    }, 200, raw_token


def get_user_from_cookie_header(cookie_header):
    """Parse unilag_session cookie and return active user dict or None."""
    if not cookie_header:
        return None
    raw_token = None
    for part in str(cookie_header).split(';'):
        kv = part.strip().split('=', 1)
        if len(kv) == 2 and kv[0].strip() == 'unilag_session':
            raw_token = kv[1].strip()
            break
    if not raw_token:
        return None
    token_hash = _sha256_hex(raw_token)
    now = time.time()
    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute(
                """SELECT u.id, u.full_name, u.email, u.matric_number, u.faculty, u.account_type, u.status,
                          s.csrf_token, s.expires_at, s.revoked
                   FROM sessions s JOIN users u ON u.id = s.user_id
                   WHERE s.token_hash = ?""",
                (token_hash,)
            ).fetchone()
            if not row or row['revoked'] or float(row['expires_at']) < now or row['status'] == 'SUSPENDED':
                return None
            return {
                'id': row['id'],
                'full_name': row['full_name'],
                'email': row['email'],
                'matric_number': row['matric_number'],
                'faculty': row['faculty'],
                'account_type': row['account_type'],
                'csrf_token': row['csrf_token']
            }
        finally:
            conn.close()


def logout_cookie(cookie_header, ip_address='', user_agent=''):
    if not cookie_header:
        return
    raw_token = None
    for part in str(cookie_header).split(';'):
        kv = part.strip().split('=', 1)
        if len(kv) == 2 and kv[0].strip() == 'unilag_session':
            raw_token = kv[1].strip()
            break
    if not raw_token:
        return
    token_hash = _sha256_hex(raw_token)
    user = get_user_from_cookie_header(cookie_header)
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute('UPDATE sessions SET revoked = 1 WHERE token_hash = ?', (token_hash,))
            conn.commit()
        finally:
            conn.close()
    if user:
        log_activity(user['id'], user['email'], user['full_name'], user['matric_number'], user['account_type'], 'LOGOUT', 'login.html', 'Signed out', ip_address, user_agent)


# ---------------------------------------------------------------------------
# User Saved Chats (Strict Per-User Quota: Max 15 Chats / Compact Storage)
# ---------------------------------------------------------------------------

def save_user_chat(user_id, chat_id, title, mode, messages):
    if not user_id:
        return {'error': 'Sign in required to sync conversations.'}, 401
    cid = re.sub(r'[^a-zA-Z0-9_\-]', '', str(chat_id or '').strip())[:48] or ('chat_' + os.urandom(6).hex())
    clean_title = re.sub(r'\s+', ' ', str(title or 'Untitled Chat').strip())[:90] or 'Untitled Chat'
    trimmed = []
    for m in (messages or [])[-24:]:
        if isinstance(m, dict) and m.get('role') in ('user', 'assistant'):
            trimmed.append({
                'role': m['role'],
                'content': str(m.get('content', ''))[:3000],
                'html': str(m.get('html', ''))[:4500],
                'tools': m.get('tools') or [],
                'sources': (m.get('sources') or [])[:6],
                'elapsed_ms': m.get('elapsed_ms', 0)
            })
    raw_json = json.dumps(trimmed, ensure_ascii=False)
    if len(raw_json.encode('utf-8')) > 65536:
        raw_json = json.dumps(trimmed[-10:], ensure_ascii=False)

    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute(
                """INSERT INTO saved_chats (id, user_id, title, mode, messages_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET title=excluded.title, mode=excluded.mode,
                   messages_json=excluded.messages_json, updated_at=excluded.updated_at
                   WHERE saved_chats.user_id = excluded.user_id""",
                (cid, user_id, clean_title, str(mode or 'auto')[:20], raw_json, _now_iso())
            )
            # Strict quota: keep at most 15 most recent saved chats per user
            conn.execute(
                """DELETE FROM saved_chats WHERE user_id = ? AND id NOT IN (
                     SELECT id FROM saved_chats WHERE user_id = ? ORDER BY updated_at DESC LIMIT 15
                   )""",
                (user_id, user_id)
            )
            conn.commit()
        finally:
            conn.close()
    return {'success': True, 'id': cid}, 200


def list_user_chats(user_id):
    if not user_id:
        return []
    with DB_LOCK:
        conn = _get_conn()
        try:
            rows = conn.execute(
                'SELECT id, title, mode, messages_json, updated_at FROM saved_chats WHERE user_id = ? ORDER BY updated_at DESC LIMIT 15',
                (user_id,)
            ).fetchall()
            out = []
            for r in rows:
                try:
                    msgs = json.loads(r['messages_json'])
                except Exception:
                    msgs = []
                out.append({
                    'id': r['id'],
                    'title': r['title'],
                    'mode': r['mode'],
                    'updated_at': r['updated_at'],
                    'messages': msgs
                })
            return out
        finally:
            conn.close()


def delete_user_chat(user_id, chat_id):
    if not user_id:
        return {'error': 'Sign in required.'}, 401
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute('DELETE FROM saved_chats WHERE id = ? AND user_id = ?', (str(chat_id or ''), user_id))
            conn.commit()
        finally:
            conn.close()
    return {'success': True}, 200


# ---------------------------------------------------------------------------
# Admin Monitoring APIs (Separate UNILAG vs External Lists + Activity Feed)
# ---------------------------------------------------------------------------

def get_admin_monitor_data():
    with DB_LOCK:
        conn = _get_conn()
        try:
            user_rows = conn.execute(
                """SELECT u.id, u.full_name, u.email, u.matric_number, u.faculty, u.institution, u.purpose,
                          u.account_type, u.is_verified, u.status, u.failed_attempts, u.locked_until,
                          u.created_at, u.last_login_at, u.last_ip,
                          (SELECT COUNT(*) FROM activity_logs a WHERE a.user_id = u.id) AS activity_count
                   FROM users u ORDER BY u.id DESC LIMIT 500"""
            ).fetchall()

            unilag_users = []
            external_users = []
            now = time.time()
            for r in user_rows:
                rec = {
                    'id': r['id'],
                    'full_name': r['full_name'],
                    'email': r['email'],
                    'matric_number': r['matric_number'],
                    'faculty': r['faculty'],
                    'institution': r['institution'] or '',
                    'purpose': r['purpose'] or '',
                    'account_type': r['account_type'],
                    'is_verified': bool(r['is_verified']),
                    'status': r['status'],
                    'locked': float(r['locked_until'] or 0) > now,
                    'created_at': r['created_at'],
                    'last_login_at': r['last_login_at'],
                    'last_ip': r['last_ip'],
                    'activity_count': r['activity_count']
                }
                if r['account_type'] == 'UNILAG':
                    unilag_users.append(rec)
                else:
                    external_users.append(rec)

            log_rows = conn.execute(
                """SELECT id, user_email, user_name, matric_number, account_type, action, page, detail, ip_address, created_at
                   FROM activity_logs ORDER BY id DESC LIMIT 150"""
            ).fetchall()
            activities = [dict(r) for r in log_rows]

            bot_blocks = conn.execute("SELECT COUNT(*) FROM activity_logs WHERE action = 'BOT_BLOCKED'").fetchone()[0]
            failed_logins = conn.execute("SELECT COUNT(*) FROM activity_logs WHERE action IN ('LOGIN_FAILED','LOCKOUT_TRIGGERED')").fetchone()[0]
            saved_chat_count = conn.execute("SELECT COUNT(*) FROM saved_chats").fetchone()[0]
        finally:
            conn.close()

    db_kb = round(os.path.getsize(DB_FILE) / 1024.0, 1) if os.path.exists(DB_FILE) else 0
    return {
        'stats': {
            'total_users': len(unilag_users) + len(external_users),
            'unilag_count': len(unilag_users),
            'external_count': len(external_users),
            'bot_blocks': bot_blocks,
            'failed_logins': failed_logins,
            'saved_chats': saved_chat_count,
            'auth_db_kb': db_kb
        },
        'unilag_users': unilag_users,
        'external_users': external_users,
        'activities': activities
    }


def admin_update_user_status(user_id, new_status):
    st = str(new_status or '').upper()
    if st not in ('ACTIVE', 'SUSPENDED'):
        return {'error': 'Invalid status'}, 400
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute('UPDATE users SET status = ?, locked_until = 0, failed_attempts = 0 WHERE id = ?', (st, int(user_id)))
            if st == 'SUSPENDED':
                conn.execute('UPDATE sessions SET revoked = 1 WHERE user_id = ?', (int(user_id),))
            conn.commit()
        finally:
            conn.close()
    return {'success': True, 'status': st}, 200
