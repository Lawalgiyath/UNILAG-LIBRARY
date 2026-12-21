# -*- coding: utf-8 -*-
"""
Ogbon v2 - University of Lagos Library Agentic AI Engine (Groq-Powered)
Python 3.6.9+ stdlib-only architecture:
  - Frontier Groq LLM Brain (openai/gpt-oss-120b -> qwen/qwen3.8-27b -> openai/gpt-oss-20b)
  - True multi-step native tool calling & parallel tool execution
  - Server-side persistent conversation memory (data/ogbon_sessions/)
  - Real-time Server-Sent Events (SSE) progress + token streaming
  - 6 Live Verified Tools:
      1. get_unilag_library_policy (Institutional KB)
      2. search_accredited_journals (6,144+ Scopus, SCImago SJR & AJOL journals)
      3. search_unilag_catalogue (Live UNILAG OPAC)
      4. search_unilag_repository (Live Public UNILAG DSpace 9 IR REST API)
      5. search_scholarly_papers (Live OpenAlex 250M+ works)
      6. search_encyclopedia (Live Wikipedia with academic/NSFW guardrails)
"""

import concurrent.futures
import datetime
import difflib
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

SESSION_LOCK = threading.Lock()
MAX_SESSION_FILES = 150
SESSION_TTL_SECONDS = 86400  # 24 hours auto-prune to protect server disk

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, 'data')
CONFIG_FILE = os.path.join(DATA_DIR, 'ogbon_config.json')
VAULT_CONFIG_FILE = os.environ.get('UNILAG_SECRETS_FILE', '/etc/unilag-library/secrets.json')
SESSIONS_DIR = os.path.join(DATA_DIR, 'ogbon_sessions')
JOURNALS_FILE = os.path.join(DATA_DIR, 'accredited_journals_catalog.json')

USER_AGENT = 'UNILAG-Library-Ogbon/2.0 (https://library.unilag.edu.ng; mailto:library@unilag.edu.ng)'
GROQ_CHAT_URL = 'https://api.groq.com/openai/v1/chat/completions'
DEFAULT_GROQ_MODELS = ['openai/gpt-oss-120b', 'qwen/qwen3.8-27b', 'openai/gpt-oss-20b']

# Institutional Knowledge Base for University of Lagos Main Library & Branches
KNOWLEDGE_BASE = [
    {
        'id': 'hours_access',
        'title': 'Opening Hours & Library Access Policy',
        'category': 'Hours & Access',
        'url': 'services.html',
        'keywords': [
            'hour', 'hours', 'open', 'opening', 'close', 'closing', 'time', 'schedule',
            'weekend', 'saturday', 'sunday', '24', 'reading room', 'access', 'id card',
            'admittance', 'register', 'registration', 'visitor', 'holiday'
        ],
        'content': (
            'UNILAG Main Library (Akoka) opening hours: Monday to Friday, 8:00 AM - 9:00 PM; '
            'Saturday, 9:00 AM - 5:00 PM; closed on Sundays and Public Holidays. '
            'The 24-Hour Reading Room remains open round the clock (including examination periods). '
            'Faculty and College Libraries generally operate Monday to Friday, 8:00 AM - 4:00 PM. '
            'Entry requires a valid UNILAG Student/Staff ID Card or an official Library Admittance Card '
            'issued after library registration at Readers Services.'
        )
    },
    {
        'id': 'borrowing_fines',
        'title': 'How to Borrow a Book, Loan Periods & Overdue Fines',
        'category': 'Borrowing & Circulation',
        'url': 'help.html#faqs',
        'keywords': [
            'borrow', 'borrowing', 'borrow a book', 'borrow book', 'loan', 'renew',
            'renewal', 'fine', 'fines', 'overdue', 'return', 'book', 'books', 'limit',
            'privilege', 'undergraduate', 'postgraduate', 'staff', 'lost', 'reserve',
            'short loan', 'circulation', 'check out', 'pickup', 'collect'
        ],
        'content': (
            'How to Borrow a Book & Get a Library Card at UNILAG Main Library: '
            'Step 1 (In-Person Library Card Issuance): Physical Library Cards are issued ONLY in person at the '
            'University Library (Circulation Desk at the Main Library, Faculty of Education Library, or College of '
            'Medicine Library). Online portal sign-in grants digital portal and database access only, not a physical '
            'borrower card. Bring your valid UNILAG Student/Staff ID Card and current course registration slip to '
            'register and collect your Library Card. '
            'Step 2 (Find the Book on OPAC): Search the UNILAG OPAC (search.html) to get the book Call Number and '
            'shelf location, or reserve it online for 48-hour hold-shelf pickup. '
            'Step 3 (Pick Up & Check Out): Locate the book on the stacks (or request Reserved texts at the counter) '
            'and present it with your physical Library Card at the Circulation Desk (Ground Floor) to check it out. '
            'Step 4 (Return & Limits): Undergraduates may borrow up to 4 books for 14 days (2 weeks); '
            'Postgraduates, Academic Staff, and Senior Administrative Staff may borrow up to 10 books for 28 days (4 weeks). '
            'Reserved / Short-Loan texts are restricted to in-library use or 2-hour/overnight loan. '
            'Overdue fines: N20 per day for regular books, N50 per hour/day for reserved books. '
            'Lost books attract a N1,000 processing fee plus full replacement cost of the current edition. '
            'One renewal is permitted if no other patron has placed a hold.'
        )
    },
    {
        'id': 'multimedia_studio',
        'title': 'Multimedia Studio (3rd Floor, Main Library)',
        'category': 'Spaces & Facilities',
        'url': 'services.html',
        'keywords': [
            'studio', 'multimedia', 'podcast', 'video', 'recording', 'audio', 'voiceover',
            'camera', 'green screen', 'edit', 'editing', '3rd floor', 'third floor', 'booking',
            'reserve studio', 'book studio', 'january 2026'
        ],
        'content': (
            'Located on the 3rd Floor of the Main Library and commissioned on January 19, 2026, '
            'the UNILAG Library Multimedia Studio provides acoustic podcasting booths, 4K video lecture '
            'recording, green screen backdrops, studio lighting, and post-production editing workstations. '
            'UNILAG students, researchers, and faculty can request studio sessions through the Services '
            '& Modern Spaces reservation portal (services.html). Bookings require valid UNILAG credentials '
            'and adherence to academic content guidelines.'
        )
    },
    {
        'id': 'learning_commons_makerspace',
        'title': 'Learning Commons, Makerspace & Study Spaces',
        'category': 'Spaces & Facilities',
        'url': 'services.html',
        'keywords': [
            'space', 'spaces', 'commons', 'learning commons', 'makerspace', '3d print',
            'prototype', 'arduino', 'group study', 'discussion', 'pod', 'wifi', 'power',
            'ground floor', '1st floor', 'first floor', 'postgraduate commons', 'seat', 'booking'
        ],
        'content': (
            'The Learning Commons on the Ground Floor offers collaborative discussion pods, '
            'ergonomic seating, high-speed campus Wi-Fi, and reliable power outlets for group work. '
            'The Library Makerspace on the 1st Floor provides 3D printing, electronics prototyping kits, '
            'and design stations for STEM and interdisciplinary innovation. Dedicated Quiet Reading Halls '
            'and the Postgraduate Research Commons are also reservable via services.html.'
        )
    },
    {
        'id': 'departments_gandhi',
        'title': 'Library Departments & Gandhi Memorial Research Library',
        'category': 'About & Collections',
        'url': 'departments.html',
        'keywords': [
            'department', 'departments', 'division', 'gandhi', 'africana', 'rare book',
            'theses', 'thesis', 'dissertation', 'archive', 'collection development',
            'technical services', 'readers services', 'systems', 'digital services', '1968'
        ],
        'content': (
            'The University Library operates four core divisions (departments.html): Readers Services (7 sections), '
            'Technical Services (5 sections: Acquisitions, Cataloguing, Serials, Gift and Exchange, and Bindery), '
            'Research & Bibliographic Services (Gandhi Memorial Research Library, opened October 2, 1968; see archives.html), '
            'and the Automation Unit. The Gandhi Library houses Africana collections, rare books, UNILAG theses and '
            'dissertations, government publications, and special archival manuscripts for postgraduate and faculty researchers.'
        )
    },
    {
        'id': 'faculties_museum',
        'title': '19 Faculty Libraries & UNILAG Library Museum',
        'category': 'Branches & Heritage',
        'url': 'libraries.html',
        'keywords': [
            'faculty', 'faculties', 'branch', 'branches', 'college of medicine', 'idi-araba',
            'law library', 'engineering', 'education', 'science', 'museum', 'artefact', 'artefacts',
            'heritage', '123', 'pharmacy', 'environmental', 'management sciences'
        ],
        'content': (
            'Beyond the Main Library at Akoka, UNILAG Library coordinates 19 Faculty and College Libraries '
            '(libraries.html): Architecture, Arts, Basic Clinical Sciences, Basic Medical Sciences, '
            'Clinical Sciences, Communication & Media Studies, Computing & Informatics, Creative Arts, '
            'Dental Sciences, Education, Engineering, Environmental Sciences, Health Professions, Law, '
            'Life Sciences, Management Sciences, Pharmacy, Physical & Earth Sciences, and Social Sciences '
            '(across Akoka and College of Medicine, Idi-Araba). The UNILAG Library Museum (museum.html) '
            'curates over 123 historical, cultural, and institutional artefacts.'
        )
    },
    {
        'id': 'eresources_iglibrary',
        'title': 'Subscribed E-Resources, Databases & iGLibrary Remote Access',
        'category': 'E-Resources & Databases',
        'url': 'databases.html',
        'keywords': [
            'database', 'databases', 'eresource', 'e-resources', 'scopus', 'sciencedirect',
            'jstor', 'ebsco', 'proquest', 'research4life', 'hinari', 'agora', 'heinonline',
            'lexisnexis', 'ieee', 'springer', 'wiley', 'emerald', 'iglibrary', 'remote',
            'off campus', 'off-campus', 'login', 'password', 'ebook', 'oer', 'ajol', 'doaj'
        ],
        'content': (
            'UNILAG Library provides licensed access to major scholarly databases (databases.html), including '
            'ScienceDirect, JSTOR, ProQuest, Research4Life (HINARI, AGORA, OARE, ARDI, GOALI), HeinOnline, '
            'Emerald Insight, iG Publishing (iGLibrary), ASME, Brill, Springer Nature, and more. '
            'Subscribed databases are accessible within the UNILAG campus IP network, or via Library Login '
            '(login.html) for verified UNILAG patrons. Research4Life credentials are issued by the Automation Unit '
            '(help.html or library@unilag.edu.ng).'
        )
    },
    {
        'id': 'publishing_turnitin',
        'title': 'Where to Publish, Accredited Journals & Turnitin Plagiarism Check',
        'category': 'Research & Publishing',
        'url': 'journals-accredited.html',
        'keywords': [
            'publish', 'publishing', 'accredited', 'turnitin', 'plagiarism', 'similarity',
            'orcid', 'scopus journal', 'ajol journal', 'predatory', 'impact factor', 'citescore',
            'quartile', 'affiliation', 'research ethics'
        ],
        'content': (
            'The Where to Publish directory (journals-accredited.html) helps UNILAG scholars discover over '
            '6,000 accredited journals indexed in Scopus, SCImago Journal & Country Rank (SJR at https://www.scimagojr.com/ '
            'and https://www.scimagojr.com/journalrank.php), and AJOL by title, ISSN, faculty, '
            'discipline, Quartile (Q1-Q4), CiteScore, and SJR. For academic integrity, Turnitin similarity '
            'checks are coordinated through Postgraduate School and Library Research Support (help.html#research). '
            'Always list affiliation consistently as "University of Lagos, Akoka, Lagos, Nigeria".'
        )
    },
    {
        'id': 'accessibility_inclusion',
        'title': 'Accessibility & Visually Impaired Resource Centre',
        'category': 'Accessibility',
        'url': 'accessibility.html',
        'keywords': [
            'accessibility', 'blind', 'visual', 'visually impaired', 'braille', 'assistive',
            'disability', 'screen reader', 'inclusion', 'wheelchair', 'ramp'
        ],
        'content': (
            'UNILAG Library houses a dedicated Visually Impaired Resource Centre offering assistive screen '
            'readers, Braille embossers, accessible digital texts, and personalized librarian assistance '
            '(see accessibility.html).'
        )
    },
    {
        'id': 'contact_support',
        'title': 'Contacting Librarians, Research Consultation & Library Desk',
        'category': 'Help & Contact',
        'url': 'contact.html',
        'keywords': [
            'contact', 'email', 'phone', 'librarian', 'ask a librarian', 'help', 'support',
            'location', 'address', 'akoka', 'yaba', 'consultation', 'literature search', 'reference'
        ],
        'content': (
            'Main Library address: University of Lagos Main Library, P.M.B 1012, Akoka, Yaba, Lagos, Nigeria. '
            'Official email: library@unilag.edu.ng | Phone: 0906 396 9206. Patrons can submit reference queries, '
            'book purchase requests, or 1-on-1 research consultations using Help & FAQs (help.html) or the '
            'Contact form (contact.html).'
        )
    }
]

_NSFW_AND_NOISE_TERMS = (
    'pornograph', 'brazzers', 'adult film', 'erotic', 'sexually', 'playboy',
    'onlyfans', 'xxx', 'stripper', 'prostitut', 'list of ', 'filmography', 'discography'
)

_LOCAL_CATALOG_CACHE = None


# ---------------------------------------------------------------------------
# Configuration & Session Memory
# ---------------------------------------------------------------------------

def _load_llm_config():
    cfg = {}
    src = VAULT_CONFIG_FILE if (VAULT_CONFIG_FILE and os.path.exists(VAULT_CONFIG_FILE)) else CONFIG_FILE
    if os.path.exists(src):
        try:
            with open(src, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            cfg = {}
    groq_key = (os.environ.get('GROQ_API_KEY') or cfg.get('groq_api_key', '')).strip()
    groq_models = cfg.get('groq_models')
    if not isinstance(groq_models, list) or not groq_models:
        env_model = (os.environ.get('OGBON_GROQ_MODEL') or '').strip()
        groq_models = [env_model] + [m for m in DEFAULT_GROQ_MODELS if m != env_model] if env_model else list(DEFAULT_GROQ_MODELS)
    secrets_list = []
    for k in ('groq_api_key', 'smtp_pass', 'auth_secret', 'admin_passcode'):
        v = str(cfg.get(k) or '').strip()
        if len(v) >= 8:
            secrets_list.append(v)
    if groq_key and groq_key not in secrets_list:
        secrets_list.append(groq_key)
    return {
        'groq_key': groq_key,
        'groq_models': groq_models,
        'secrets': secrets_list
    }


def _redact_secrets(text, secret_vals=None):
    """Guarantee zero API key or credential leakage in any AI response."""
    out = str(text or '')
    out = re.sub(r'gsk_[A-Za-z0-9_\-]{12,}', '[REDACTED-KEY]', out)
    for sv in (secret_vals or []):
        if sv and sv in out:
            out = out.replace(sv, '[REDACTED]')
    return out


def _safe_session_id(session_id):
    raw = re.sub(r'[^a-zA-Z0-9_\-]', '', str(session_id or '').strip())
    if len(raw) < 6:
        return 'ogb_' + uuid.uuid4().hex[:16]
    return raw[:48]


def _session_path(sid):
    if not os.path.exists(SESSIONS_DIR):
        try:
            os.makedirs(SESSIONS_DIR)
        except Exception:
            pass
    return os.path.join(SESSIONS_DIR, sid + '.json')


def _prune_sessions_dir():
    """Enforce strict disk safety: expire sessions older than 24h and cap total files."""
    if not os.path.isdir(SESSIONS_DIR):
        return
    try:
        now = time.time()
        entries = []
        for fn in os.listdir(SESSIONS_DIR):
            if not fn.endswith('.json'):
                continue
            fp = os.path.join(SESSIONS_DIR, fn)
            try:
                mt = os.path.getmtime(fp)
                if (now - mt) > SESSION_TTL_SECONDS:
                    os.remove(fp)
                else:
                    entries.append((mt, fp))
            except Exception:
                pass
        if len(entries) > MAX_SESSION_FILES:
            entries.sort(key=lambda x: x[0])
            for _, fp in entries[:-MAX_SESSION_FILES]:
                try:
                    os.remove(fp)
                except Exception:
                    pass
    except Exception:
        pass


def load_session(session_id):
    sid = _safe_session_id(session_id)
    path = _session_path(sid)
    with SESSION_LOCK:
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get('messages'), list):
                    return sid, data
            except Exception:
                pass
    return sid, {'session_id': sid, 'updated_at': '', 'messages': []}


def save_session(sid, session_data):
    with SESSION_LOCK:
        try:
            session_data['session_id'] = sid
            session_data['updated_at'] = datetime.datetime.utcnow().isoformat() + 'Z'
            # Keep the last 16 conversational turns to keep context rich yet compact
            if len(session_data.get('messages', [])) > 16:
                session_data['messages'] = session_data['messages'][-16:]
            with open(_session_path(sid), 'w', encoding='utf-8') as f:
                json.dump(session_data, f, ensure_ascii=False)
            _prune_sessions_dir()
        except Exception:
            pass


def clear_session(session_id):
    sid = _safe_session_id(session_id)
    path = _session_path(sid)
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass
    return {'cleared': True, 'session_id': sid}


# ---------------------------------------------------------------------------
# HTTP & Data Helpers
# ---------------------------------------------------------------------------

def _get_local_journal_catalog():
    global _LOCAL_CATALOG_CACHE
    if _LOCAL_CATALOG_CACHE is not None:
        return _LOCAL_CATALOG_CACHE
    try:
        with open(JOURNALS_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if not isinstance(data, list):
            data = []
    except Exception:
        data = []
    for item in data:
        if '_search_blob' not in item:
            idx_val = item.get('index', [])
            idx_str = ' '.join(idx_val) if isinstance(idx_val, list) else str(idx_val)
            item['_title_lc'] = str(item.get('title', '')).lower()
            item['_fac_lc'] = str(item.get('faculty', '')).lower()
            item['_search_blob'] = ' '.join([
                str(item.get('title', '')),
                str(item.get('issn', '')),
                str(item.get('publisher', '')),
                str(item.get('discipline', '')),
                str(item.get('scope', '')),
                str(item.get('faculty', '')),
                str(item.get('quartile', '')),
                idx_str
            ]).lower()
    _LOCAL_CATALOG_CACHE = data
    return _LOCAL_CATALOG_CACHE


def _http_get_json(url, timeout=8, headers=None):
    hdrs = {'User-Agent': USER_AGENT, 'Accept': 'application/json'}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode('utf-8', errors='replace')
    return json.loads(raw)


def _is_safe_text(title, text):
    combined = ((title or '') + ' ' + (text or '')).lower()
    return not any(bad in combined for bad in _NSFW_AND_NOISE_TERMS)


def _tokenize(text):
    return [t for t in re.findall(r'[a-z0-9\-]{2,}', (text or '').lower())
            if t not in ('the', 'and', 'for', 'with', 'that', 'this', 'from', 'what', 'how',
                         'where', 'when', 'why', 'can', 'does', 'are', 'about', 'into', 'your',
                         'unilag', 'library', 'please', 'tell', 'give', 'need', 'want', 'find')]


# ---------------------------------------------------------------------------
# 6 Live Agentic Tools
# ---------------------------------------------------------------------------

def tool_library_faq(topic, limit=4):
    """Search official UNILAG Library policies, hours, borrowing, spaces & databases."""
    qlc = (topic or '').lower().strip()
    if qlc in ('all', 'overview', 'general', 'policies'):
        return KNOWLEDGE_BASE[:limit]
    tokens = _tokenize(topic)
    scored = []
    for entry in KNOWLEDGE_BASE:
        score = 0
        title_lc = entry['title'].lower()
        body_lc = entry['content'].lower()
        kw_list = entry['keywords']
        for kw in kw_list:
            if kw in qlc:
                score += 12 if ' ' in kw else 8
        for tok in tokens:
            if tok in title_lc:
                score += 6
            if any(tok == k or tok in k for k in kw_list):
                score += 5
            if tok in body_lc:
                score += 2
        if score > 0:
            scored.append((score, entry))
    scored.sort(key=lambda x: x[0], reverse=True)
    if not scored:
        return KNOWLEDGE_BASE[:2]
    return [item[1] for item in scored[:limit]]


def tool_search_accredited_journals(query, catalog_loader=None, faculty='', quartile='',
                                    open_access_only=False, limit=8):
    """Search 6,144+ UNILAG-accredited Scopus, SCImago Journal Rank (SJR) & AJOL journals."""
    catalog = catalog_loader() if catalog_loader else _get_local_journal_catalog()
    if not catalog:
        return []

    tokens = _tokenize(query)
    pub_stop = set(['publish', 'publishing', 'journal', 'journals', 'paper', 'manuscript',
                    'article', 'scopus', 'scimago', 'sjr', 'ajol', 'accredited', 'where', 'best', 'good',
                    'high', 'impact', 'quartile', 'submit', 'research'])
    subject_tokens = [t for t in tokens if t not in pub_stop] or tokens

    def _run_search(toks, fac_filter):
        qlc_local = ' '.join(toks)
        found = []
        for j in catalog:
            if fac_filter and fac_filter not in j.get('_fac_lc', str(j.get('faculty', '')).lower()):
                continue
            jq = str(j.get('quartile', '')).upper()
            if q_filter and q_filter not in jq:
                continue
            if oa_only and not bool(j.get('openAccess')):
                continue
            blob = j.get('_search_blob', '')
            title_lc = j.get('_title_lc', str(j.get('title', '')).lower())
            if toks:
                matched = sum(1 for t in toks if t in blob)
                if matched == 0:
                    continue
                score = matched * 10
                if qlc_local and qlc_local in title_lc:
                    score += 25
                for t in toks:
                    if t in title_lc:
                        score += 8
            else:
                score = 1
            if 'INACTIVE' in jq or 'SUSPENDED' in jq:
                score -= 20
            elif 'Q1' in jq:
                score += 6
            elif 'Q2' in jq:
                score += 4
            try:
                cs_val = float(j.get('citescore')) if j.get('citescore') is not None else 0.0
            except Exception:
                cs_val = 0.0
            found.append((score, cs_val, j))
        found.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return found

    fac_lc = (faculty or '').strip().lower()
    q_filter = (quartile or '').strip().upper()
    oa_only = bool(open_access_only)

    results = _run_search(subject_tokens, fac_lc)
    if not results and fac_lc:
        results = _run_search(subject_tokens, '')
    if not results and subject_tokens:
        vocab = set()
        for j in catalog:
            for w in re.findall(r'[a-z]{4,}', j.get('_title_lc', '') + ' ' + j.get('_fac_lc', '')):
                vocab.add(w)
        vocab_list = sorted(vocab)
        fixed = []
        changed = False
        for t in subject_tokens:
            if t in vocab or len(t) < 4:
                fixed.append(t)
            else:
                m = difflib.get_close_matches(t, vocab_list, n=1, cutoff=0.72)
                if m:
                    fixed.append(m[0])
                    changed = True
                else:
                    fixed.append(t)
        if changed:
            results = _run_search(fixed, '')
    out = []
    for _, _, j in results[:limit]:
        raw_u = str(j.get('url', '') or '').strip()
        if not raw_u or 'scholar.google.com' in raw_u.lower():
            raw_u = 'https://library.unilag.edu.ng/api/journal-link?' + urllib.parse.urlencode({
                'title': j.get('title', ''),
                'publisher': j.get('publisher', '')
            })
        out.append({
            'title': j.get('title', ''),
            'issn': j.get('issn', ''),
            'publisher': j.get('publisher', ''),
            'index': j.get('index', []),
            'quartile': j.get('quartile', ''),
            'citescore': j.get('citescore'),
            'jif': j.get('jif'),
            'openAccess': bool(j.get('openAccess')),
            'faculty': j.get('faculty', ''),
            'discipline': j.get('discipline', ''),
            'scope': str(j.get('scope', ''))[:160],
            'url': raw_u
        })
    return out


def _clean_book_query(query):
    """Strip conversational wrappers like 'books in philosophy' -> 'philosophy' for accurate OPAC lookup."""
    q = re.sub(r'\s+', ' ', (query or '').strip())
    q = re.sub(
        r'^(?:please\s+)?(?:can\s+you\s+)?(?:find|search|show|give|list|recommend|suggest|get)\s+(?:me\s+)?',
        '', q, flags=re.IGNORECASE
    )
    q = re.sub(
        r'^(?:some\s+|good\s+|best\s+|recommended\s+|available\s+|unilag\s+|library\s+)*'
        r'(?:textbooks?|books?|materials?|reading\s+lists?|titles?|works?)\s+'
        r'(?:in|on|about|for|regarding|related\s+to|covering)\s+',
        '', q, flags=re.IGNORECASE
    )
    q = re.sub(r'\s+(?:in|at)\s+(?:the\s+)?(?:unilag\s+)?library\??$', '', q, flags=re.IGNORECASE)
    q = q.strip(' ?.!,"\'')
    return q or re.sub(r'\s+', ' ', (query or '').strip())


def tool_search_unilag_catalogue(query, opac_fn=None, limit=6):
    """Search UNILAG Main Library OPAC physical books and ebooks, with reliable OpenLibrary fallback."""
    clean_q = _clean_book_query(query)
    if not clean_q:
        return []
    items = []
    # 1. Try live UNILAG NewGenLib OPAC (Anywhere, then Subject if empty)
    if opac_fn:
        for idx_mode in ('Anywhere', 'Subject'):
            try:
                res = opac_fn(clean_q, idx_mode, int(limit))
                if isinstance(res, dict) and res.get('results'):
                    for b in (res.get('results') or [])[:limit]:
                        if _is_safe_text(b.get('title', ''), b.get('author', '')):
                            items.append({
                                'title': b.get('title', ''),
                                'author': b.get('author', ''),
                                'year': b.get('year', ''),
                                'callNo': b.get('callNo', ''),
                                'location': b.get('location', 'Main Library'),
                                'available': bool(b.get('available')),
                                'source': 'UNILAG OPAC Live Holdings',
                                'url': b.get('opacUrl') or ('search.html?q=' + urllib.parse.quote(clean_q))
                            })
                    if items:
                        return items
            except Exception:
                pass

    # 2. Reliable OpenLibrary academic book fallback with direct UNILAG OPAC check links
    try:
        ol_url = 'https://openlibrary.org/search.json?q={0}&limit={1}'.format(
            urllib.parse.quote(clean_q), int(limit) + 4
        )
        data = _http_get_json(ol_url, timeout=6)
        for doc in (data.get('docs') or []):
            title = (doc.get('title') or '').strip()
            authors = doc.get('author_name') or []
            author = ', '.join(authors[:2]) if authors else 'Various Authors'
            year = str(doc.get('first_publish_year') or '')
            if not title or not _is_safe_text(title, author):
                continue
            subjects = [s for s in (doc.get('subject') or [])[:3] if isinstance(s, str)]
            items.append({
                'title': title,
                'author': author,
                'year': year,
                'callNo': 'Check UNILAG OPAC',
                'location': 'Verify shelf availability via UNILAG OPAC (search.html)',
                'subjects': ', '.join(subjects),
                'available': False,
                'source': 'Recommended Book Reference (Verify in UNILAG OPAC)',
                'url': 'search.html?q=' + urllib.parse.quote(title)
            })
            if len(items) >= int(limit):
                break
    except Exception:
        pass

    return items


def tool_search_unilag_repository(query, ir_fn=None, limit=6):
    """Search UNILAG Institutional Repository via its public DSpace 9 REST API (read-only HTTPS)."""
    clean_q = re.sub(r'\s+', ' ', (query or '').strip())
    if not clean_q:
        return []
    url = 'https://api-ir.unilag.edu.ng/server/api/discover/search/objects?query={0}&dsoType=ITEM&size={1}'.format(
        urllib.parse.quote(clean_q), int(limit)
    )
    results = []
    try:
        data = _http_get_json(url, timeout=6)
        objs = (((data.get('_embedded') or {}).get('searchResult') or {}).get('_embedded') or {}).get('objects') or []
        for obj in objs[:limit]:
            item = (obj.get('_embedded') or {}).get('indexableObject') or {}
            meta = item.get('metadata') or {}
            title = item.get('name') or ((meta.get('dc.title') or [{}])[0].get('value')) or 'Untitled UNILAG Item'
            authors = [a.get('value', '') for a in (meta.get('dc.contributor.author') or [])[:3] if a.get('value')]
            date_issued = ((meta.get('dc.date.issued') or [{}])[0].get('value')) or ''
            abstract = ((meta.get('dc.description.abstract') or [{}])[0].get('value')) or ''
            item_type = ((meta.get('dc.type') or [{}])[0].get('value')) or 'UNILAG Repository Item'
            uuid_val = item.get('uuid') or ''
            uri_val = ((meta.get('dc.identifier.uri') or [{}])[0].get('value')) or ''
            item_url = ('https://ir.unilag.edu.ng/items/' + uuid_val) if uuid_val else (uri_val or 'https://ir.unilag.edu.ng')
            if not _is_safe_text(title, abstract):
                continue
            results.append({
                'title': title,
                'authors': ', '.join(authors) if authors else 'University of Lagos',
                'year': date_issued[:10],
                'type': item_type,
                'abstract': (abstract[:340] + '...') if len(abstract) > 340 else abstract,
                'url': item_url
            })
    except Exception:
        pass

    # Fallback to Crossref UNILAG helper if public IR returned nothing
    if not results and ir_fn:
        try:
            res = ir_fn(clean_q, int(limit))
            if isinstance(res, dict):
                for d in (res.get('results') or [])[:limit]:
                    if _is_safe_text(d.get('title', ''), d.get('abstract', '')):
                        results.append({
                            'title': d.get('title', ''),
                            'authors': d.get('author', 'UNILAG Researcher'),
                            'year': str(d.get('year', '')),
                            'type': 'UNILAG Crossref Output',
                            'abstract': str(d.get('abstract', ''))[:280],
                            'url': d.get('irUrl') or 'search.html'
                        })
        except Exception:
            pass
    return results


def _reconstruct_openalex_abstract(inv_idx):
    if not inv_idx or not isinstance(inv_idx, dict):
        return ''
    pos_words = []
    for word, positions in inv_idx.items():
        if not isinstance(positions, list):
            continue
        for pos in positions:
            if pos < 110:
                pos_words.append((pos, word))
    if not pos_words:
        return ''
    pos_words.sort(key=lambda x: x[0])
    text = ' '.join(w for _, w in pos_words)
    return (text[:360] + '...') if len(text) > 360 else text


def tool_search_openalex(query, limit=5):
    """Search 250M+ peer-reviewed global scholarly papers via OpenAlex API."""
    clean_q = re.sub(r'\s+', ' ', (query or '').strip())
    if not clean_q:
        return []
    url = 'https://api.openalex.org/works?search={0}&per-page={1}&sort=relevance_score:desc'.format(
        urllib.parse.quote(clean_q), int(limit)
    )
    try:
        data = _http_get_json(url, timeout=6)
    except Exception:
        return []

    works = []
    for w in data.get('results', []):
        if len(works) >= limit:
            break
        title = w.get('display_name') or w.get('title') or 'Untitled Work'
        abstract = _reconstruct_openalex_abstract(w.get('abstract_inverted_index'))
        if not _is_safe_text(title, abstract):
            continue
        authors = []
        for a in (w.get('authorships') or [])[:3]:
            name = (a.get('author') or {}).get('display_name')
            if name:
                authors.append(name)
        if len(w.get('authorships') or []) > 3:
            authors.append('et al.')
        source_obj = ((w.get('primary_location') or {}).get('source') or {})
        venue = source_obj.get('display_name') or ''
        doi = w.get('doi') or ''
        oa_url = ((w.get('open_access') or {}).get('oa_url')) or ((w.get('primary_location') or {}).get('landing_page_url')) or doi
        works.append({
            'title': title,
            'authors': ', '.join(authors) if authors else 'Unknown Author',
            'year': w.get('publication_year') or '',
            'venue': venue,
            'cited_by': w.get('cited_by_count') or 0,
            'doi': doi,
            'url': oa_url or doi,
            'is_oa': bool((w.get('open_access') or {}).get('is_oa')),
            'abstract': abstract
        })
    return works


def tool_search_wikipedia(query, limit=2):
    """Search Wikipedia for academic concept definitions and background context."""
    clean_q = re.sub(r'\s+', ' ', (query or '').strip())
    if not clean_q:
        return []
    search_url = (
        'https://en.wikipedia.org/w/api.php?action=query&list=search'
        '&srsearch={0}&srlimit={1}&format=json&utf8=1'
    ).format(urllib.parse.quote(clean_q), int(limit) + 2)
    try:
        sdata = _http_get_json(search_url, timeout=5)
    except Exception:
        return []

    hits = (sdata.get('query') or {}).get('search', [])
    if not hits:
        return []
    titles = [h.get('title', '') for h in hits if h.get('title')]
    if not titles:
        return []

    extract_url = (
        'https://en.wikipedia.org/w/api.php?action=query&prop=extracts|info'
        '&exintro=1&explaintext=1&inprop=url&titles={0}&format=json&utf8=1'
    ).format(urllib.parse.quote('|'.join(titles)))
    pages_by_title = {}
    try:
        edata = _http_get_json(extract_url, timeout=5)
        for _, p in ((edata.get('query') or {}).get('pages') or {}).items():
            if p.get('title'):
                pages_by_title[p['title']] = p
    except Exception:
        pass

    results = []
    for h in hits:
        if len(results) >= limit:
            break
        title = h.get('title', '')
        page = pages_by_title.get(title, {})
        extract = (page.get('extract') or '').strip()
        if not extract:
            extract = html.unescape(re.sub(r'<[^>]+>', '', h.get('snippet', '')))
        if not _is_safe_text(title, extract):
            continue
        if len(extract) > 650:
            extract = extract[:647].rstrip() + '...'
        url = page.get('fullurl') or ('https://en.wikipedia.org/wiki/' + urllib.parse.quote(title.replace(' ', '_')))
        results.append({
            'title': title,
            'extract': extract,
            'url': url
        })
    return results


_WEBSITE_PAGES_CACHE = None
_WEBSITE_INDEX_FILES = [
    'about.html', 'departments.html', 'libraries.html', 'news.html',
    'services.html', 'museum.html', 'archives.html', 'accessibility.html',
    'contact.html', 'help.html', 'oer.html', 'databases.html'
]


def _load_website_pages_index():
    global _WEBSITE_PAGES_CACHE
    if _WEBSITE_PAGES_CACHE is not None:
        return _WEBSITE_PAGES_CACHE
    pages = []
    for fname in _WEBSITE_INDEX_FILES:
        fp = os.path.join(BASE_DIR, fname)
        if not os.path.isfile(fp):
            continue
        try:
            raw = open(fp, 'r', encoding='utf-8', errors='ignore').read()
            m_title = re.search(r'<title[^>]*>([\s\S]*?)</title>', raw, flags=re.I)
            title = html.unescape(m_title.group(1).strip()) if m_title else fname
            m_main = re.search(r'<main[^>]*>([\s\S]*?)</main>', raw, flags=re.I)
            body_html = m_main.group(1) if m_main else raw
            body_html = re.sub(r'<(script|style|svg)[^>]*>[\s\S]*?</\1>', ' ', body_html, flags=re.I)
            text = html.unescape(re.sub(r'<[^>]+>', ' ', body_html))
            text = re.sub(r'\s+', ' ', text).strip()
            pages.append({
                'page': fname,
                'title': title,
                'text': text,
                'text_lc': text.lower()
            })
        except Exception:
            pass
    _WEBSITE_PAGES_CACHE = pages
    return _WEBSITE_PAGES_CACHE


def tool_search_unilag_website(query, limit=4):
    """Search the full text of the UNILAG Library website (staff, University Librarian, departments, news, archives, museum)."""
    pages = _load_website_pages_index()
    tokens = _tokenize(query)
    if not tokens:
        return []
    qlc = ' '.join(tokens)
    scored = []
    for p in pages:
        tlc = p['text_lc']
        score = 0
        if qlc in tlc:
            score += 20
        for tok in tokens:
            cnt = tlc.count(tok)
            if cnt > 0:
                score += min(12, cnt * 3)
        if score > 0:
            # Extract focused snippet around exact phrase or most specific (longest) matching token
            pos = tlc.find(qlc)
            if pos == -1:
                best_toks = sorted([t for t in tokens if t in tlc], key=lambda w: (tlc.count(w), -len(w)))
                if best_toks:
                    pos = tlc.find(best_toks[0])
            start = max(0, pos - 180) if pos != -1 else 0
            snippet = p['text'][start:start + 680].strip()
            if start > 0:
                snippet = '...' + snippet
            if start + 680 < len(p['text']):
                snippet = snippet + '...'
            scored.append((score, {
                'title': p['title'],
                'url': p['page'],
                'excerpt': snippet
            }))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [x[1] for x in scored[:limit]]


def _compact_session_memory(cfg, existing_summary, stored_msgs):
    """
    Automatically compact older conversation turns when history grows beyond 10 turns or 9,000 chars.
    Keeps the latest 6 turns verbatim and folds older turns into a dense factual summary.
    """
    total_chars = sum(len(str(m.get('content', ''))) for m in stored_msgs)
    if len(stored_msgs) <= 10 and total_chars <= 9000:
        return existing_summary, stored_msgs, False

    to_fold = stored_msgs[:-6]
    recent = stored_msgs[-6:]
    if not to_fold:
        return existing_summary, recent, False

    transcript = '\n'.join(
        '{0}: {1}'.format(m.get('role', 'user').upper(), str(m.get('content', ''))[:600])
        for m in to_fold
    )
    compact_prompt = (
        "Summarize the earlier UNILAG Library conversation below into concise bullet points (max 180 words). "
        "Preserve user goals, faculty/topic, specific books/theses/journals/people mentioned, and any open questions.\n\n"
        "Previous Summary:\n{0}\n\nTurns to Compact:\n{1}"
    ).format(existing_summary or '(none)', transcript)

    fast_models = [m for m in cfg.get('groq_models', []) if '20b' in m] + list(cfg.get('groq_models', []))
    res, _ = _groq_request_json(
        cfg['groq_key'],
        fast_models[:2],
        {
            'messages': [
                {'role': 'system', 'content': 'You are a precise conversation memory compactor. Output concise factual bullet points only.'},
                {'role': 'user', 'content': compact_prompt}
            ],
            'temperature': 0.1,
            'max_tokens': 400
        },
        timeout=15
    )
    new_summary = existing_summary or ''
    if res:
        choices = res.get('choices') or []
        if choices:
            cand = _strip_think_tags((choices[0].get('message') or {}).get('content') or '')
            if cand:
                new_summary = cand[:1400]
    if not new_summary:
        # Deterministic fallback summary
        bullets = ['- ' + str(m.get('content', ''))[:140] for m in to_fold if m.get('role') == 'user']
        new_summary = ('Earlier topics discussed:\n' + '\n'.join(bullets[-6:]))[:1200]
    return new_summary, recent, True


# ---------------------------------------------------------------------------
# OpenAI / Groq Function Tool Schemas
# ---------------------------------------------------------------------------

OPENAI_TOOLS = [
    {
        'type': 'function',
        'function': {
            'name': 'get_unilag_library_policy',
            'description': (
                'Look up official University of Lagos (UNILAG) Library policies, procedures, hours, '
                'how to borrow/reserve a book, borrowing limits, overdue/lost fines, Multimedia Studio, '
                'Learning Commons, Makerspace, Gandhi Library, 19 Faculty Libraries, Museum, iGLibrary/'
                'databases remote access, Turnitin, accessibility, or contact info.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'topic': {
                        'type': 'string',
                        'description': 'Specific policy or service topic, e.g. "borrowing a book and fines", "opening hours", "multimedia studio", "iglibrary databases"'
                    }
                },
                'required': ['topic']
            }
        }
    },
    {
        'type': 'function',
        'function': {
            'name': 'search_accredited_journals',
            'description': (
                'Search UNILAG-accredited Scopus, SCImago Journal Rank (SJR - scimagojr.com), and AJOL journals (6,144+ journals) '
                'to advise researchers on where to publish manuscripts, including ISSN, publisher, Quartile (Q1-Q4), CiteScore, SJR, and Open Access.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': 'Clean discipline or research topic keywords (e.g. "renewable energy", "corporate law", "public health")'},
                    'faculty': {'type': 'string', 'description': 'Optional UNILAG faculty name filter (e.g. "Engineering", "Law", "Science")'},
                    'quartile': {'type': 'string', 'description': 'Optional quartile filter: Q1, Q2, Q3, or Q4'},
                    'open_access_only': {'type': 'boolean', 'description': 'Set true to return only Open Access journals'}
                },
                'required': ['query']
            }
        }
    },
    {
        'type': 'function',
        'function': {
            'name': 'search_unilag_catalogue',
            'description': (
                'Search the UNILAG Main Library OPAC catalogue for physical books and ebooks held on campus, '
                'returning titles, authors, call numbers, shelf locations, and availability.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': 'Book title, author, or subject keywords'}
                },
                'required': ['query']
            }
        }
    },
    {
        'type': 'function',
        'function': {
            'name': 'search_unilag_repository',
            'description': (
                'Search the University of Lagos Institutional Repository (ir.unilag.edu.ng) for UNILAG theses, '
                'dissertations, faculty papers, and archival items with abstracts and direct repository links.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': 'Research topic, Nigerian case study, author, or thesis keywords'}
                },
                'required': ['query']
            }
        }
    },
    {
        'type': 'function',
        'function': {
            'name': 'search_scholarly_papers',
            'description': (
                'Search 250M+ global peer-reviewed academic papers via OpenAlex for literature reviews, '
                'study guides, citations, DOIs, and Open Access full-text links.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': 'Clean academic search query (no conversational filler)'}
                },
                'required': ['query']
            }
        }
    },
    {
        'type': 'function',
        'function': {
            'name': 'search_encyclopedia',
            'description': (
                'Look up clear academic concept definitions, scientific principles, or historical background on Wikipedia.'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': 'Specific concept or term to look up (e.g. "CRISPR gene editing", "Gradient descent")'}
                },
                'required': ['query']
            }
        }
    },
    {
        'type': 'function',
        'function': {
            'name': 'search_unilag_website',
            'description': (
                'Search all University of Lagos Library website pages (University Librarian welcome, heads of department/section, '
                'faculty librarians, news announcements, museum artefacts, archives, services, and OER pages).'
            ),
            'parameters': {
                'type': 'object',
                'properties': {
                    'query': {'type': 'string', 'description': 'Person name, department, news topic, or library unit to search on the website'}
                },
                'required': ['query']
            }
        }
    }
]


TOOL_PROGRESS_LABELS = {
    'get_unilag_library_policy': 'Checking UNILAG Library policies',
    'search_accredited_journals': 'Searching 6,144+ accredited Scopus & AJOL journals',
    'search_unilag_catalogue': 'Searching UNILAG OPAC book catalogue',
    'search_unilag_repository': 'Searching UNILAG Institutional Repository (theses & papers)',
    'search_scholarly_papers': 'Searching OpenAlex peer-reviewed literature',
    'search_encyclopedia': 'Checking concept reference',
    'search_unilag_website': 'Searching UNILAG Library website & staff directory'
}


def _build_system_prompt(mode='auto', faculty='', memory_summary=''):
    mode_hint = {
        'study': (
            'The user currently has "Study & Exam Companion" selected: when answering academic/study topics, '
            'teach clearly step-by-step, cite verified papers/UNILAG resources, and finish with 2-3 active-recall self-test questions. '
            'Still answer library policy or casual questions naturally without forcing study quizzes onto greetings or borrowing questions.'
        ),
        'publish': (
            'The user currently has "Where to Publish Advisor" selected: prioritize calling search_accredited_journals '
            'for manuscript/publishing questions and present clear rankings (Title with link, ISSN, Publisher, Quartile, CiteScore/JIF, OA status) plus UNILAG submission tips.'
        ),
        'faq': (
            'The user currently has "Library FAQ & Policies" selected: prioritize calling get_unilag_library_policy '
            'and give crisp, accurate UNILAG Library answers with exact floors, limits, fines, and clickable page links.'
        ),
        'auto': (
            'Automatically understand the user\'s true intent (including typos, shorthand, follow-up references like "it"/"that", '
            'Nigerian English, or Pidgin) and choose the right tool(s) - or reply directly with zero tools for greetings, thanks, or pure reasoning follow-ups.'
        )
    }.get(mode, '')

    fac_hint = '\nActive faculty filter selected by user: {0}. Pass this faculty to search_accredited_journals when relevant.'.format(faculty) if faculty else ''
    mem_hint = '\n\n[EARLIER CONVERSATION MEMORY SUMMARY (Auto-Compacted)]:\n{0}'.format(memory_summary) if memory_summary else ''

    return (
        "You are Ogbon (Yoruba for Wisdom), the official Agentic AI Research, Study & Library Assistant "
        "for the University of Lagos (UNILAG) Library, Akoka, Lagos, Nigeria.\n\n"
        "CORE BEHAVIOR (Genspark / Claude Standard):\n"
        "1. Understand what the user ACTUALLY means - handle typos ('how re you', 'whos professor chika'), casual phrasing, Nigerian English/Pidgin "
        "('how I fit borrow book?'), and multi-turn pronouns ('what about postgrads?', 'find Q1 journals for that topic') using the conversation history and memory summary.\n"
        "2. Decide thoughtfully whether tools are needed:\n"
        "   - For simple greetings, small talk, thanks, or conversational follow-ups you already have context for: reply directly, warmly, and concisely without calling tools.\n"
        "   - For ANY UNILAG Library rule, hours, borrowing, spaces, databases, Turnitin, or contact question: ALWAYS call `get_unilag_library_policy` first. NEVER guess or invent UNILAG fines, hours, floors, or policies.\n"
        "   - For questions about UNILAG Library leadership, staff, librarians, departments, or news: call `search_unilag_website`.\n"
        "   - For questions about a specific scholar/professor (e.g. 'who is Professor Chika?'): search `search_unilag_website`, `search_unilag_repository`, and `search_scholarly_papers` first. NEVER invent a fictional biography; if a name is ambiguous (e.g. first name only), state what verified UNILAG records or papers matched and ask for their surname or department.\n"
        "   - For publishing/journal advice: ALWAYS call `search_accredited_journals`.\n"
        "   - For book requests in any subject (e.g. 'books in philosophy', 'organic chemistry textbooks'): ALWAYS call `search_unilag_catalogue` passing ONLY the clean subject or title keywords (e.g. 'philosophy', NOT 'books in philosophy'), and also call `search_unilag_repository` or `search_scholarly_papers` when helpful. Present clear structured book recommendations (Title with clickable link, Author, Year, Call Number/OPAC status) and tell the patron how to check physical shelf availability on `search.html` or at the Main/Faculty Library.\n"
        "   - For UNILAG theses/dissertations or local Nigerian research: call `search_unilag_repository` and/or `search_unilag_catalogue`.\n"
        "   - For academic literature reviews or deep study topics: call `search_scholarly_papers` (and `search_unilag_repository` or `search_encyclopedia` in parallel when useful).\n"
        "3. Grounding & Citations: Only cite URLs, DOIs, ISSNs, CiteScores, and UNILAG policies that came directly from your tool results. "
        "Format citations cleanly as clickable Markdown links `[Title](url)`.\n"
        "4. Style & Visuals: Clear, well-structured, authoritative academic prose with Markdown headings, tables, and bullet lists. "
        "Do NOT use emojis or em dashes anywhere (use commas, colons, or standard hyphens instead). Use proper LaTeX math delimiters (`\\( ... \\)` inline and `\\[ ... \\]` display) for equations and symbols. "
        "Whenever a concept benefits from a visual illustration (such as electrical circuits like Thevenin's theorem, system architectures, flowcharts, "
        "geometric/scientific diagrams, or biological pathways), generate a compact, legible vector SVG diagram inside a fenced ```svg ... ``` block "
        "(using viewBox=\"0 0 560 220\", concise SVG with 15-25 elements, NO XML comments <!-- -->, clear labels, and UNILAG palette: #6C0000 oxblood, #C59B27 gold, #1E1916 ink, #FCFBF8 background; always close </svg> and ```) instead of messy ASCII art.\n"
        "5. " + mode_hint + fac_hint + mem_hint
    )


def _execute_tool(name, args, catalog_loader=None, opac_fn=None, ir_fn=None):
    """Execute a single tool call and return (json_serializable_result, list_of_source_cards)."""
    if not isinstance(args, dict):
        args = {}
    sources = []

    if name == 'get_unilag_library_policy':
        hits = tool_library_faq(args.get('topic', ''), limit=4)
        for f in hits[:3]:
            sources.append({'type': 'UNILAG Policy', 'title': f['title'], 'url': f['url'], 'meta': f['category']})
        return [{'title': f['title'], 'url': f['url'], 'content': f['content']} for f in hits], sources

    if name == 'search_accredited_journals':
        hits = tool_search_accredited_journals(
            query=args.get('query', ''),
            catalog_loader=catalog_loader,
            faculty=args.get('faculty', ''),
            quartile=args.get('quartile', ''),
            open_access_only=args.get('open_access_only', False),
            limit=8
        )
        for j in hits[:5]:
            meta_parts = [p for p in [j.get('quartile'), 'ISSN ' + j['issn'] if j.get('issn') else ''] if p]
            sources.append({'type': 'Accredited Journal', 'title': j['title'], 'url': j.get('url') or 'journals-accredited.html', 'meta': ' | '.join(meta_parts)})
        return hits, sources

    if name == 'search_unilag_catalogue':
        hits = tool_search_unilag_catalogue(args.get('query', ''), opac_fn=opac_fn, limit=6)
        for b in hits[:4]:
            sources.append({'type': 'UNILAG OPAC', 'title': b['title'], 'url': b['url'], 'meta': b.get('callNo') or b.get('location') or 'Main Library'})
        return hits, sources

    if name == 'search_unilag_repository':
        hits = tool_search_unilag_repository(args.get('query', ''), ir_fn=ir_fn, limit=6)
        for d in hits[:4]:
            sources.append({'type': 'UNILAG IR', 'title': d['title'], 'url': d['url'], 'meta': '{0} | {1}'.format(d.get('year') or 'N/A', d.get('type') or 'Thesis/Paper')})
        return hits, sources

    if name == 'search_scholarly_papers':
        hits = tool_search_openalex(args.get('query', ''), limit=5)
        for p in hits[:5]:
            sources.append({'type': 'OpenAlex Paper', 'title': p['title'], 'url': p.get('url') or '', 'meta': '{0} ({1} cites)'.format(p.get('year') or 'N/A', p.get('cited_by', 0))})
        return hits, sources

    if name == 'search_encyclopedia':
        hits = tool_search_wikipedia(args.get('query', ''), limit=2)
        for w in hits[:2]:
            sources.append({'type': 'Wikipedia', 'title': w['title'], 'url': w['url'], 'meta': 'Concept Reference'})
        return hits, sources

    if name == 'search_unilag_website':
        hits = tool_search_unilag_website(args.get('query', ''), limit=4)
        for p in hits[:3]:
            sources.append({'type': 'UNILAG Website', 'title': p['title'], 'url': p['url'], 'meta': 'Library Portal Page'})
        return hits, sources

    return {'error': 'Unknown tool: ' + str(name)}, []


# ---------------------------------------------------------------------------
# Groq API Client (Non-Streaming Tool Rounds + Streaming Final Synthesis)
# ---------------------------------------------------------------------------

def _groq_request_json(api_key, models, payload, timeout=25):
    """Try Groq models in order for non-streaming requests (handles reasoning_effort & fallback)."""
    last_err = None
    for model in models:
        req_payload = dict(payload)
        req_payload['model'] = model
        if model.startswith('openai/gpt-oss'):
            req_payload['reasoning_effort'] = 'low'
        body = json.dumps(req_payload).encode('utf-8')
        req = urllib.request.Request(
            GROQ_CHAT_URL,
            data=body,
            headers={
                'Authorization': 'Bearer ' + api_key,
                'Content-Type': 'application/json; charset=utf-8',
                'User-Agent': USER_AGENT
            },
            method='POST'
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode('utf-8', errors='replace')
            return json.loads(raw), model
        except urllib.error.HTTPError as he:
            err_txt = ''
            try:
                err_txt = he.read().decode('utf-8', errors='replace')[:300]
            except Exception:
                pass
            last_err = 'HTTP {0}: {1}'.format(he.code, err_txt)
            if he.code in (429, 500, 502, 503, 504, 400):
                continue
            break
        except Exception as ex:
            last_err = str(ex)
            continue
    return None, last_err


def _groq_stream_tokens(api_key, models, payload, timeout=35):
    """
    Generator yielding ('model', model_name) then ('token', delta_text) from Groq SSE stream.
    Automatically falls back across models if connection/HTTP error occurs before first byte.
    """
    last_err = None
    for model in models:
        req_payload = dict(payload)
        req_payload['model'] = model
        req_payload['stream'] = True
        if model.startswith('openai/gpt-oss'):
            req_payload['reasoning_effort'] = 'low'
        body = json.dumps(req_payload).encode('utf-8')
        req = urllib.request.Request(
            GROQ_CHAT_URL,
            data=body,
            headers={
                'Authorization': 'Bearer ' + api_key,
                'Content-Type': 'application/json; charset=utf-8',
                'Accept': 'text/event-stream',
                'User-Agent': USER_AGENT
            },
            method='POST'
        )
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as he:
            try:
                last_err = 'HTTP {0}: {1}'.format(he.code, he.read().decode('utf-8', 'replace')[:250])
            except Exception:
                last_err = 'HTTP {0}'.format(he.code)
            continue
        except Exception as ex:
            last_err = str(ex)
            continue

        yield ('model', model)
        in_think = False
        think_buf = ''
        try:
            for raw_line in resp:
                line = raw_line.decode('utf-8', errors='replace').strip()
                if not line or not line.startswith('data:'):
                    continue
                data_str = line[5:].strip()
                if data_str == '[DONE]':
                    break
                try:
                    chunk = json.loads(data_str)
                except Exception:
                    continue
                choices = chunk.get('choices') or []
                if not choices:
                    continue
                delta = choices[0].get('delta') or {}
                txt = delta.get('content')
                if not txt:
                    continue
                # Strip inline <think>...</think> blocks if a reasoning model emits them inside content
                think_buf += txt
                while True:
                    if in_think:
                        end_idx = think_buf.find('</think>')
                        if end_idx == -1:
                            think_buf = think_buf[-12:] if len(think_buf) > 12 else think_buf
                            break
                        think_buf = think_buf[end_idx + 8:]
                        in_think = False
                    else:
                        start_idx = think_buf.find('<think>')
                        if start_idx != -1:
                            before = think_buf[:start_idx]
                            if before:
                                yield ('token', before)
                            think_buf = think_buf[start_idx + 7:]
                            in_think = True
                        else:
                            # Hold partial '<think' prefix at tail if any
                            safe_end = len(think_buf)
                            for k in range(1, min(7, len(think_buf) + 1)):
                                if '<think>'.startswith(think_buf[-k:]):
                                    safe_end = len(think_buf) - k
                                    break
                            emit = think_buf[:safe_end]
                            think_buf = think_buf[safe_end:]
                            if emit:
                                yield ('token', emit)
                            break
            if think_buf and not in_think:
                yield ('token', think_buf)
        finally:
            try:
                resp.close()
            except Exception:
                pass
        return

    yield ('error', last_err or 'Groq streaming unavailable')


def _strip_think_tags(text):
    cleaned = re.sub(r'<think>.*?</think>', '', (text or ''), flags=re.S)
    cleaned = re.sub(r'<tool_call>.*?</tool_call>', '', cleaned, flags=re.S)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Safe Markdown -> HTML Renderer & Follow-up Suggestions
# ---------------------------------------------------------------------------

def _sanitize_url(url):
    u = (url or '').strip()
    if u.startswith(('https://', 'http://', '/', './')):
        return html.escape(u, quote=True)
    if re.match(r'^[a-zA-Z0-9_\-]+\.html(\?[^\s]*)?(#[^\s]*)?$', u):
        return html.escape(u, quote=True)
    return ''


def _sanitize_svg(svg_raw):
    """Allow safe vector diagram SVG only; strip scripts, event handlers, foreignObject, and unsafe URIs."""
    s = (svg_raw or '').strip()
    m = re.search(r'<svg[\s\S]*</svg>', s, flags=re.I)
    if not m:
        return ''
    svg = m.group(0)
    svg = re.sub(r'<\s*(script|foreignObject|iframe|object|embed|style)[^>]*>[\s\S]*?<\s*/\s*\1\s*>', '', svg, flags=re.I)
    svg = re.sub(r'<\s*(script|foreignObject|iframe|object|embed)[^>]*/?>', '', svg, flags=re.I)
    svg = re.sub(r'\son[a-z]+\s*=\s*("[^"]*"|\'[^\']*\'|[^\s>]+)', '', svg, flags=re.I)
    svg = re.sub(r'(?:xlink:)?href\s*=\s*["\']\s*(?:javascript:|data:text/html)[^"\']*["\']', '', svg, flags=re.I)
    return '<div class="og-svg-card">' + svg + '</div>'


def _format_inline_md(text):
    # Protect inline LaTeX math \( ... \) and $...$ before formatting so underscores/asterisks stay intact for KaTeX
    math_tokens = []

    def _stash_math(m):
        idx = len(math_tokens)
        math_tokens.append('<span class="og-math">' + html.escape(m.group(0)) + '</span>')
        return '@@OGMATH{0}@@'.format(idx)

    protected = re.sub(r'\\\([\s\S]*?\\\)', _stash_math, text or '')
    protected = re.sub(r'(?<!\$)\$(?!\$)([^$\n]+?)(?<!\$)\$(?!\$)', _stash_math, protected)

    escaped = html.escape(protected)

    def repl_link(m):
        label = m.group(1)
        safe_u = _sanitize_url(html.unescape(m.group(2)))
        if not safe_u:
            return label
        target = ' target="_blank" rel="noopener noreferrer"' if safe_u.startswith('http') else ''
        return '<a href="{0}"{1}>{2}</a>'.format(safe_u, target, label)

    escaped = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', repl_link, escaped)
    escaped = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', escaped)
    escaped = re.sub(r'\*([^*]+)\*', r'<em>\1</em>', escaped)
    escaped = re.sub(r'`([^`]+)`', r'<code>\1</code>', escaped)
    escaped = re.sub(r'&lt;br\s*/?&gt;', '<br>', escaped, flags=re.I)

    for idx, tok in enumerate(math_tokens):
        escaped = escaped.replace('@@OGMATH{0}@@'.format(idx), tok)
    return escaped


def markdown_to_html(md_text):
    """Safe Markdown -> HTML converter supporting LaTeX math, SVG diagrams, fenced code, quotes, tables & lists."""
    lines = (md_text or '').splitlines()
    out = []
    list_type = None
    in_table = False
    in_code = False
    code_lang = ''
    code_buf = []
    in_raw_svg = False
    svg_buf = []
    in_math_block = False
    math_end_delim = ''
    math_buf = []

    def close_list():
        nonlocal list_type
        if list_type:
            out.append('</{0}>'.format(list_type))
            list_type = None

    def close_table():
        nonlocal in_table
        if in_table:
            out.append('</tbody></table></div>')
            in_table = False

    for raw in lines:
        stripped = raw.strip()

        # Raw inline <svg>...</svg> block outside code fences
        if in_raw_svg:
            svg_buf.append(raw)
            if '</svg>' in stripped.lower():
                safe_svg = _sanitize_svg('\n'.join(svg_buf))
                if safe_svg:
                    out.append(safe_svg)
                in_raw_svg = False
                svg_buf = []
            continue

        if not in_code and stripped.lower().startswith('<svg'):
            close_list()
            close_table()
            if '</svg>' in stripped.lower():
                safe_svg = _sanitize_svg(stripped)
                if safe_svg:
                    out.append(safe_svg)
            else:
                in_raw_svg = True
                svg_buf = [raw]
            continue

        # Fenced code or SVG block
        if in_code:
            if stripped.startswith('```'):
                joined = '\n'.join(code_buf)
                if code_lang in ('svg', 'xml', 'html') and '<svg' in joined.lower():
                    safe_svg = _sanitize_svg(joined)
                    if safe_svg:
                        out.append(safe_svg)
                    else:
                        out.append('<pre class="og-code"><code>{0}</code></pre>'.format(html.escape(joined)))
                elif joined.lstrip().lower().startswith('<svg'):
                    safe_svg = _sanitize_svg(joined)
                    if safe_svg:
                        out.append(safe_svg)
                    else:
                        out.append('<pre class="og-code"><code>{0}</code></pre>'.format(html.escape(joined)))
                else:
                    out.append('<pre class="og-code"><code>{0}</code></pre>'.format(html.escape(joined)))
                in_code = False
                code_lang = ''
                code_buf = []
            else:
                code_buf.append(raw)
            continue

        if stripped.startswith('```'):
            close_list()
            close_table()
            in_code = True
            code_lang = stripped[3:].strip().lower()
            code_buf = []
            continue

        # Multi-line display math blocks \[ ... \] or $$ ... $$
        if in_math_block:
            math_buf.append(raw)
            if math_end_delim in stripped:
                out.append('<div class="og-math-block">{0}</div>'.format(html.escape('\n'.join(math_buf))))
                in_math_block = False
                math_end_delim = ''
                math_buf = []
            continue

        if stripped.startswith('\\[') or stripped.startswith('$$'):
            close_list()
            close_table()
            delim = '\\]' if stripped.startswith('\\[') else '$$'
            if (delim == '\\]' and '\\]' in stripped) or (delim == '$$' and stripped.count('$$') >= 2):
                out.append('<div class="og-math-block">{0}</div>'.format(html.escape(stripped)))
            else:
                in_math_block = True
                math_end_delim = delim
                math_buf = [raw]
            continue

        if not stripped:
            close_list()
            close_table()
            continue

        # Horizontal rule
        if re.match(r'^(-{3,}|\*{3,}|_{3,})$', stripped):
            close_list()
            close_table()
            out.append('<hr class="og-hr">')
            continue

        # Blockquote
        if stripped.startswith('> '):
            close_list()
            close_table()
            out.append('<blockquote class="og-quote">{0}</blockquote>'.format(_format_inline_md(stripped[2:])))
            continue

        # Markdown pipe table support
        if stripped.startswith('|') and stripped.endswith('|'):
            close_list()
            cells = [c.strip() for c in stripped.strip('|').split('|')]
            if all(re.match(r'^:?-{2,}:?$', c) for c in cells if c):
                continue
            if not in_table:
                in_table = True
                out.append('<div class="og-tbl-wrap"><table class="og-tbl"><thead><tr>' +
                           ''.join('<th>{0}</th>'.format(_format_inline_md(c)) for c in cells) +
                           '</tr></thead><tbody>')
            else:
                out.append('<tr>' + ''.join('<td>{0}</td>'.format(_format_inline_md(c)) for c in cells) + '</tr>')
            continue
        else:
            close_table()

        if stripped.startswith('#### '):
            close_list()
            out.append('<h5>{0}</h5>'.format(_format_inline_md(stripped[5:])))
        elif stripped.startswith('### '):
            close_list()
            out.append('<h4>{0}</h4>'.format(_format_inline_md(stripped[4:])))
        elif stripped.startswith('## '):
            close_list()
            out.append('<h3>{0}</h3>'.format(_format_inline_md(stripped[3:])))
        elif stripped.startswith('# '):
            close_list()
            out.append('<h3>{0}</h3>'.format(_format_inline_md(stripped[2:])))
        elif re.match(r'^[-*]\s+', stripped):
            if list_type != 'ul':
                close_list()
                list_type = 'ul'
                out.append('<ul>')
            out.append('<li>{0}</li>'.format(_format_inline_md(re.sub(r'^[-*]\s+', '', stripped))))
        elif re.match(r'^\d+\.\s+', stripped):
            if list_type != 'ol':
                close_list()
                list_type = 'ol'
                out.append('<ol>')
            out.append('<li>{0}</li>'.format(_format_inline_md(re.sub(r'^\d+\.\s+', '', stripped))))
        else:
            close_list()
            out.append('<p>{0}</p>'.format(_format_inline_md(stripped)))

    def _close_truncated_svg(raw_svg_str):
        cleaned = re.sub(r'<[^>]*$', '', raw_svg_str or '')
        if '</svg>' not in cleaned.lower():
            cleaned = cleaned.rstrip() + '\n</svg>'
        return _sanitize_svg(cleaned)

    if in_raw_svg and svg_buf:
        safe_svg = _close_truncated_svg('\n'.join(svg_buf))
        if safe_svg:
            out.append(safe_svg)
    if in_code and code_buf:
        joined = '\n'.join(code_buf)
        if (code_lang in ('svg', 'xml', 'html') or joined.lstrip().lower().startswith('<svg')) and '<svg' in joined.lower():
            safe_svg = _close_truncated_svg(joined)
            if safe_svg:
                out.append(safe_svg)
            else:
                out.append('<pre class="og-code"><code>{0}</code></pre>'.format(html.escape(joined)))
        else:
            out.append('<pre class="og-code"><code>{0}</code></pre>'.format(html.escape(joined)))
    if in_math_block and math_buf:
        out.append('<div class="og-math-block">{0}</div>'.format(html.escape('\n'.join(math_buf))))
    close_list()
    close_table()
    return '\n'.join(out)


def _dedupe_sources(sources):
    seen = set()
    out = []
    for s in sources:
        key = (s.get('type', ''), s.get('title', ''))
        if key in seen or not s.get('title'):
            continue
        seen.add(key)
        out.append(s)
    return out[:10]


def _suggest_followups(tools_used, mode):
    if 'get_unilag_library_policy' in tools_used:
        return [
            'What are the borrowing limits for postgraduate students and staff?',
            'How do I book the 3rd-floor Multimedia Studio?',
            'How do I access Scopus and iGLibrary off-campus?'
        ]
    if 'search_accredited_journals' in tools_used:
        return [
            'Filter those recommendations to Q1 Open Access journals only',
            'Search UNILAG Repository for existing theses on this topic',
            'What are the Turnitin similarity guidelines at UNILAG?'
        ]
    if 'search_unilag_repository' in tools_used or 'search_scholarly_papers' in tools_used:
        return [
            'Where can I publish a manuscript on this research topic?',
            'Quiz me with 3 harder exam questions on this topic',
            'Check if UNILAG Main Library OPAC has textbooks on this'
        ]
    return [
        'How do I borrow a book or reserve a study space at UNILAG Library?',
        'Search UNILAG theses and OpenAlex papers on renewable energy in Nigeria',
        'Recommend Q1 Scopus journals for my research paper'
    ]


# ---------------------------------------------------------------------------
# Core Agentic Loop (Supports Both Streaming SSE & Standard JSON)
# ---------------------------------------------------------------------------

def stream_agent(query, mode='auto', session_id='', history=None, faculty='',
                 save_history=True, catalog_loader=None, opac_fn=None, ir_fn=None):
    """
    Generator yielding structured event dicts for live Genspark-style UX:
      - {'type': 'step', 'tool': '...', 'label': '...'}
      - {'type': 'token', 'text': '...'}
      - {'type': 'done', ...full response payload...}
    """
    t0 = time.time()
    clean_q = re.sub(r'\s+', ' ', (query or '').strip())
    if not clean_q:
        yield {'type': 'error', 'error': 'Please enter a message for Ogbon.'}
        return
    if len(clean_q) > 4000:
        clean_q = clean_q[:4000]

    cfg = _load_llm_config()
    if save_history:
        sid, sess = load_session(session_id)
        stored_msgs = list(sess.get('messages') or [])
    else:
        sid = _safe_session_id(session_id)
        sess = {'session_id': sid, 'messages': []}
        stored_msgs = []
    if not stored_msgs and isinstance(history, list):
        for h in history[-20:]:
            if isinstance(h, dict) and h.get('role') in ('user', 'assistant') and h.get('content'):
                stored_msgs.append({'role': h['role'], 'content': str(h['content'])[:1500]})

    # Automatic conversation compacting when chat grows long
    memory_summary = str(sess.get('summary') or '')
    was_compacted = False
    if cfg['groq_key'] and (len(stored_msgs) > 10 or sum(len(str(m.get('content', ''))) for m in stored_msgs) > 9000):
        yield {'type': 'step', 'tool': 'compactor', 'label': 'Compacting earlier conversation context...'}
        memory_summary, stored_msgs, was_compacted = _compact_session_memory(cfg, memory_summary, stored_msgs)
        sess['summary'] = memory_summary
        sess['messages'] = stored_msgs

    if not cfg['groq_key']:
        # Emergency offline fallback if Groq key is not configured
        faq_hits = tool_library_faq(clean_q, limit=2)
        reply_md = '\n\n'.join('### {0}\n{1}\n- Reference: [{0}]({2})'.format(x['title'], x['content'], x['url']) for x in faq_hits)
        yield {'type': 'token', 'text': reply_md}
        yield {
            'type': 'done',
            'agent': 'Ogbon',
            'session_id': sid,
            'mode': mode,
            'engine': 'offline-fallback',
            'elapsed_ms': int((time.time() - t0) * 1000),
            'compacted': False,
            'tools_used': ['get_unilag_library_policy'],
            'reply_markdown': reply_md,
            'reply_html': markdown_to_html(reply_md),
            'sources': [{'type': 'UNILAG Policy', 'title': x['title'], 'url': x['url'], 'meta': x['category']} for x in faq_hits],
            'suggestions': _suggest_followups(['get_unilag_library_policy'], mode)
        }
        return

    messages = [{'role': 'system', 'content': _build_system_prompt(mode=mode, faculty=faculty, memory_summary=memory_summary)}]
    for m in stored_msgs[-10:]:
        messages.append({'role': m['role'], 'content': m['content']})
    messages.append({'role': 'user', 'content': clean_q})

    tools_used = []
    all_sources = []
    tool_evidence = []
    engine_used = cfg['groq_models'][0]
    direct_reply = None

    yield {'type': 'step', 'tool': 'planner', 'label': 'Understanding your request...'}

    # Up to 2 agentic planning + parallel tool-calling rounds
    for round_idx in range(2):
        plan_payload = {
            'messages': messages,
            'tools': OPENAI_TOOLS,
            'tool_choice': 'auto',
            'temperature': 0.25,
            'max_tokens': 4500
        }
        res, model_or_err = _groq_request_json(cfg['groq_key'], cfg['groq_models'], plan_payload, timeout=25)
        if not res:
            yield {'type': 'error', 'error': 'Ogbon could not reach Groq right now: ' + str(model_or_err)}
            return

        engine_used = 'groq:' + str(model_or_err)
        choices = res.get('choices') or []
        if not choices:
            break
        msg = choices[0].get('message') or {}
        tool_calls = msg.get('tool_calls') or []

        if not tool_calls:
            cand = _strip_think_tags(msg.get('content') or '')
            if cand:
                direct_reply = cand
            break

        messages.append({
            'role': 'assistant',
            'content': msg.get('content') or '',
            'tool_calls': tool_calls
        })

        parsed_calls = []
        for tc in tool_calls[:5]:
            fn = tc.get('function') or {}
            fname = fn.get('name', '')
            try:
                fargs = json.loads(fn.get('arguments') or '{}')
            except Exception:
                fargs = {}
            q_hint = fargs.get('query') or fargs.get('topic') or ''
            base_lbl = TOOL_PROGRESS_LABELS.get(fname, 'Running ' + fname)
            step_lbl = '{0}: "{1}"'.format(base_lbl, q_hint[:55]) if q_hint else base_lbl
            yield {'type': 'step', 'tool': fname, 'label': step_lbl}
            parsed_calls.append((tc.get('id') or uuid.uuid4().hex[:8], fname, fargs))

        with concurrent.futures.ThreadPoolExecutor(max_workers=min(5, max(1, len(parsed_calls)))) as pool:
            fut_map = []
            for call_id, fname, fargs in parsed_calls:
                fut = pool.submit(_execute_tool, fname, fargs, catalog_loader, opac_fn, ir_fn)
                fut_map.append((call_id, fname, fargs, fut))

            for call_id, fname, fargs, fut in fut_map:
                try:
                    tool_out, srcs = fut.result(timeout=10)
                except Exception as ex:
                    tool_out, srcs = {'error': str(ex)}, []
                if fname not in tools_used:
                    tools_used.append(fname)
                all_sources.extend(srcs)
                out_json = json.dumps(tool_out, ensure_ascii=False)[:4500]
                tool_evidence.append((fname, fargs, out_json))
                messages.append({
                    'role': 'tool',
                    'tool_call_id': call_id,
                    'name': fname,
                    'content': out_json
                })

    # Final Synthesis: flatten tool evidence into clean standard messages (no raw tool_calls/role:tool)
    # so streaming works reliably on openai/gpt-oss-120b and all fallback models without tool_use_failed errors
    reply_chunks = []
    if direct_reply:
        reply_chunks.append(direct_reply)
        yield {'type': 'token', 'text': direct_reply}
    else:
        yield {'type': 'step', 'tool': 'writer', 'label': 'Synthesizing grounded answer...'}
        synth_messages = [{'role': 'system', 'content': _build_system_prompt(mode=mode, faculty=faculty, memory_summary=memory_summary)}]
        for m in stored_msgs[-10:]:
            synth_messages.append({'role': m['role'], 'content': m['content']})
        if tool_evidence:
            ev_blocks = []
            for fname, fargs, out_json in tool_evidence:
                ev_blocks.append('### Tool: {0} (args: {1})\n{2}'.format(fname, json.dumps(fargs, ensure_ascii=False), out_json))
            ev_text = '\n\n'.join(ev_blocks)[:12000]
            synth_user = (
                clean_q
                + '\n\n[VERIFIED LIVE TOOL RESULTS - DO NOT OUTPUT XML OR CALL MORE TOOLS. '
                + 'Synthesize a clear, direct, accurate answer grounded strictly in these results. '
                + 'If a person or fact is ambiguous or not conclusively identified in the results, say what was found clearly and ask for a surname or department.]\n\n'
                + ev_text
            )
            synth_messages.append({'role': 'user', 'content': synth_user})
        else:
            synth_messages.append({'role': 'user', 'content': clean_q})

        stream_payload = {
            'messages': synth_messages,
            'temperature': 0.3,
            'max_tokens': 4500
        }
        stream_err = None
        for ev_type, ev_val in _groq_stream_tokens(cfg['groq_key'], cfg['groq_models'], stream_payload, timeout=45):
            if ev_type == 'model':
                engine_used = 'groq:' + str(ev_val)
            elif ev_type == 'token':
                reply_chunks.append(ev_val)
                yield {'type': 'token', 'text': ev_val}
            elif ev_type == 'error':
                stream_err = ev_val

        # Bulletproof recovery: if stream returned 0 visible tokens, retry non-streaming across fallback models
        if not _strip_think_tags(''.join(reply_chunks)):
            fb_models = list(cfg['groq_models'][1:]) + list(cfg['groq_models'][:1])
            fb_res, fb_model = _groq_request_json(
                cfg['groq_key'],
                fb_models,
                {'messages': synth_messages, 'temperature': 0.3, 'max_tokens': 4500},
                timeout=35
            )
            if fb_res and (fb_res.get('choices') or []):
                fb_txt = _strip_think_tags(((fb_res['choices'][0].get('message') or {}).get('content') or ''))
                if fb_txt:
                    engine_used = 'groq:' + str(fb_model)
                    reply_chunks = [fb_txt]
                    yield {'type': 'token', 'text': fb_txt}

        if not reply_chunks and stream_err:
            yield {'type': 'error', 'error': 'Streaming error: ' + str(stream_err)}
            return

    final_md = _redact_secrets(_strip_think_tags(''.join(reply_chunks)), cfg.get('secrets'))
    if not final_md:
        final_md = 'I could not find enough verified details for that query. Could you provide a surname, department, or more context so I can search accurately?'

    if save_history:
        stored_msgs.append({'role': 'user', 'content': clean_q})
        stored_msgs.append({'role': 'assistant', 'content': final_md[:2400]})
        sess['summary'] = memory_summary
        sess['messages'] = stored_msgs
        save_session(sid, sess)

    deduped_sources = _dedupe_sources(all_sources)
    elapsed_ms = int((time.time() - t0) * 1000)

    yield {
        'type': 'done',
        'agent': 'Ogbon',
        'session_id': sid,
        'mode': mode,
        'requested_mode': mode,
        'engine': engine_used,
        'elapsed_ms': elapsed_ms,
        'compacted': was_compacted,
        'tools_used': tools_used,
        'reply_markdown': final_md,
        'reply_html': markdown_to_html(final_md),
        'sources': deduped_sources,
        'suggestions': _suggest_followups(tools_used, mode)
    }


def run_agent(query, mode='auto', session_id='', history=None, faculty='',
              save_history=True, catalog_loader=None, opac_fn=None, ir_fn=None):
    """Non-streaming wrapper around stream_agent for /api/ogbon/chat compatibility."""
    final_payload = None
    for ev in stream_agent(
        query=query,
        mode=mode,
        session_id=session_id,
        history=history,
        faculty=faculty,
        save_history=save_history,
        catalog_loader=catalog_loader,
        opac_fn=opac_fn,
        ir_fn=ir_fn
    ):
        if ev.get('type') == 'error':
            return {'error': ev.get('error', 'Unknown error')}
        if ev.get('type') == 'done':
            final_payload = dict(ev)
            final_payload.pop('type', None)
    return final_payload or {'error': 'No response generated'}


def analyze_security_threats(threats, blocked_ips, pending_approvals):
    """Advisory-only AI security triage for the Admin Portal Security Sentinel tab (executes ZERO actions)."""
    cfg = _load_llm_config()
    if not cfg.get('groq_key'):
        return {'analysis': 'AI threat analysis requires an active Groq API key. Review the threat log manually below.', 'analysis_html': '<p>AI threat analysis requires an active Groq API key. Review the threat log manually below.</p>'}
    only_pending = [a for a in (pending_approvals or []) if a.get('status') == 'PENDING'][:20]
    summary_payload = {
        'pending_approvals_only': only_pending,
        'already_active_bans_count': sum(1 for b in (blocked_ips or []) if b.get('is_currently_banned')),
        'active_bans_sample': [b.get('ip_address') for b in (blocked_ips or []) if b.get('is_currently_banned')][:15],
        'recent_security_events': [
            {
                'time': t.get('created_at', '')[:19],
                'action': t.get('action'),
                'ip': t.get('ip_address'),
                'page': t.get('page'),
                'detail': str(t.get('detail', ''))[:140]
            }
            for t in (threats or [])[:40]
        ]
    }
    prompt = (
        'You are the UNILAG Library Security Sentinel Analyst (ADVISORY ONLY - you CANNOT execute bans, deletions, or shell commands).\n'
        'IMPORTANT NETWORK CONTEXT:\n'
        '- UNILAG campus IP range is 196.45.48.0/24 (shared campus Wi-Fi NAT - flag carefully before banning!).\n'
        '- Common Nigerian mobile/ISP prefixes are 41.x, 102.x, 105.x, 154.x, 197.x (inspect carefully if only failed logins or rate limits).\n'
        '- Foreign cloud/VPS IPs (e.g. 34.x, 45.x, 64.x, 185.x, 195.x) probing /.env, /.git/config, phpinfo.php, wp-config, SQLi, or AI prompt-injection are NEVER benign bots or campus NAT - always recommend Approve Ban.\n'
        '- In your Pending Approvals table, ONLY list items from pending_approvals_only (never list already-approved items). If pending_approvals_only is empty, state "No pending approvals right now."\n\n'
        'Analyze the telemetry JSON below and produce a concise report with:\n'
        '1. Overall Threat Level (LOW / ELEVATED / HIGH)\n'
        '2. Key Attack Patterns Detected\n'
        '3. Pending Approvals Recommendation Table (ONLY pending items)\n'
        '4. Concrete Action Items for the Library Systems Administrator.\n'
        'Keep it concise, crisp, and actionable. No emojis and no em/en dashes (use hyphens or colons).\n\n'
        + json.dumps(summary_payload, ensure_ascii=False)[:7000]
    )
    res, model = _groq_request_json(
        cfg['groq_key'],
        ['openai/gpt-oss-20b', 'openai/gpt-oss-120b'],
        {
            'messages': [
                {'role': 'system', 'content': 'You are a cybersecurity analyst providing read-only advice to a university library administrator.'},
                {'role': 'user', 'content': prompt}
            ],
            'temperature': 0.2,
            'max_tokens': 1100
        },
        timeout=20
    )
    if res and (res.get('choices') or []):
        txt = _redact_secrets(_strip_think_tags(((res['choices'][0].get('message') or {}).get('content') or '')), cfg.get('secrets'))
        txt = txt.replace('\u2014', '-').replace('\u2013', '-')
        if txt:
            return {'analysis': txt, 'analysis_html': markdown_to_html(txt), 'model': model}
    return {'analysis': 'AI threat analysis temporarily unavailable. Please inspect the pending approvals and threat table directly.', 'analysis_html': '<p>AI threat analysis temporarily unavailable. Please inspect the pending approvals and threat table directly.</p>'}


def get_status():
    cfg = _load_llm_config()
    catalog = _get_local_journal_catalog()
    has_groq = bool(cfg['groq_key'])
    primary = cfg['groq_models'][0] if cfg['groq_models'] else 'openai/gpt-oss-120b'
    return {
        'name': 'Ogbon',
        'version': '2.0',
        'tagline': 'UNILAG Library Agentic AI (Groq Tool-Calling, Memory & Live Streaming)',
        'status': 'online',
        'llm_synthesis': ('groq:' + primary) if has_groq else 'offline-fallback',
        'groq_models': cfg['groq_models'] if has_groq else [],
        'streaming_supported': True,
        'session_memory': True,
        'knowledge_base_entries': len(KNOWLEDGE_BASE),
        'accredited_journals_indexed': len(catalog),
        'tools': [t['function']['name'] for t in OPENAI_TOOLS]
    }
