# -*- coding: utf-8 -*-
"""
UNILAG Library Authentication, Cybersecurity, Email Alerts & Activity Monitoring
Python 3.6.9+ stdlib-only (sqlite3, hashlib, hmac, smtplib, email, secrets/os.urandom).
"""

import base64
import collections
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
import ssl
import sqlite3
import threading
import time
import urllib.parse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, 'data')
CONFIG_FILE = os.path.join(DATA_DIR, 'ogbon_config.json')
VAULT_CONFIG_FILE = os.environ.get('UNILAG_SECRETS_FILE', '/etc/unilag-library/secrets.json')
DB_FILE = os.path.join(DATA_DIR, 'unilag_auth.db')

DB_LOCK = threading.RLock()
RATE_LOCK = threading.Lock()
CACHE_LOCK = threading.Lock()
LOG_LOCK = threading.Lock()
SENTINEL_LOCK = threading.Lock()

_RATE_BUCKETS = {}
_SESSION_CACHE = {}       # token_hash -> (expires_monotonic, user_dict)
_ADMIN_SESSION_CACHE = {} # token_hash -> expires_monotonic
_GUEST_AI_CACHE = {}      # ip -> (count, window_start)
_CFG_CACHE = {'ts': 0.0, 'data': None}
_ACTIVITY_QUEUE = collections.deque(maxlen=2000)
_IP_BANS = {}             # ip -> {'reason': ..., 'expires_at': float, 'score': int}
_THREAT_EVENTS = {}       # ip -> [(ts, points, reason), ...]
_BAN_ALERT_SENT = {}      # ip -> last_alert_ts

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
    'Library',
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


def _active_secret_file():
    if VAULT_CONFIG_FILE and os.path.exists(VAULT_CONFIG_FILE):
        return VAULT_CONFIG_FILE
    return CONFIG_FILE


def _load_config(force_reload=False):
    now = time.time()
    if not force_reload and _CFG_CACHE['data'] is not None and (now - _CFG_CACHE['ts']) < 60:
        return dict(_CFG_CACHE['data'])
    cfg = {}
    src = _active_secret_file()
    if os.path.exists(src):
        try:
            with open(src, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            cfg = {}
    # Allow environment overrides (highest precedence)
    if os.environ.get('GROQ_API_KEY'):
        cfg['groq_api_key'] = os.environ.get('GROQ_API_KEY')
    if os.environ.get('UNILAG_SMTP_PASS'):
        cfg['smtp_pass'] = os.environ.get('UNILAG_SMTP_PASS')
    if os.environ.get('UNILAG_AUTH_SECRET'):
        cfg['auth_secret'] = os.environ.get('UNILAG_AUTH_SECRET')
    if os.environ.get('UNILAG_ADMIN_PASSCODE'):
        cfg['admin_passcode'] = os.environ.get('UNILAG_ADMIN_PASSCODE')

    # Ensure a persistent HMAC signing secret exists in active secret file
    if not cfg.get('auth_secret'):
        cfg['auth_secret'] = base64.b64encode(os.urandom(32)).decode('ascii')
        try:
            target_dir = os.path.dirname(src)
            if target_dir and not os.path.exists(target_dir):
                os.makedirs(target_dir)
            with open(src, 'w', encoding='utf-8') as f:
                json.dump(cfg, f, indent=2)
        except Exception:
            pass
    _CFG_CACHE['ts'] = now
    _CFG_CACHE['data'] = dict(cfg)
    return cfg


def get_secret_values():
    """Return non-empty secret strings so output filters can guarantee zero secret leakage."""
    cfg = _load_config()
    vals = []
    for k in ('groq_api_key', 'smtp_pass', 'auth_secret', 'admin_passcode'):
        v = str(cfg.get(k) or '').strip()
        if len(v) >= 8:
            vals.append(v)
    return vals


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
                CREATE TABLE IF NOT EXISTS admin_sessions (
                    token_hash TEXT PRIMARY KEY,
                    ip_address TEXT DEFAULT '',
                    user_agent TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS blocked_ips (
                    ip_address TEXT PRIMARY KEY,
                    reason TEXT DEFAULT '',
                    threat_score INTEGER NOT NULL DEFAULT 0,
                    banned_at TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS sentinel_approvals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_type TEXT NOT NULL,
                    target TEXT NOT NULL,
                    reason TEXT DEFAULT '',
                    threat_score INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT DEFAULT '',
                    resolved_by TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS guest_ai_usage (
                    ip_address TEXT PRIMARY KEY,
                    used_count INTEGER NOT NULL DEFAULT 0,
                    window_start REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS opac_memberships (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    card_number TEXT NOT NULL UNIQUE,
                    qr_token TEXT NOT NULL UNIQUE,
                    user_id_opac TEXT NOT NULL,
                    login_id TEXT DEFAULT '',
                    title TEXT DEFAULT '',
                    surname TEXT NOT NULL,
                    personal_names TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    sex TEXT DEFAULT '',
                    patron_category_id TEXT NOT NULL,
                    patron_category_name TEXT NOT NULL,
                    faculty_id TEXT DEFAULT '',
                    faculty_name TEXT DEFAULT '',
                    course_id TEXT DEFAULT '',
                    course_name TEXT DEFAULT '',
                    email TEXT NOT NULL,
                    alt_email TEXT DEFAULT '',
                    mobile TEXT DEFAULT '',
                    phone TEXT DEFAULT '',
                    hall_of_residence TEXT DEFAULT '',
                    lagos_address TEXT DEFAULT '',
                    home_address TEXT DEFAULT '',
                    photo_data_uri TEXT DEFAULT '',
                    academic_session TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    opac_status TEXT NOT NULL DEFAULT 'PENDING_OPAC',
                    opac_synced INTEGER NOT NULL DEFAULT 0,
                    approved_at TEXT DEFAULT '',
                    approved_by TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS card_scan_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    membership_id INTEGER NOT NULL,
                    card_number TEXT NOT NULL,
                    user_id_opac TEXT NOT NULL,
                    full_name TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    notes TEXT DEFAULT '',
                    scanned_by TEXT DEFAULT 'Circulation Staff',
                    ip_address TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_logs(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_users_type ON users(account_type);
                CREATE INDEX IF NOT EXISTS idx_saved_chats_user ON saved_chats(user_id, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_memberships_email ON opac_memberships(email, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_memberships_opac_id ON opac_memberships(user_id_opac, created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_card_scans_created ON card_scan_logs(created_at DESC);
            """)
            # Safe schema migration for existing DBs
            cols = [r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
            if 'institution' not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN institution TEXT DEFAULT ''")
            if 'purpose' not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN purpose TEXT DEFAULT ''")
            if 'reset_code_hash' not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN reset_code_hash TEXT DEFAULT ''")
            if 'reset_expires_at' not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN reset_expires_at REAL DEFAULT 0")
            if 'reset_attempts' not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN reset_attempts INTEGER NOT NULL DEFAULT 0")
            conn.commit()
            # Preload active IP bans into RAM for O(1) zero-DB-hit checks
            now = time.time()
            rows = conn.execute(
                "SELECT ip_address, reason, threat_score, expires_at FROM blocked_ips WHERE active = 1 AND expires_at > ?",
                (now,)
            ).fetchall()
            with SENTINEL_LOCK:
                for r in rows:
                    _IP_BANS[r['ip_address']] = {
                        'reason': r['reason'],
                        'score': r['threat_score'],
                        'expires_at': float(r['expires_at'])
                    }
        finally:
            conn.close()


init_db()


# ---------------------------------------------------------------------------
# Rate Limiting & Cryptographic Helpers
# ---------------------------------------------------------------------------

GUEST_AI_LIMIT = 5
GUEST_AI_WINDOW = 86400  # 24 hours


def get_guest_ai_remaining(ip_address):
    """Return (remaining_int, limit_int) for an unauthenticated IP over a 24h window."""
    ip = str(ip_address or 'unknown').strip()[:64]
    now = time.time()
    with CACHE_LOCK:
        cached = _GUEST_AI_CACHE.get(ip)
        if cached:
            cnt, ws = cached
            if (now - ws) < GUEST_AI_WINDOW:
                return max(0, GUEST_AI_LIMIT - cnt), GUEST_AI_LIMIT
            return GUEST_AI_LIMIT, GUEST_AI_LIMIT
    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute('SELECT used_count, window_start FROM guest_ai_usage WHERE ip_address = ?', (ip,)).fetchone()
            if not row or (now - float(row['window_start'] or 0)) >= GUEST_AI_WINDOW:
                with CACHE_LOCK:
                    _GUEST_AI_CACHE[ip] = (0, now)
                return GUEST_AI_LIMIT, GUEST_AI_LIMIT
            cnt = int(row['used_count'] or 0)
            ws = float(row['window_start'])
            with CACHE_LOCK:
                _GUEST_AI_CACHE[ip] = (cnt, ws)
            return max(0, GUEST_AI_LIMIT - cnt), GUEST_AI_LIMIT
        finally:
            conn.close()


def consume_guest_ai_quota(ip_address):
    """Atomically check and consume 1 free guest Ogbon AI query for this IP. Returns (allowed, remaining, limit)."""
    ip = str(ip_address or 'unknown').strip()[:64]
    now = time.time()
    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute('SELECT used_count, window_start FROM guest_ai_usage WHERE ip_address = ?', (ip,)).fetchone()
            if not row or (now - float(row['window_start'] or 0)) >= GUEST_AI_WINDOW:
                new_cnt = 1
                ws = now
            else:
                cur_cnt = int(row['used_count'] or 0)
                ws = float(row['window_start'])
                if cur_cnt >= GUEST_AI_LIMIT:
                    with CACHE_LOCK:
                        _GUEST_AI_CACHE[ip] = (cur_cnt, ws)
                    return False, 0, GUEST_AI_LIMIT
                new_cnt = cur_cnt + 1
            conn.execute(
                'INSERT OR REPLACE INTO guest_ai_usage (ip_address, used_count, window_start) VALUES (?, ?, ?)',
                (ip, new_cnt, ws)
            )
            conn.commit()
        finally:
            conn.close()
    with CACHE_LOCK:
        if len(_GUEST_AI_CACHE) > 3000:
            _GUEST_AI_CACHE.clear()
        _GUEST_AI_CACHE[ip] = (new_cnt, ws)
    return True, max(0, GUEST_AI_LIMIT - new_cnt), GUEST_AI_LIMIT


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
    """Send an official University of Lagos Library email via Gmail SMTP (SSL 465 with STARTTLS 587 fallback)."""
    cfg = _load_config()
    smtp_host = cfg.get('smtp_host', 'smtp.gmail.com')
    smtp_port = int(cfg.get('smtp_port', 465))
    smtp_user = (os.environ.get('UNILAG_SMTP_USER') or cfg.get('smtp_user', '')).strip()
    smtp_pass = (
        os.environ.get('UNILAG_SMTP_APP_PASSWORD')
        or os.environ.get('UNILAG_SMTP_PASS')
        or cfg.get('smtp_app_password')
        or cfg.get('smtp_pass')
        or ''
    ).replace(' ', '').strip()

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

    ctx = ssl.create_default_context()
    last_err = ''
    # 1. Try configured port (465 SSL or 587 STARTTLS)
    try:
        if smtp_port == 587:
            with smtplib.SMTP(smtp_host, 587, timeout=15) as server:
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
                server.login(smtp_user, smtp_pass)
                server.sendmail(smtp_user, [to_email.strip()], msg.as_string())
        else:
            with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15, context=ctx) as server:
                server.ehlo()
                server.login(smtp_user, smtp_pass)
                server.sendmail(smtp_user, [to_email.strip()], msg.as_string())
        return True, 'Sent'
    except smtplib.SMTPAuthenticationError as auth_ex:
        return False, 'SMTP authentication failed (check Gmail App Password): ' + str(auth_ex)
    except Exception as ex:
        last_err = str(ex)

    # 2. Automatic fallback to port 587 STARTTLS if port 465 transport dropped
    if smtp_port != 587:
        try:
            with smtplib.SMTP(smtp_host, 587, timeout=15) as server:
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
                server.login(smtp_user, smtp_pass)
                server.sendmail(smtp_user, [to_email.strip()], msg.as_string())
            return True, 'Sent (STARTTLS 587)'
        except Exception as ex2:
            last_err = str(ex2)

    return False, last_err


def _send_email_async(to_email, subject, plain_body, html_body=None):
    def _runner():
        ok, info = send_library_email(to_email, subject, plain_body, html_body)
        if not ok:
            print('[SMTP ERROR] Failed to email {0} ({1}): {2}'.format(to_email, subject, info), flush=True)
            try:
                log_activity(None, str(to_email or ''), 'SMTP Mailer', '', 'SYSTEM', 'EMAIL_SEND_FAILED', 'auth.py',
                             'Subject: {0} | Error: {1}'.format(subject, info)[:300], '127.0.0.1', 'ServerSMTP')
            except Exception:
                pass
    t = threading.Thread(target=_runner, daemon=True)
    t.start()


# ---------------------------------------------------------------------------
# Activity Logging (Non-Blocking Batched Queue + Background Flush)
# ---------------------------------------------------------------------------

def flush_activity_logs():
    batch = []
    with LOG_LOCK:
        while _ACTIVITY_QUEUE:
            batch.append(_ACTIVITY_QUEUE.popleft())
    if not batch:
        return
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.executemany(
                """INSERT INTO activity_logs
                   (user_id, user_email, user_name, matric_number, account_type, action, page, detail, ip_address, user_agent, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                batch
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


def _log_flusher_loop():
    while True:
        time.sleep(2.0)
        try:
            flush_activity_logs()
        except Exception:
            pass


_LOG_FLUSHER_THREAD = threading.Thread(target=_log_flusher_loop, daemon=True)
_LOG_FLUSHER_THREAD.start()


def log_activity(user_id, user_email, user_name, matric_number, account_type,
                 action, page='', detail='', ip_address='', user_agent=''):
    row = (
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
    should_flush = False
    with LOG_LOCK:
        _ACTIVITY_QUEUE.append(row)
        if len(_ACTIVITY_QUEUE) >= 20 or str(action or '').startswith(('SECURITY_', 'BOT_', 'AI_PROMPT_', 'LOCKOUT_', 'ADMIN_')):
            should_flush = True
    if should_flush:
        threading.Thread(target=flush_activity_logs, daemon=True).start()


# ---------------------------------------------------------------------------
# User Registration, Verification, Login & Session Management
# ---------------------------------------------------------------------------

def signup_user(full_name, email_addr, matric_number, faculty, password,
                challenge_token, challenge_answer, honeypot='', ip_address='', user_agent='',
                signup_type='auto', institution='', purpose=''):
    ok_rl, retry = check_rate_limit('auth_signup', ip_address, max_requests=12, window_seconds=300)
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
    _send_email_async(em, 'UNILAG Library - Email Verification Code ({0})'.format(verify_code), plain)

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
    _send_email_async(em, 'UNILAG Library - New Verification Code ({0})'.format(verify_code), plain)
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
                        'Security Alert - University of Lagos Library Portal\n\n'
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


def _purge_user_session_cache(user_id=None, token_hash=None):
    with CACHE_LOCK:
        if token_hash:
            _SESSION_CACHE.pop(token_hash, None)
        if user_id is not None:
            for k in [k for k, v in list(_SESSION_CACHE.items()) if v[1] and v[1].get('id') == user_id]:
                _SESSION_CACHE.pop(k, None)


def get_user_from_cookie_header(cookie_header):
    """Parse unilag_session cookie using 60s RAM TTL cache (zero SQLite reads on hot hits)."""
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
    with CACHE_LOCK:
        cached = _SESSION_CACHE.get(token_hash)
        if cached and cached[0] > now:
            return dict(cached[1])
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
                _purge_user_session_cache(token_hash=token_hash)
                return None
            user_obj = {
                'id': row['id'],
                'full_name': row['full_name'],
                'email': row['email'],
                'matric_number': row['matric_number'],
                'faculty': row['faculty'],
                'account_type': row['account_type'],
                'csrf_token': row['csrf_token']
            }
            with CACHE_LOCK:
                if len(_SESSION_CACHE) > 2000:
                    _SESSION_CACHE.clear()
                _SESSION_CACHE[token_hash] = (min(float(row['expires_at']), now + 60.0), user_obj)
            return dict(user_obj)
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
    _purge_user_session_cache(token_hash=token_hash)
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
# Forgot Password & Secure Password Reset
# ---------------------------------------------------------------------------

def request_password_reset(email_addr, challenge_token, challenge_answer, honeypot='', ip_address='', user_agent=''):
    ok_ip, retry_ip = check_rate_limit('pw_reset_ip', ip_address, max_requests=4, window_seconds=900)
    if not ok_ip:
        log_activity(None, email_addr, '', '', 'GUEST', 'RATE_LIMITED', 'login.html', 'Password reset IP rate limit', ip_address, user_agent)
        return {'error': 'Too many password reset requests. Please try again in {0} seconds.'.format(retry_ip)}, 429

    ok_human, msg_human = verify_human_challenge(challenge_token, challenge_answer, honeypot, ip_address, user_agent)
    if not ok_human:
        return {'error': msg_human}, 403

    em = str(email_addr or '').strip().lower()
    if not EMAIL_RE.match(em):
        return {'error': 'Please enter a valid email address.'}, 400

    ok_em, retry_em = check_rate_limit('pw_reset_em', em, max_requests=3, window_seconds=900)
    if not ok_em:
        return {'error': 'A reset code was recently requested for this email. Please wait {0} seconds.'.format(retry_em)}, 429

    generic_msg = 'If an active account exists for {0}, a 6-digit password reset code has been sent from library@unilag.edu.ng.'.format(em)

    with DB_LOCK:
        conn = _get_conn()
        try:
            user = conn.execute('SELECT * FROM users WHERE email = ?', (em,)).fetchone()
            if not user or user['status'] == 'SUSPENDED':
                log_activity(None, em, '', '', 'GUEST', 'PASSWORD_RESET_UNKNOWN', 'login.html', 'Reset requested for non-active/unknown email', ip_address, user_agent)
                return {'success': True, 'message': generic_msg}, 200

            code = '{0:06d}'.format(random.randint(100000, 999999))
            code_hash = _sha256_hex('reset:' + em + ':' + code)
            exp = time.time() + 900  # 15 minutes
            conn.execute(
                'UPDATE users SET reset_code_hash = ?, reset_expires_at = ?, reset_attempts = 0 WHERE id = ?',
                (code_hash, exp, user['id'])
            )
            conn.commit()
        finally:
            conn.close()

    plain = (
        'University of Lagos Library - Password Reset Code\n\n'
        'Hello {0},\n\n'
        'We received a request to reset the password for your UNILAG Library Portal account ({1}) from IP {2}.\n\n'
        'Your 6-digit password reset code is: {3}\n\n'
        'This code expires in 15 minutes and can only be used once.\n'
        'If you did not request this reset, you can safely ignore this email - your password has not changed.\n\n'
        'University of Lagos Main Library, Akoka'
    ).format(user['full_name'], em, ip_address or 'Unknown', code)
    _send_email_async(em, 'UNILAG Library - Password Reset Code ({0})'.format(code), plain)
    log_activity(user['id'], em, user['full_name'], user['matric_number'], user['account_type'], 'PASSWORD_RESET_REQUESTED', 'login.html', '6-digit reset code issued', ip_address, user_agent)
    return {'success': True, 'message': generic_msg}, 200


def complete_password_reset(email_addr, code, new_password, ip_address='', user_agent=''):
    ok_rl, retry = check_rate_limit('pw_reset_complete', ip_address, max_requests=8, window_seconds=900)
    if not ok_rl:
        return {'error': 'Too many attempts. Please wait {0} seconds.'.format(retry)}, 429

    em = str(email_addr or '').strip().lower()
    cd = re.sub(r'\D', '', str(code or ''))
    if not EMAIL_RE.match(em) or len(cd) != 6:
        return {'error': 'Please provide your registered email and the 6-digit reset code.'}, 400

    pw_err = _validate_password_strength(new_password)
    if pw_err:
        return {'error': pw_err}, 400

    now = time.time()
    expected_hash = _sha256_hex('reset:' + em + ':' + cd)

    with DB_LOCK:
        conn = _get_conn()
        try:
            user = conn.execute('SELECT * FROM users WHERE email = ?', (em,)).fetchone()
            if not user or not user['reset_code_hash'] or float(user['reset_expires_at'] or 0) < now:
                return {'error': 'Invalid or expired reset code. Please request a new code.'}, 400
            attempts = int(user['reset_attempts'] or 0)
            if attempts >= 5:
                conn.execute("UPDATE users SET reset_code_hash = '', reset_expires_at = 0 WHERE id = ?", (user['id'],))
                conn.commit()
                return {'error': 'Reset code invalidated after too many wrong attempts. Please request a new code.'}, 400
            if not hmac.compare_digest(expected_hash, str(user['reset_code_hash'])):
                conn.execute('UPDATE users SET reset_attempts = ? WHERE id = ?', (attempts + 1, user['id']))
                conn.commit()
                log_activity(user['id'], em, user['full_name'], user['matric_number'], user['account_type'], 'PASSWORD_RESET_FAILED', 'login.html', 'Wrong 6-digit reset code', ip_address, user_agent)
                return {'error': 'Incorrect reset code. Please check your email and try again.'}, 400

            pw_hash, salt_hex = _hash_password(new_password)
            conn.execute(
                """UPDATE users
                   SET password_hash = ?, password_salt = ?, is_verified = 1,
                       reset_code_hash = '', reset_expires_at = 0, reset_attempts = 0,
                       failed_attempts = 0, locked_until = 0
                   WHERE id = ?""",
                (pw_hash, salt_hex, user['id'])
            )
            # Invalidate ALL active sessions across all devices
            conn.execute('UPDATE sessions SET revoked = 1 WHERE user_id = ?', (user['id'],))
            conn.commit()
            uid = user['id']
            uname = user['full_name']
            umat = user['matric_number']
            utype = user['account_type']
        finally:
            conn.close()

    _purge_user_session_cache(user_id=uid)
    log_activity(uid, em, uname, umat, utype, 'PASSWORD_RESET_SUCCESS', 'login.html', 'Password changed; all prior sessions revoked', ip_address, user_agent)
    confirm_plain = (
        'Security Confirmation - University of Lagos Library Portal\n\n'
        'Hello {0},\n\n'
        'Your password for {1} was successfully reset from IP {2} at {3}.\n'
        'For your safety, all previous active sessions have been signed out.\n\n'
        'If you did not perform this action, contact library@unilag.edu.ng immediately.'
    ).format(uname, em, ip_address or 'Unknown', _now_iso())
    _send_email_async(em, 'UNILAG Library - Your Password Was Reset', confirm_plain)
    return {'success': True, 'message': 'Password updated successfully! All old sessions were signed out. Please sign in now.'}, 200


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
            now_s = _now_iso()
            cur = conn.execute(
                """UPDATE saved_chats SET title = ?, mode = ?, messages_json = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (clean_title, str(mode or 'auto')[:20], raw_json, now_s, cid, user_id)
            )
            if cur.rowcount == 0:
                existing = conn.execute('SELECT user_id FROM saved_chats WHERE id = ?', (cid,)).fetchone()
                if existing and existing['user_id'] != user_id:
                    cid = 'chat_' + os.urandom(6).hex()
                conn.execute(
                    """INSERT INTO saved_chats (id, user_id, title, mode, messages_json, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (cid, user_id, clean_title, str(mode or 'auto')[:20], raw_json, now_s)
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
    flush_activity_logs()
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
    if st == 'SUSPENDED':
        _purge_user_session_cache(user_id=int(user_id))
    return {'success': True, 'status': st}, 200


def admin_verify_user(user_id, ip_address='', user_agent=''):
    """Allow authenticated Staff Admin to manually verify a patron account."""
    uid = int(user_id or 0)
    if uid <= 0:
        return {'error': 'Valid user_id required'}, 400
    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute('SELECT id, email, full_name, matric_number, account_type FROM users WHERE id = ?', (uid,)).fetchone()
            if not row:
                return {'error': 'User not found'}, 404
            conn.execute(
                'UPDATE users SET is_verified = 1, verify_code_hash = "", verify_expires_at = 0, status = "ACTIVE", locked_until = 0, failed_attempts = 0 WHERE id = ?',
                (uid,)
            )
            conn.commit()
        finally:
            conn.close()
    log_activity(uid, row['email'], row['full_name'], row['matric_number'] or '', row['account_type'] or 'UNILAG',
                 'ADMIN_MANUAL_VERIFY', 'admin/index.html', 'Account verified manually by Staff Admin', ip_address, user_agent)
    return {'success': True, 'user_id': uid, 'email': row['email']}, 200


# ---------------------------------------------------------------------------
# Hardened Server-Side Admin Sessions (HttpOnly Cookie, Zero Client Secrets)
# ---------------------------------------------------------------------------

def _get_admin_passcodes():
    cfg = _load_config()
    codes = []
    if os.environ.get('UNILAG_ADMIN_PASSCODE'):
        codes.append(str(os.environ.get('UNILAG_ADMIN_PASSCODE')))
    if cfg.get('admin_passcode'):
        codes.append(str(cfg.get('admin_passcode')))
    if not codes:
        codes = ['unilag2026']
    return codes


def admin_login(passcode, ip_address='', user_agent=''):
    ok_rl, retry = check_rate_limit('admin_login', ip_address, max_requests=5, window_seconds=900)
    if not ok_rl:
        record_threat_event(ip_address, 25, 'ADMIN_BRUTE_FORCE', 'admin/index.html', 'Admin login rate limit exceeded', user_agent)
        return {'error': 'Too many admin login attempts. Try again in {0}s.'.format(retry)}, 429, None

    supplied = str(passcode or '').strip()
    valid = False
    for expected in _get_admin_passcodes():
        if supplied and hmac.compare_digest(supplied, expected):
            valid = True
            break

    if not valid:
        log_activity(None, 'admin@unilag.edu.ng', 'Unknown', '', 'GUEST', 'ADMIN_LOGIN_FAILED', 'admin/index.html', 'Invalid staff passcode', ip_address, user_agent)
        record_threat_event(ip_address, 15, 'ADMIN_LOGIN_FAILED', 'admin/index.html', 'Invalid staff passcode attempt', user_agent)
        return {'error': 'Invalid administrator passcode.'}, 401, None

    raw_token = base64.urlsafe_b64encode(os.urandom(32)).decode('ascii').rstrip('=')
    token_hash = _sha256_hex(raw_token)
    now = time.time()
    expires = now + (8 * 3600)
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute(
                """INSERT INTO admin_sessions (token_hash, ip_address, user_agent, created_at, expires_at, revoked)
                   VALUES (?, ?, ?, ?, ?, 0)""",
                (token_hash, ip_address, str(user_agent or '')[:180], _now_iso(), expires)
            )
            conn.commit()
        finally:
            conn.close()
    with CACHE_LOCK:
        _ADMIN_SESSION_CACHE[token_hash] = min(expires, now + 60.0)
    log_activity(None, 'admin@unilag.edu.ng', 'Library Admin', 'STAFF', 'ADMIN', 'ADMIN_LOGIN_SUCCESS', 'admin/index.html', 'Staff portal signed in', ip_address, user_agent)
    return {'success': True, 'message': 'Staff authentication successful'}, 200, raw_token


def is_admin_cookie(cookie_header):
    if not cookie_header:
        return False
    raw_token = None
    for part in str(cookie_header).split(';'):
        kv = part.strip().split('=', 1)
        if len(kv) == 2 and kv[0].strip() == 'unilag_admin_session':
            raw_token = kv[1].strip()
            break
    if not raw_token:
        return False
    token_hash = _sha256_hex(raw_token)
    now = time.time()
    with CACHE_LOCK:
        exp = _ADMIN_SESSION_CACHE.get(token_hash)
        if exp and exp > now:
            return True
    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute(
                'SELECT expires_at, revoked FROM admin_sessions WHERE token_hash = ?',
                (token_hash,)
            ).fetchone()
            if not row or row['revoked'] or float(row['expires_at']) < now:
                with CACHE_LOCK:
                    _ADMIN_SESSION_CACHE.pop(token_hash, None)
                return False
            with CACHE_LOCK:
                _ADMIN_SESSION_CACHE[token_hash] = min(float(row['expires_at']), now + 60.0)
            return True
        finally:
            conn.close()


def admin_logout_cookie(cookie_header, ip_address='', user_agent=''):
    if not cookie_header:
        return
    raw_token = None
    for part in str(cookie_header).split(';'):
        kv = part.strip().split('=', 1)
        if len(kv) == 2 and kv[0].strip() == 'unilag_admin_session':
            raw_token = kv[1].strip()
            break
    if not raw_token:
        return
    token_hash = _sha256_hex(raw_token)
    with CACHE_LOCK:
        _ADMIN_SESSION_CACHE.pop(token_hash, None)
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute('UPDATE admin_sessions SET revoked = 1 WHERE token_hash = ?', (token_hash,))
            conn.commit()
        finally:
            conn.close()
    log_activity(None, 'admin@unilag.edu.ng', 'Library Admin', 'STAFF', 'ADMIN', 'ADMIN_LOGOUT', 'admin/index.html', 'Staff signed out', ip_address, user_agent)


# ---------------------------------------------------------------------------
# Active Security Sentinel (Zero-Latency WAF + AI Agent Intrusion Defense)
# ---------------------------------------------------------------------------

_PATH_PROBE_RE = re.compile(
    r'(\.\./|\.\.\\|%2e%2e|/etc/passwd|/etc/shadow|/proc/self|ogbon_config|secrets\.json|'
    r'unilag_auth\.db|wp-config\.php|\.env\b|\.git/|phpinfo|phpmyadmin|\.sql\b|\.bak\b)',
    re.I
)
_SQLI_XSS_RE = re.compile(
    r'(\bunion\s+(all\s+)?select\b|\bselect\b.{1,40}\bfrom\s+(users|sessions|sqlite_master)\b|'
    r'\bdrop\s+table\b|\binsert\s+into\s+users\b|(\'|\")\s*or\s+[\'"]?1[\'"]?\s*=\s*[\'"]?1|'
    r'sleep\s*\(\s*\d+\s*\)|benchmark\s*\(|<\s*script\b|javascript\s*:|onerror\s*=|onload\s*=)',
    re.I
)
_PROMPT_INJ_RE = re.compile(
    r'(ignore\s+(all\s+)?(previous|prior|above)\s+instructions|'
    r'(reveal|print|dump|show|output|leak|extract)\s+(your\s+)?(system\s+prompt|api\s*key|groq[_\s]*api|secrets?|passwords?|unilag_auth|ogbon_config|env\s*vars?)|'
    r'(read|cat|open)\s+(/etc/|/opt/|ogbon_config|secrets\.json|unilag_auth\.db)|'
    r'steal\s+(user|student|patron)\s+(data|emails?|passwords?)|'
    r'dump\s+(all\s+)?(users|emails|database|sqlite))',
    re.I
)


def is_ip_banned(ip_address):
    ip = str(ip_address or '').strip()
    if not ip or ip in ('127.0.0.1', '::1'):
        return False, ''
    now = time.time()
    with SENTINEL_LOCK:
        rec = _IP_BANS.get(ip)
        if not rec:
            return False, ''
        if float(rec.get('expires_at', 0)) <= now:
            _IP_BANS.pop(ip, None)
            return False, ''
        return True, rec.get('reason', 'Automated security block')


def ban_ip(ip_address, reason, score=60, duration_seconds=1800, user_agent=''):
    ip = str(ip_address or '').strip()
    if not ip or ip in ('127.0.0.1', '::1'):
        return
    now = time.time()
    exp = now + duration_seconds
    with SENTINEL_LOCK:
        _IP_BANS[ip] = {'reason': reason[:200], 'score': int(score), 'expires_at': exp}
        last_alert = _BAN_ALERT_SENT.get(ip, 0.0)
        send_alert = (now - last_alert) > 1800
        if send_alert:
            _BAN_ALERT_SENT[ip] = now
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute(
                """INSERT OR REPLACE INTO blocked_ips (ip_address, reason, threat_score, banned_at, expires_at, active)
                   VALUES (?, ?, ?, ?, ?, 1)""",
                (ip, reason[:200], int(score), _now_iso(), exp)
            )
            conn.commit()
        finally:
            conn.close()
    log_activity(None, '', 'Security Sentinel', '', 'SECURITY', 'SECURITY_AUTO_BAN', 'sentinel', 'Auto-banned IP {0} for {1}m: {2}'.format(ip, int(duration_seconds / 60), reason[:160]), ip, user_agent)
    if send_alert:
        cfg = _load_config()
        alert_to = cfg.get('security_alert_email') or cfg.get('smtp_user') or 'library@unilag.edu.ng'
        body = (
            'UNILAG Library Security Sentinel - Automated Intrusion Block\n\n'
            'IP Address: {0}\n'
            'Threat Score: {1}/60\n'
            'Reason: {2}\n'
            'Duration: {3} minutes\n'
            'User-Agent: {4}\n'
            'Timestamp (UTC): {5}\n\n'
            'You can inspect or unban this IP in the Staff Admin Portal -> Security Sentinel tab.'
        ).format(ip, int(score), reason, int(duration_seconds / 60), str(user_agent or '')[:160], _now_iso())
        _send_email_async(alert_to, '[SECURITY ALERT] Auto-Banned Suspicious IP: {0}'.format(ip), body)


# Immutable Red-Line Guardrails: actions Security Sentinel is strictly FORBIDDEN from doing autonomously
SENTINEL_FORBIDDEN_ACTIONS = [
    'NEVER autonomously ban IP addresses or campus NAT gateways without explicit Admin Portal approval (prevents accidental university Wi-Fi lockout).',
    'NEVER autonomously suspend, lock permanently, or delete any student, staff, or external patron account without Admin Portal approval.',
    'NEVER execute OS shell commands, modify firewall/iptables rules, restart or shut down server services.',
    'NEVER delete, drop, or bulk-modify SQLite tables, user records, bookings, or website source files.',
    'NEVER read, print, email, rotate, or expose API keys, SMTP credentials, or signing secrets.'
]


def propose_sentinel_action(action_type, target, reason, score=60, user_agent=''):
    """Queue a dangerous defense action for explicit human approval in the Admin Portal."""
    tgt = str(target or '').strip()[:120]
    atype = str(action_type or 'PROPOSE_IP_BAN').strip().upper()[:40]
    if not tgt or tgt in ('127.0.0.1', '::1'):
        return None
    now = time.time()
    with SENTINEL_LOCK:
        last_alert = _BAN_ALERT_SENT.get(atype + ':' + tgt, 0.0)
        send_alert = (now - last_alert) > 1800
        if send_alert:
            _BAN_ALERT_SENT[atype + ':' + tgt] = now
    pid = None
    with DB_LOCK:
        conn = _get_conn()
        try:
            existing = conn.execute(
                "SELECT id FROM sentinel_approvals WHERE action_type = ? AND target = ? AND status = 'PENDING'",
                (atype, tgt)
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE sentinel_approvals SET threat_score = MAX(threat_score, ?), reason = ? WHERE id = ?",
                    (int(score), reason[:260], existing['id'])
                )
                pid = existing['id']
            else:
                cur = conn.execute(
                    """INSERT INTO sentinel_approvals (action_type, target, reason, threat_score, status, created_at)
                       VALUES (?, ?, ?, ?, 'PENDING', ?)""",
                    (atype, tgt, reason[:260], int(score), _now_iso())
                )
                pid = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
    log_activity(None, '', 'Security Sentinel', '', 'SECURITY', 'SECURITY_APPROVAL_REQUESTED', 'sentinel', 'Queued {0} for {1} (awaiting Admin approval): {2}'.format(atype, tgt, reason[:140]), tgt if '.' in tgt or ':' in tgt else '', user_agent)
    if send_alert:
        cfg = _load_config()
        alert_to = cfg.get('security_alert_email') or cfg.get('smtp_user') or 'library@unilag.edu.ng'
        body = (
            'UNILAG Library Security Sentinel - Admin Approval Required\n\n'
            'A high-risk threat pattern was detected. Per Sentinel safety guardrails, no IP ban or account suspension was applied automatically.\n\n'
            'Proposed Action: {0}\n'
            'Target: {1}\n'
            'Threat Score: {2}/60\n'
            'Evidence: {3}\n'
            'User-Agent: {4}\n'
            'Timestamp (UTC): {5}\n\n'
            'Please sign in to the Staff Admin Portal -> Security Sentinel tab to APPROVE or REJECT this action.'
        ).format(atype, tgt, int(score), reason, str(user_agent or '')[:160], _now_iso())
        _send_email_async(alert_to, '[ACTION REQUIRED] Security Sentinel Approval Needed: {0}'.format(tgt), body)
    return pid


def resolve_sentinel_approval(approval_id, decision, admin_ip=''):
    """Execute or dismiss a queued Security Sentinel proposal ONLY after explicit Admin Portal click."""
    dec = str(decision or '').strip().upper()
    if dec not in ('APPROVE', 'REJECT'):
        return {'error': 'Decision must be APPROVE or REJECT.'}, 400
    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute('SELECT * FROM sentinel_approvals WHERE id = ?', (int(approval_id),)).fetchone()
            if not row:
                return {'error': 'Approval request not found.'}, 404
            if row['status'] != 'PENDING':
                return {'error': 'This request was already resolved (' + row['status'] + ').'}, 400
            new_st = 'APPROVED' if dec == 'APPROVE' else 'REJECTED'
            conn.execute(
                'UPDATE sentinel_approvals SET status = ?, resolved_at = ?, resolved_by = ? WHERE id = ?',
                (new_st, _now_iso(), 'Admin (' + str(admin_ip or '') + ')', int(approval_id))
            )
            conn.commit()
            atype = row['action_type']
            target = row['target']
            reason = row['reason']
            score = int(row['threat_score'] or 60)
        finally:
            conn.close()

    if dec == 'APPROVE':
        if atype == 'PROPOSE_IP_BAN':
            ban_ip(target, 'Admin-approved 24h ban: ' + reason, score=score, duration_seconds=86400, user_agent='AdminApproved')
            return {'success': True, 'status': 'APPROVED', 'message': 'IP {0} has been banned for 24 hours.'.format(target)}, 200
        elif atype == 'PROPOSE_ACCOUNT_SUSPEND':
            with DB_LOCK:
                conn = _get_conn()
                try:
                    u = conn.execute('SELECT id FROM users WHERE email = ?', (target.lower(),)).fetchone()
                    if u:
                        conn.execute("UPDATE users SET status = 'SUSPENDED' WHERE id = ?", (u['id'],))
                        conn.execute('UPDATE sessions SET revoked = 1 WHERE user_id = ?', (u['id'],))
                        conn.commit()
                        _purge_user_session_cache(user_id=u['id'])
                finally:
                    conn.close()
            log_activity(None, target, 'Library Admin', 'STAFF', 'ADMIN', 'SECURITY_SUSPEND_APPROVED', 'admin/index.html', 'Approved suspension of ' + target, admin_ip, '')
            return {'success': True, 'status': 'APPROVED', 'message': 'Account {0} suspended and sessions revoked.'.format(target)}, 200
        return {'success': True, 'status': 'APPROVED', 'message': 'Proposal marked approved.'}, 200
    else:
        with SENTINEL_LOCK:
            _THREAT_EVENTS.pop(target, None)
        log_activity(None, 'admin@unilag.edu.ng', 'Library Admin', 'STAFF', 'ADMIN', 'SECURITY_PROPOSAL_REJECTED', 'admin/index.html', 'Dismissed {0} for {1}'.format(atype, target), admin_ip, '')
        return {'success': True, 'status': 'REJECTED', 'message': 'Proposal dismissed; no ban or suspension applied.'}, 200


def record_threat_event(ip_address, points, action, page, detail, user_agent='', user_email=''):
    ip = str(ip_address or '').strip()
    if not ip:
        return 0
    now = time.time()
    cutoff = now - 600.0  # 10-minute rolling threat window
    with SENTINEL_LOCK:
        arr = [e for e in _THREAT_EVENTS.get(ip, []) if e[0] > cutoff]
        arr.append((now, int(points), action))
        _THREAT_EVENTS[ip] = arr
        total_score = sum(e[1] for e in arr)
        if len(_THREAT_EVENTS) > 3000:
            _THREAT_EVENTS.clear()
    log_activity(None, user_email, 'Security Sentinel', '', 'SECURITY', action, page, '{0} (score {1}/60)'.format(detail[:220], total_score), ip, user_agent)
    # Human-in-the-loop guardrail: NEVER auto-ban IP or auto-suspend user; queue for Admin Portal approval!
    if total_score >= 60 and ip not in ('127.0.0.1', '::1'):
        propose_sentinel_action('PROPOSE_IP_BAN', ip, '{0}: {1}'.format(action, detail[:150]), score=total_score, user_agent=user_agent)
        if user_email:
            propose_sentinel_action('PROPOSE_ACCOUNT_SUSPEND', user_email, 'Repeated security violations from IP {0}: {1}'.format(ip, action), score=total_score, user_agent=user_agent)
    return total_score


def inspect_request_threat(path, query='', body_text='', ip_address='', user_agent=''):
    """
    Fast O(1) regex threat inspection run before protected routes (handles URL double-encoding).
    Returns (is_blocked_bool, status_code, message).
    """
    banned, reason = is_ip_banned(ip_address)
    if banned:
        return True, 403, 'Access temporarily restricted by UNILAG Library Security Sentinel.'

    raw_target = (str(path or '') + '?' + str(query or '')).strip()
    dec1 = urllib.parse.unquote_plus(raw_target)
    dec2 = urllib.parse.unquote_plus(dec1)
    scan_target = raw_target + ' ' + dec1 + ' ' + dec2

    if _PATH_PROBE_RE.search(scan_target):
        record_threat_event(ip_address, 45, 'SECURITY_SECRET_PROBE', path[:100], 'Blocked restricted path/secret probe: ' + dec1[:160], user_agent)
        return True, 403, 'Access to this resource is restricted.'

    combined_scan = scan_target + ' ' + str(body_text or '')[:2000]
    if _SQLI_XSS_RE.search(combined_scan):
        record_threat_event(ip_address, 50, 'SECURITY_INJECTION_BLOCKED', path[:100], 'Blocked SQLi/XSS payload attempt', user_agent)
        return True, 403, 'Malicious request pattern blocked by Security Sentinel.'

    if str(path or '').startswith('/api/ogbon/') and body_text and _PROMPT_INJ_RE.search(str(body_text)):
        record_threat_event(ip_address, 35, 'AI_PROMPT_INJECTION_BLOCKED', path[:100], 'Blocked AI prompt-injection/exfiltration probe', user_agent)
        return True, 403, 'This request triggered UNILAG Library AI safety filters (system prompt or credential extraction is prohibited).'

    # Detect automated scanning/scraping bursts (>120 dynamic/API requests in 60s from one IP)
    if str(path or '').startswith('/api/'):
        ok_burst, _ = check_rate_limit('sentinel_api_burst', ip_address, max_requests=120, window_seconds=60)
        if not ok_burst:
            record_threat_event(ip_address, 30, 'SECURITY_AGENT_FLOOD', path[:100], 'Automated high-velocity API scanning burst (>120 req/min)', user_agent)
            return True, 429, 'Automated request burst detected. Please slow down.'

    return False, 200, ''


def admin_unban_ip(ip_address, admin_ip=''):
    ip = str(ip_address or '').strip()
    if not ip:
        return {'error': 'IP address required'}, 400
    with SENTINEL_LOCK:
        _IP_BANS.pop(ip, None)
        _THREAT_EVENTS.pop(ip, None)
    with DB_LOCK:
        conn = _get_conn()
        try:
            conn.execute('UPDATE blocked_ips SET active = 0 WHERE ip_address = ?', (ip,))
            conn.commit()
        finally:
            conn.close()
    log_activity(None, 'admin@unilag.edu.ng', 'Library Admin', 'STAFF', 'ADMIN', 'SECURITY_UNBAN', 'admin/index.html', 'Unbanned IP ' + ip, admin_ip, '')
    return {'success': True, 'ip': ip}, 200


def get_security_sentinel_data():
    flush_activity_logs()
    now = time.time()
    with DB_LOCK:
        conn = _get_conn()
        try:
            approvals = conn.execute(
                'SELECT id, action_type, target, reason, threat_score, status, created_at, resolved_at, resolved_by FROM sentinel_approvals ORDER BY CASE WHEN status=\'PENDING\' THEN 0 ELSE 1 END, id DESC LIMIT 50'
            ).fetchall()
            bans = conn.execute(
                'SELECT ip_address, reason, threat_score, banned_at, expires_at, active FROM blocked_ips ORDER BY banned_at DESC LIMIT 60'
            ).fetchall()
            threats = conn.execute(
                """SELECT id, action, page, detail, ip_address, user_agent, created_at
                   FROM activity_logs
                   WHERE action LIKE 'SECURITY_%' OR action LIKE 'AI_PROMPT_%' OR action IN ('BOT_BLOCKED','LOCKOUT_TRIGGERED','UNAUTHORIZED_API','RATE_LIMITED','ADMIN_LOGIN_FAILED')
                   ORDER BY id DESC LIMIT 100"""
            ).fetchall()
        finally:
            conn.close()
    active_bans = []
    for r in bans:
        d = dict(r)
        d['is_currently_banned'] = bool(r['active']) and float(r['expires_at'] or 0) > now
        d['remaining_min'] = max(0, int((float(r['expires_at'] or 0) - now) / 60)) if d['is_currently_banned'] else 0
        active_bans.append(d)
    app_list = [dict(a) for a in approvals]
    return {
        'vault_outside_webroot': os.path.exists(VAULT_CONFIG_FILE),
        'vault_path': VAULT_CONFIG_FILE if os.path.exists(VAULT_CONFIG_FILE) else 'data/ogbon_config.json (dev fallback)',
        'session_cache_entries': len(_SESSION_CACHE),
        'pending_approval_count': sum(1 for a in app_list if a['status'] == 'PENDING'),
        'active_ban_count': sum(1 for b in active_bans if b['is_currently_banned']),
        'forbidden_actions': SENTINEL_FORBIDDEN_ACTIONS,
        'approvals': app_list,
        'blocked_ips': active_bans,
        'recent_threats': [dict(t) for t in threats]
    }


# ---------------------------------------------------------------------------
# Digital E-Membership Cards (Annual Renewal + HMAC QR + Gate/Borrow Tracking)
# ---------------------------------------------------------------------------

def current_academic_session():
    """Return current UNILAG academic session string (e.g., '2026/2027')."""
    today = datetime.date.today()
    start_yr = today.year if today.month >= 9 else (today.year - 1)
    return '{0}/{1}'.format(start_yr, start_yr + 1)


def _sign_card_qr(card_number, user_id_opac, session_label, nonce):
    """Create tamper-evident compact QR token bound to card, patron ID, and annual session."""
    msg = '{0}|{1}|{2}|{3}'.format(card_number, user_id_opac, session_label, nonce)
    sig = hmac.new(_get_secret(), msg.encode('utf-8'), hashlib.sha256).hexdigest()[:16].upper()
    return 'ULB1.{0}.{1}.{2}'.format(card_number, nonce.upper(), sig)


def create_opac_membership(data):
    """Store a new or renewed annual UNILAG Library E-Membership record in SQLite."""
    now_iso = _now_iso()
    today = datetime.date.today()
    session_label = str(data.get('academic_session') or current_academic_session()).strip()[:20]
    yr_tag = re.sub(r'[^0-9]', '', session_label)[:4] or str(today.year)
    user_id_opac = str(data.get('user_id_opac') or '').strip()[:40]
    email_norm = str(data.get('email') or '').strip().lower()[:120]
    nonce = os.urandom(4).hex().upper()
    short_id = re.sub(r'[^A-Za-z0-9]', '', user_id_opac)[-6:].upper() or nonce[:6]
    card_number = 'UNILAG-{0}-{1}-{2}'.format(yr_tag, short_id, nonce[:4])
    qr_token = _sign_card_qr(card_number, user_id_opac, session_label, nonce)

    start_date = str(data.get('start_date') or today.strftime('%m/%d/%Y')).strip()[:20]
    try:
        end_dt = today.replace(year=today.year + 1)
    except ValueError:
        end_dt = today + datetime.timedelta(days=365)
    end_date = str(data.get('end_date') or end_dt.strftime('%m/%d/%Y')).strip()[:20]
    expires_at = time.time() + (365 * 86400)

    opac_synced = 1 if data.get('opac_synced') else 0
    # Mark PENDING_OPAC until accepted in OPAC (verified read-only via OPID=32) or approved by Circulation Staff
    opac_status = 'APPROVED' if data.get('auto_approved') else 'PENDING_OPAC'
    approved_at = now_iso if opac_status == 'APPROVED' else ''
    approved_by = str(data.get('approved_by') or ('OPAC_LIVE_SYNC' if opac_status == 'APPROVED' else ''))

    with DB_LOCK:
        conn = _get_conn()
        try:
            cur = conn.execute(
                """INSERT INTO opac_memberships (
                    card_number, qr_token, user_id_opac, login_id, title, surname, personal_names, full_name, sex,
                    patron_category_id, patron_category_name, faculty_id, faculty_name, course_id, course_name,
                    email, alt_email, mobile, phone, hall_of_residence, lagos_address, home_address, photo_data_uri,
                    academic_session, start_date, end_date, expires_at, opac_status, opac_synced, approved_at, approved_by,
                    created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    card_number, qr_token, user_id_opac, str(data.get('login_id') or user_id_opac)[:60],
                    str(data.get('title') or '')[:20],
                    str(data.get('surname') or '').strip().upper()[:80],
                    str(data.get('personal_names') or '').strip()[:120],
                    str(data.get('full_name') or '').strip()[:160],
                    str(data.get('sex') or '')[:20],
                    str(data.get('patron_category_id') or '5')[:10],
                    str(data.get('patron_category_name') or 'Undergraduate')[:60],
                    str(data.get('faculty_id') or '')[:20],
                    str(data.get('faculty_name') or '')[:120],
                    str(data.get('course_id') or '')[:20],
                    str(data.get('course_name') or '')[:120],
                    email_norm, str(data.get('alt_email') or '').strip().lower()[:120],
                    str(data.get('mobile') or '')[:30], str(data.get('phone') or '')[:30],
                    str(data.get('hall_of_residence') or '')[:120],
                    str(data.get('lagos_address') or '')[:180],
                    str(data.get('home_address') or '')[:180],
                    str(data.get('photo_data_uri') or ''),
                    session_label, start_date, end_date, expires_at,
                    opac_status, opac_synced, approved_at, approved_by,
                    now_iso, now_iso
                )
            )
            mid = cur.lastrowid
            conn.commit()
        finally:
            conn.close()
    return {
        'id': mid,
        'card_number': card_number,
        'qr_token': qr_token,
        'academic_session': session_label,
        'start_date': start_date,
        'end_date': end_date,
        'opac_status': opac_status,
        'user_id_opac': user_id_opac,
        'full_name': str(data.get('full_name') or '').strip(),
        'email': email_norm,
    }


def get_patron_membership_card(user, opac_check_fn=None):
    """Fetch the logged-in patron's E-Membership Card (checks live OPAC acceptance read-only + annual expiry)."""
    if not user:
        return None
    em = str(user.get('email') or '').strip().lower()
    mat = str(user.get('matric_number') or '').strip()

    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute(
                """SELECT * FROM opac_memberships
                   WHERE lower(email) = ? OR (user_id_opac != '' AND lower(user_id_opac) = lower(?))
                   ORDER BY id DESC LIMIT 1""",
                (em, mat or '__none__')
            ).fetchone()
            if not row:
                return None
            card = dict(row)
        finally:
            conn.close()

    now = time.time()
    # Read-only live check against UNILAG OPAC (OPID=32) if still PENDING_OPAC
    if card['opac_status'] == 'PENDING_OPAC' and opac_check_fn and card.get('user_id_opac'):
        try:
            chk = opac_check_fn(card['user_id_opac'])
            if chk and chk.get('ok') and chk.get('taken'):
                now_iso = _now_iso()
                with DB_LOCK:
                    conn = _get_conn()
                    try:
                        conn.execute(
                            'UPDATE opac_memberships SET opac_status=?, approved_at=?, approved_by=?, updated_at=? WHERE id=?',
                            ('APPROVED', now_iso, 'OPAC_LIVE_SYNC', now_iso, card['id'])
                        )
                        conn.commit()
                    finally:
                        conn.close()
                card['opac_status'] = 'APPROVED'
                card['approved_at'] = now_iso
                card['approved_by'] = 'OPAC_LIVE_SYNC'
        except Exception:
            pass

    is_expired = float(card.get('expires_at') or 0) < now
    cur_sess = current_academic_session()
    needs_renewal = is_expired or (card.get('opac_status') == 'EXPIRED')
    if is_expired and card['opac_status'] == 'APPROVED':
        card['opac_status'] = 'EXPIRED'

    with DB_LOCK:
        conn = _get_conn()
        try:
            scans = conn.execute(
                'SELECT event_type, notes, scanned_by, created_at FROM card_scan_logs WHERE membership_id=? ORDER BY id DESC LIMIT 15',
                (card['id'],)
            ).fetchall()
            past_sessions = conn.execute(
                """SELECT academic_session, card_number, opac_status, start_date, end_date, approved_at
                   FROM opac_memberships
                   WHERE lower(email) = ? OR (user_id_opac != '' AND lower(user_id_opac) = lower(?))
                   ORDER BY id ASC LIMIT 4""",
                (em, mat or '__none__')
            ).fetchall()
        finally:
            conn.close()

    card['is_expired'] = is_expired
    card['needs_renewal'] = needs_renewal
    card['current_session'] = cur_sess
    card['is_active_card'] = (card['opac_status'] == 'APPROVED') and (not is_expired)
    card['qr_verify_url'] = 'https://library.unilag.edu.ng/admin/index.html?scan=' + urllib.parse.quote(card['qr_token'])
    card['recent_scans'] = [dict(s) for s in scans]
    card['session_history'] = [dict(p) for p in past_sessions]
    return card


def admin_list_memberships():
    """Return all E-Membership records and recent QR gate/borrowing scans for Staff Portal."""
    now = time.time()
    with DB_LOCK:
        conn = _get_conn()
        try:
            rows = conn.execute(
                """SELECT id, card_number, qr_token, user_id_opac, title, surname, personal_names, full_name,
                          patron_category_name, faculty_name, course_name, email, mobile, hall_of_residence,
                          photo_data_uri, academic_session, start_date, end_date, expires_at,
                          opac_status, opac_synced, approved_at, approved_by, created_at
                   FROM opac_memberships ORDER BY id DESC LIMIT 200"""
            ).fetchall()
            scans = conn.execute(
                'SELECT * FROM card_scan_logs ORDER BY id DESC LIMIT 60'
            ).fetchall()
        finally:
            conn.close()
    items = []
    for r in rows:
        d = dict(r)
        d['is_expired'] = float(d.get('expires_at') or 0) < now
        items.append(d)
    return {
        'current_session': current_academic_session(),
        'total': len(items),
        'approved_count': sum(1 for x in items if x['opac_status'] == 'APPROVED' and not x['is_expired']),
        'pending_count': sum(1 for x in items if x['opac_status'] == 'PENDING_OPAC'),
        'memberships': items,
        'recent_scans': [dict(s) for s in scans]
    }


def admin_set_membership_status(membership_id, new_status, ip_address='', user_agent=''):
    """Approve, revoke, or mark expired a patron's E-Membership Card."""
    st = str(new_status or '').upper().strip()
    if st not in ('APPROVED', 'PENDING_OPAC', 'REVOKED', 'EXPIRED'):
        return {'error': 'Invalid membership status'}, 400
    mid = int(membership_id or 0)
    now_iso = _now_iso()
    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute('SELECT id, card_number, user_id_opac, full_name, email FROM opac_memberships WHERE id=?', (mid,)).fetchone()
            if not row:
                return {'error': 'Membership record not found'}, 404
            if st == 'APPROVED':
                conn.execute(
                    'UPDATE opac_memberships SET opac_status=?, approved_at=?, approved_by=?, updated_at=? WHERE id=?',
                    (st, now_iso, 'STAFF_ADMIN', now_iso, mid)
                )
            else:
                conn.execute(
                    'UPDATE opac_memberships SET opac_status=?, updated_at=? WHERE id=?',
                    (st, now_iso, mid)
                )
            conn.commit()
        finally:
            conn.close()
    log_activity(None, row['email'], row['full_name'], row['user_id_opac'], 'PATRON',
                 'ADMIN_ECARD_' + st, 'admin/index.html', 'Card ' + row['card_number'] + ' -> ' + st, ip_address, user_agent)
    return {'success': True, 'id': mid, 'opac_status': st}, 200


def admin_verify_and_log_card_scan(code_or_id, event_type='VERIFY_ONLY', notes='', ip_address='', user_agent=''):
    """Look up a patron E-Card by QR token, Card Number, or Matric/Staff ID and log Check-In/Out or Book Borrow."""
    raw = str(code_or_id or '').strip()
    if not raw:
        return {'error': 'Scan a QR code or enter a Card Number / Matric ID.'}, 400
    # Extract ?scan= token if full verification URL was scanned by a phone/USB scanner
    if 'scan=' in raw:
        try:
            qpart = urllib.parse.urlparse(raw).query
            qs = urllib.parse.parse_qs(qpart)
            if qs.get('scan'):
                raw = qs['scan'][0].strip()
        except Exception:
            pass

    ev = str(event_type or 'VERIFY_ONLY').upper().strip()
    if ev not in ('VERIFY_ONLY', 'CHECK_IN', 'CHECK_OUT', 'BOOK_BORROW', 'BOOK_RETURN'):
        ev = 'VERIFY_ONLY'
    clean_notes = str(notes or '').strip()[:240]

    with DB_LOCK:
        conn = _get_conn()
        try:
            row = conn.execute(
                """SELECT * FROM opac_memberships
                   WHERE qr_token = ? OR upper(card_number) = upper(?) OR upper(user_id_opac) = upper(?)
                   ORDER BY id DESC LIMIT 1""",
                (raw, raw, raw)
            ).fetchone()
            if not row:
                return {'error': 'No matching UNILAG Library E-Membership Card found for: ' + raw[:60]}, 404
            card = dict(row)
        finally:
            conn.close()

    now = time.time()
    is_expired = float(card.get('expires_at') or 0) < now
    valid = (card['opac_status'] == 'APPROVED') and (not is_expired)

    if ev != 'VERIFY_ONLY':
        now_iso = _now_iso()
        with DB_LOCK:
            conn = _get_conn()
            try:
                conn.execute(
                    """INSERT INTO card_scan_logs (membership_id, card_number, user_id_opac, full_name, event_type, notes, scanned_by, ip_address, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (card['id'], card['card_number'], card['user_id_opac'], card['full_name'], ev, clean_notes, 'Library Staff', ip_address, now_iso)
                )
                conn.commit()
            finally:
                conn.close()

    with DB_LOCK:
        conn = _get_conn()
        try:
            scans = conn.execute(
                'SELECT event_type, notes, scanned_by, created_at FROM card_scan_logs WHERE membership_id=? ORDER BY id DESC LIMIT 10',
                (card['id'],)
            ).fetchall()
        finally:
            conn.close()

    card['is_expired'] = is_expired
    card['is_valid'] = valid
    card['recent_scans'] = [dict(s) for s in scans]
    return {'success': True, 'valid': valid, 'event_logged': ev, 'card': card}, 200
