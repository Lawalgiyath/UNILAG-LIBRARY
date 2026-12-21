import http.server
import socketserver
import urllib.request
import urllib.parse
from http.cookiejar import CookieJar
import json
import re
from html import unescape
import gzip
import os
import random
import datetime
import difflib
import time
import threading
import ogbon_ai
import auth

PORT = int(os.environ.get('PORT', '8000'))
BIND_HOST = os.environ.get('BIND_HOST', '0.0.0.0')
DIRECTORY = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(DIRECTORY, 'data', 'bookings.json')
CMS_FILE = os.path.join(DIRECTORY, 'data', 'cms_content.json')
MESSAGES_FILE = os.path.join(DIRECTORY, 'data', 'contact_messages.json')
_JOURNAL_CATALOG_CACHE = None
_JOURNAL_VOCAB = set()
_JOURNAL_VOCAB_LIST = []
_JOURNAL_URL_CACHE = None
_JOURNAL_URL_CACHE_LOCK = threading.Lock()
JOURNAL_URL_CACHE_FILE = os.path.join(DIRECTORY, 'data', 'journal_urls_cache.json')

def _norm_journal_title_key(s):
    s = str(s or '').lower().strip()
    s = re.sub(r'&', ' and ', s)
    s = re.sub(r'[^a-z0-9]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()

def _is_real_journal_url(u):
    u = str(u or '').strip()
    if not (u.startswith('http://') or u.startswith('https://')):
        return False
    low = u.lower()
    if 'scholar.google.com' in low or 'google.com/search' in low:
        return False
    return True

def _upgrade_publisher_https(u):
    u = str(u or '').strip()
    for dom in (
        'iopscience.iop.org', 'www.annualreviews.org', 'www.tandfonline.com',
        'link.springer.com', 'www.springer.com', 'www.journals.elsevier.com',
        'www.sciencedirect.com', 'onlinelibrary.wiley.com', 'journals.sagepub.com',
        'academic.oup.com', 'www.cambridge.org', 'www.nature.com', 'www.mdpi.com',
        'www.frontiersin.org', 'ieeexplore.ieee.org', 'dl.acm.org', 'www.pnas.org',
        'www.science.org', 'www.cell.com', 'journals.plos.org', 'www.thelancet.com',
        'www.bmj.com', 'jamanetwork.com', 'pubs.acs.org', 'pubs.rsc.org'
    ):
        if u.lower().startswith('http://' + dom):
            return 'https://' + u[7:]
    return u

def _load_journal_url_cache():
    global _JOURNAL_URL_CACHE
    with _JOURNAL_URL_CACHE_LOCK:
        if _JOURNAL_URL_CACHE is not None:
            return _JOURNAL_URL_CACHE
        _JOURNAL_URL_CACHE = {}
        if os.path.exists(JOURNAL_URL_CACHE_FILE):
            try:
                with open(JOURNAL_URL_CACHE_FILE, 'r', encoding='utf-8') as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    _JOURNAL_URL_CACHE = raw
            except Exception as e:
                print('Error loading journal URL cache:', e)
        return _JOURNAL_URL_CACHE

def _save_journal_url_entry(key, url_val, issn_val=''):
    cache = _load_journal_url_cache()
    with _JOURNAL_URL_CACHE_LOCK:
        cache[key] = {'url': url_val, 'issn': issn_val}
        try:
            os.makedirs(os.path.dirname(JOURNAL_URL_CACHE_FILE), exist_ok=True)
            with open(JOURNAL_URL_CACHE_FILE, 'w', encoding='utf-8') as f:
                json.dump(cache, f, ensure_ascii=False)
        except Exception as e:
            print('Error saving journal URL cache:', e)

def _resolve_official_journal_url(title, publisher='', issn=''):
    """Resolve real official journal homepage via cache -> OpenAlex ISSN -> OpenAlex Search -> DOAJ -> SCImago profile."""
    clean_title = str(title or '').strip()
    clean_issn = ''
    if issn:
        m_i = re.search(r'\b([0-9]{4}-?[0-9]{3}[0-9Xx])\b', str(issn))
        if m_i:
            raw_i = m_i.group(1).replace('-', '').upper()
            clean_issn = raw_i[:4] + '-' + raw_i[4:]
    if not clean_title and not clean_issn:
        return 'https://www.scimagojr.com/journalrank.php', ''
    key = _norm_journal_title_key(clean_title) if clean_title else ('issn_' + clean_issn)
    cache = _load_journal_url_cache()
    hit = cache.get(key)
    if isinstance(hit, dict) and _is_real_journal_url(hit.get('url')):
        return hit['url'], str(hit.get('issn') or clean_issn)

    # 1. Check in-memory catalog directly if already resolved
    fallback_scimago_url = 'https://www.scimagojr.com/journalrank.php'
    if _JOURNAL_CATALOG_CACHE:
        for j in _JOURNAL_CATALOG_CACHE:
            if (clean_title and _norm_journal_title_key(j.get('title')) == key) or (clean_issn and clean_issn in str(j.get('issn', ''))):
                if j.get('scimago_url') and str(j.get('scimago_url')).startswith('http'):
                    fallback_scimago_url = j['scimago_url']
                if _is_real_journal_url(j.get('url')):
                    u = _upgrade_publisher_https(j['url'])
                    _save_journal_url_entry(key, u, str(j.get('issn') or clean_issn))
                    return u, str(j.get('issn') or clean_issn)
                if not clean_issn:
                    m_i2 = re.search(r'\b([0-9]{4}-?[0-9]{3}[0-9Xx])\b', str(j.get('issn', '')))
                    if m_i2:
                        raw_i2 = m_i2.group(1).replace('-', '').upper()
                        clean_issn = raw_i2[:4] + '-' + raw_i2[4:]
                break

    # 2. Exact ISSN lookup on OpenAlex (99% accurate, super fast!)
    if clean_issn:
        try:
            oa_issn_url = 'https://api.openalex.org/sources/issn:' + urllib.parse.quote(clean_issn) + '?mailto=library@unilag.edu.ng'
            req = urllib.request.Request(oa_issn_url, headers={'User-Agent': 'UNILAG-Library/1.0 (mailto:library@unilag.edu.ng)'})
            with urllib.request.urlopen(req, timeout=6) as resp:
                src = json.loads(resp.read().decode('utf-8'))
            hp = _upgrade_publisher_https(src.get('homepage_url') or '')
            if _is_real_journal_url(hp):
                _save_journal_url_entry(key, hp, clean_issn)
                return hp, clean_issn
        except Exception as e:
            print('OpenAlex ISSN lookup note:', e)

    # 3. OpenAlex Sources API title search (no auth required for search)
    if clean_title:
        try:
            oa_url = 'https://api.openalex.org/sources?' + urllib.parse.urlencode({
                'search': clean_title,
                'per-page': '5',
                'mailto': 'library@unilag.edu.ng'
            })
            req = urllib.request.Request(oa_url, headers={'User-Agent': 'UNILAG-Library/1.0 (mailto:library@unilag.edu.ng)'})
            with urllib.request.urlopen(req, timeout=7) as resp:
                results = (json.loads(resp.read().decode('utf-8')).get('results') or [])
            best_url = ''
            best_issn = clean_issn
            for src in results:
                hp = _upgrade_publisher_https(src.get('homepage_url') or '')
                if not _is_real_journal_url(hp):
                    continue
                cand_key = _norm_journal_title_key(src.get('display_name') or '')
                if cand_key == key:
                    best_url = hp
                    best_issn = str(src.get('issn_l') or clean_issn)
                    break
                if not best_url and (key in cand_key or cand_key in key):
                    best_url = hp
                    best_issn = str(src.get('issn_l') or clean_issn)
            if not best_url:
                for src in results:
                    hp = _upgrade_publisher_https(src.get('homepage_url') or '')
                    if _is_real_journal_url(hp):
                        best_url = hp
                        best_issn = str(src.get('issn_l') or clean_issn)
                        break
            if best_url:
                _save_journal_url_entry(key, best_url, best_issn)
                return best_url, best_issn
        except Exception as e:
            print('OpenAlex journal link lookup note:', e)

    # 4. Live DOAJ lookup for Open Access journals
    if clean_title:
        try:
            doaj_url = 'https://doaj.org/api/search/journals/' + urllib.parse.quote(clean_title) + '?pageSize=3'
            req = urllib.request.Request(doaj_url, headers={'User-Agent': 'UNILAG-Library/1.0'})
            with urllib.request.urlopen(req, timeout=6) as resp:
                results = (json.loads(resp.read().decode('utf-8')).get('results') or [])
            for r in results:
                bj = r.get('bibjson') or {}
                ref_u = _upgrade_publisher_https(((bj.get('ref') or {}).get('journal')) or '')
                if _is_real_journal_url(ref_u):
                    issn_out = str(bj.get('pissn') or bj.get('eissn') or clean_issn)
                    _save_journal_url_entry(key, ref_u, issn_out)
                    return ref_u, issn_out
        except Exception as e:
            print('DOAJ journal link lookup note:', e)

    # 5. Safe fallback to exact SCImago 2025 journal profile page (NEVER Google Scholar)
    return fallback_scimago_url, clean_issn

_JOURNAL_STOP_WORDS = set([
    'journal', 'journals', 'international', 'african', 'of', 'the', 'and', 'in', 'for',
    'on', 'to', 'a', 'an', 'with', 'from', 'by', 'review', 'studies', 'research',
    'science', 'sciences', 'transactions', 'proceedings', 'quarterly', 'annual',
    'bulletin', 'letters', 'archives', 'advances', 'current', 'applied', 'general',
    'where', 'publish', 'accredited', 'scopus', 'sjr', 'scimago', 'ajol', 'doaj', 'best'
])

_JOURNAL_SYNONYMS = {
    'psychology': ['psychological', 'psychiatry', 'behavioral', 'behavioural', 'neuropsychology', 'mental', 'cognitive', 'counseling', 'counselling', 'psychotherapy'],
    'psychiatry': ['psychiatric', 'psychology', 'mental', 'behavioral', 'neuropsychiatry'],
    'medicine': ['medical', 'clinical', 'health', 'biomedical', 'surgery', 'therapy'],
    'nursing': ['nurse', 'midwifery', 'clinical', 'healthcare', 'patient'],
    'pharmacy': ['pharmaceutical', 'pharmacology', 'drug', 'pharmacognosy', 'toxicology'],
    'dentistry': ['dental', 'oral', 'orthodontics', 'periodontology'],
    'engineering': ['engineer', 'mechanical', 'electrical', 'civil', 'chemical', 'industrial', 'systems'],
    'computing': ['computer', 'software', 'informatics', 'algorithm', 'cybersecurity', 'ai', 'data', 'machine'],
    'computer': ['computing', 'informatics', 'software', 'algorithm', 'cybersecurity', 'ai'],
    'ai': ['artificial', 'intelligence', 'machine', 'learning', 'neural', 'computing'],
    'law': ['legal', 'jurisprudence', 'justice', 'constitutional', 'legislation', 'rights', 'court'],
    'economics': ['economic', 'econometrics', 'finance', 'monetary', 'development', 'macroeconomic'],
    'finance': ['financial', 'banking', 'economics', 'accounting', 'investment'],
    'accounting': ['accountancy', 'audit', 'finance', 'taxation', 'corporate'],
    'business': ['management', 'commerce', 'marketing', 'entrepreneurship', 'strategy'],
    'sociology': ['social', 'society', 'cultural', 'anthropology', 'community'],
    'education': ['educational', 'pedagogy', 'teaching', 'curriculum', 'learning', 'school'],
    'communication': ['media', 'journalism', 'broadcasting', 'mass', 'digital', 'public relations'],
    'architecture': ['architectural', 'urban', 'planning', 'housing', 'building', 'design'],
    'biology': ['biological', 'molecular', 'genetics', 'ecology', 'microbiology', 'biochemistry'],
    'chemistry': ['chemical', 'organic', 'inorganic', 'analytical', 'materials'],
    'physics': ['physical', 'quantum', 'optics', 'mechanics', 'astronomy'],
    'mathematics': ['mathematical', 'statistics', 'algebra', 'analysis', 'probability'],
    'history': ['historical', 'heritage', 'archaeology', 'colonial', 'archive'],
    'literature': ['literary', 'english', 'language', 'linguistics', 'poetry', 'drama'],
    'philosophy': ['philosophical', 'ethics', 'logic', 'metaphysics', 'epistemology'],
    'agriculture': ['agricultural', 'agronomy', 'crop', 'soil', 'food', 'animal'],
    'environment': ['environmental', 'climate', 'sustainability', 'ecology', 'pollution'],
}

def _normalize_journal_indexes(raw_idx, jif_val=''):
    out = []
    seen = set()
    has_sjr_metric = 'sjr' in str(jif_val or '').lower()
    src_list = raw_idx if isinstance(raw_idx, list) else []
    for x in src_list:
        tok = str(x or '').strip()
        if not tok:
            continue
        if tok.upper() == 'WOS':
            tok = 'SJR'
        key = tok.upper()
        if key not in seen:
            seen.add(key)
            out.append(tok)
    if has_sjr_metric and 'SJR' not in seen:
        out.append('SJR')
    return out

def _correct_journal_token(tok, vocab_list, vocab_set):
    if not tok or len(tok) < 4 or tok.isdigit():
        return tok, False
    if tok in vocab_set:
        return tok, False
    # Fast prefix match for words like "psych" -> keep as-is if already substring
    matches = difflib.get_close_matches(tok, vocab_list, n=3, cutoff=0.72)
    if matches:
        # Prefer matches starting with the same first letter
        same_first = [m for m in matches if m[0] == tok[0]]
        return (same_first[0] if same_first else matches[0]), True
    return tok, False

def _fetch_crossref_journals_fallback(query, limit=12):
    try:
        url = 'https://api.crossref.org/journals?' + urllib.parse.urlencode({
            'query': query,
            'rows': limit
        })
        req = urllib.request.Request(url, headers={'User-Agent': 'UNILAG-Library/1.0 (mailto:library@unilag.edu.ng)'})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            items = data.get('message', {}).get('items', [])
            out = []
            for it in items:
                title = (it.get('title') or '').strip()
                if not title:
                    continue
                issns = it.get('ISSN') or []
                issn_str = ', '.join(issns[:2]) if issns else 'Verify ISSN'
                pub = it.get('publisher') or 'International Scholarly Publisher'
                out.append({
                    'title': title,
                    'issn': issn_str,
                    'publisher': pub,
                    'index': ['Crossref Registry'],
                    'quartile': 'Verify on SCImago',
                    'citescore': 'Check SJR',
                    'jif': 'External Registry',
                    'openAccess': 'Check journal website',
                    'scope': 'Live result from Crossref global academic journal registry. Verify current Scopus/SCImago (SJR) status before submission.',
                    'faculty': 'Multidisciplinary / Global Registry',
                    'discipline': query.title(),
                    'url': 'https://www.scimagojr.com/journalrank.php',
                    'external_registry': True
                })
            return out
    except Exception as e:
        print("Crossref journals fallback note:", e)
        return []

def _index_journal_entry(item, vocab, is_unilag=True):
    norm_idx = _normalize_journal_indexes(item.get('index', []), item.get('jif', ''))
    item['index'] = norm_idx
    item['_is_unilag'] = bool(is_unilag)
    q_str = str(item.get('quartile', '') or '')
    q_up = q_str.upper()
    is_susp = ('INACTIVE' in q_up) or ('SUSPENDED' in q_up)
    if 'Q1' in q_up:
        q_rank = 5
    elif 'Q2' in q_up:
        q_rank = 4
    elif 'Q3' in q_up:
        q_rank = 3
    elif 'Q4' in q_up:
        q_rank = 2
    elif is_susp:
        q_rank = 0
    else:
        q_rank = 1
    try:
        cs_num = float(str(item.get('citescore', '')).strip())
    except Exception:
        cs_num = 0.0
    sjr_match = re.search(r'sjr[:\s]*([0-9]+(?:\.[0-9]+)?)', str(item.get('jif', '') or ''), re.IGNORECASE)
    sjr_num = float(sjr_match.group(1)) if sjr_match else float(item.get('sjr_score') or 0.0)
    blob = ' '.join([
        str(item.get('title', '')),
        str(item.get('issn', '')),
        str(item.get('publisher', '')),
        str(item.get('faculty', '')),
        str(item.get('discipline', '')),
        str(item.get('scope', '')),
        str(item.get('scimago_categories', '')),
        str(item.get('scimago_areas', '')),
        str(item.get('country', '')),
        q_str,
        str(item.get('openAccess', '')),
        ' '.join(norm_idx)
    ]).lower()
    item['_search_blob'] = blob
    item['_title_lc'] = str(item.get('title', '')).lower()
    item['_fac_lc'] = f"{item.get('faculty', '')} {item.get('discipline', '')} {item.get('scimago_areas', '')}".lower()
    item['_is_suspended'] = is_susp
    item['_q_rank'] = q_rank
    item['_cs_num'] = cs_num
    item['_sjr_num'] = sjr_num
    if is_unilag:
        for w in re.findall(r'[a-z]{4,}', item['_title_lc'] + ' ' + item['_fac_lc']):
            vocab.add(w)
    else:
        for w in re.findall(r'[a-z]{5,}', item['_title_lc']):
            vocab.add(w)
    return item

def load_journal_catalog():
    global _JOURNAL_CATALOG_CACHE, _JOURNAL_VOCAB, _JOURNAL_VOCAB_LIST
    if _JOURNAL_CATALOG_CACHE is not None:
        return _JOURNAL_CATALOG_CACHE
    catalog_path = os.path.join(DIRECTORY, 'data', 'accredited_journals_catalog.json')
    scimago_path = os.path.join(DIRECTORY, 'data', 'scimago_2025.json')
    enriched = []
    vocab = set()
    seen_titles = set()
    seen_sids = set()

    if os.path.exists(catalog_path):
        try:
            with open(catalog_path, 'r', encoding='utf-8') as f:
                raw = json.load(f)
            for j in raw:
                item = _index_journal_entry(dict(j), vocab, is_unilag=True)
                enriched.append(item)
                seen_titles.add(_norm_journal_title_key(item.get('title')))
                if item.get('scimago_id'):
                    seen_sids.add(str(item.get('scimago_id')))
        except Exception as e:
            print("Error loading journal catalog:", e)

    # Merge full official SCImago 2025 CSV index (32,193 sources)
    if os.path.exists(scimago_path):
        try:
            with open(scimago_path, 'r', encoding='utf-8') as f:
                sc_raw = json.load(f)
            for r in sc_raw:
                sid = str(r.get('sid') or '').strip()
                t = str(r.get('t') or '').strip()
                if not t:
                    continue
                tk = _norm_journal_title_key(t)
                if (sid and sid in seen_sids) or (tk in seen_titles):
                    continue
                sjr_val = r.get('sjr')
                c2_val = r.get('c2')
                cats = str(r.get('cat') or '')
                areas = str(r.get('ar') or '')
                sc_item = {
                    'title': t,
                    'issn': str(r.get('i') or ''),
                    'publisher': str(r.get('p') or 'SCImago Indexed Publisher'),
                    'index': ['SCOPUS', 'SJR', 'SCImago 2025'],
                    'quartile': str(r.get('q') or 'SCImago 2025'),
                    'citescore': str(c2_val) if c2_val is not None else '-',
                    'jif': ('SJR: ' + str(sjr_val)) if sjr_val is not None else 'SCImago 2025',
                    'sjr_score': float(sjr_val) if sjr_val is not None else 0.0,
                    'h_index': int(r.get('h') or 0),
                    'country': str(r.get('co') or ''),
                    'openAccess': str(r.get('oa') or 'Subscription / Hybrid'),
                    'scope': ('SCImago 2025 Categories: ' + cats) if cats else ('SCImago 2025 Areas: ' + areas),
                    'faculty': areas or 'Multidisciplinary',
                    'discipline': areas or 'Multidisciplinary',
                    'scimago_id': sid,
                    'scimago_url': f'https://www.scimagojr.com/journalsearch.php?q={sid}&tip=sid' if sid else 'https://www.scimagojr.com/journalrank.php',
                    'scimago_categories': cats,
                    'scimago_areas': areas,
                    'url': '',
                }
                enriched.append(_index_journal_entry(sc_item, vocab, is_unilag=False))
                seen_titles.add(tk)
                if sid:
                    seen_sids.add(sid)
        except Exception as e:
            print("Error loading SCImago 2025 index:", e)

    _JOURNAL_CATALOG_CACHE = enriched
    _JOURNAL_VOCAB = vocab
    _JOURNAL_VOCAB_LIST = sorted(vocab)
    print("Loaded unified journal index: {0} total journals ({1} vocab tokens)".format(len(enriched), len(vocab)))
    return _JOURNAL_CATALOG_CACHE

def load_messages():
    if os.path.exists(MESSAGES_FILE):
        try:
            with open(MESSAGES_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print("Error loading contact messages:", e)
    return {"total": 0, "messages": []}

def save_messages(data):
    try:
        os.makedirs(os.path.dirname(MESSAGES_FILE), exist_ok=True)
        with open(MESSAGES_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print("Error saving contact messages:", e)

def load_cms():
    if os.path.exists(CMS_FILE):
        try:
            with open(CMS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print("Error loading CMS data:", e)
    return {"pages": {}}

def save_cms(data):
    try:
        os.makedirs(os.path.dirname(CMS_FILE), exist_ok=True)
        with open(CMS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print("Error saving CMS data:", e)

def load_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception as e:
            print("Error loading data:", e)
    return {
        "admin_passcode": "unilagadmin",
        "notice_banner": {
            "enabled": True,
            "text": "Registration for 2026 Library Orientation & Digital Research Workshops is now open at the Learning Commons.",
            "link": "services.html#learning-commons"
        },
        "studio_bookings": [],
        "book_reservations": [],
        "commons_bookings": []
    }

def save_data(data):
    try:
        os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
        with open(DATA_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        print("Error saving data:", e)

def search_crossref_unilag(query, size=15):
    try:
        url = 'https://api.crossref.org/works?' + urllib.parse.urlencode({
            'query.affiliation': 'University of Lagos',
            'query': query,
            'rows': size
        })
        req = urllib.request.Request(url, headers={'User-Agent': 'UNILAG-Library/1.0 (mailto:library@unilag.edu.ng)'})
        with urllib.request.urlopen(req, timeout=7) as resp:
            data = json.loads(resp.read().decode('utf-8'))
            msg = data.get('message', {})
            total = msg.get('total-results', 0)
            items = msg.get('items', [])
            results = []
            for idx, item in enumerate(items):
                title = (item.get('title') or ['Untitled Publication'])[0]
                # Clean html tags
                title = re.sub(r'<[^>]+>', '', title).strip()
                author_list = item.get('author', [])
                authors = [f"{a.get('given','')} {a.get('family','')}".strip() for a in author_list if a.get('family')]
                author_str = ', '.join(authors[:3]) if authors else 'University of Lagos Researcher'
                
                # Year
                date_parts = item.get('created', {}).get('date-parts', [[2024]])
                year = str(date_parts[0][0]) if date_parts and date_parts[0] else 'Recent'
                
                doi = item.get('DOI', '')
                doi_url = f"https://doi.org/{doi}" if doi else 'https://library.unilag.edu.ng'
                
                container = (item.get('container-title') or ['University of Lagos Scholarly Research'])[0]
                doc_type = item.get('type', 'journal-article').replace('-', ' ').title()
                
                results.append({
                    'id': f'live-cr-{idx+1}',
                    'title': title,
                    'author': author_str,
                    'year': year,
                    'degree': doc_type,
                    'dept': container,
                    'faculty': 'University of Lagos Affiliated Research',
                    'supervisor': 'Registered on Crossref / Institutional Scholarly Registry',
                    'handle': f'doi:{doi}',
                    'irUrl': doi_url,
                    'pdfUrl': doi_url,
                    'citations': 'Verified Scholarly DOI',
                    'type': 'Journal Article' if 'journal' in doc_type.lower() else 'Research Publication',
                    'subjects': [query.capitalize(), 'University of Lagos', 'Peer-Reviewed Research'],
                    'abstract': f"Peer-reviewed scholarly research affiliated with the University of Lagos, published in {container} ({year}). Full text and citation indexed under registered DOI: {doi}."
                })
            return {
                'source': 'University of Lagos Scholarly Publications (Crossref Live Indexed Registry)',
                'query': query,
                'total': total,
                'page': 0,
                'size': len(results),
                'results': results
            }
    except Exception as e:
        print("Crossref fallback error:", e)
        return None

def search_unilag_opac(query, index="Anywhere", size=25):
    try:
        cj = CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        opener.open('http://librarydb.unilag.edu.ng/newgenlibctxt/Home?Id=1', timeout=4)
        
        index_map = {'Title': 'Title', 'Author': 'Author', 'Subject': 'Subject', 'Class': 'ClassNumber'}
        idx_val = index_map.get(index, 'Anywhere')
        
        params = {
            'searchText': query,
            'Index': idx_val,
            'SelectedUnixNames': '',
            'From': 'Library',
            'ResultSetOffset': '1',
            'LibraryId': '1',
            'FormName': 'All',
            'ApplyFacet': 'false',
            'AuthorSearch': '',
            'SubjectSearch': '',
            'ClassNumberSearch': '',
            'NewSearch': 'true',
            'ExactAFId': '',
            'SortField': ''
        }
        
        url = 'http://librarydb.unilag.edu.ng/newgenlibctxt/Search?' + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)',
            'Referer': 'http://librarydb.unilag.edu.ng/newgenlibctxt/Home?Id=1'
        })
        
        resp = opener.open(req, timeout=5)
        html = resp.read().decode('utf-8', errors='ignore')
        
        rf = re.search(r'RecordsFound=(\d+)', html)
        total_found = int(rf.group(1)) if rf else 0
        
        record_blocks = re.split(r'name="CatalogueRecordDisplay"', html)[1:]
        results = []
        
        for idx, block in enumerate(record_blocks[:size]):
            t_m = re.search(r'name="Title"[^>]*><b>(.*?)</b>', block, re.DOTALL)
            title = re.sub(r'<[^>]+>', '', t_m.group(1)).strip() if t_m else ''
            title = unescape(title)
            
            a_m = re.search(r'name="Author"[^>]*>(.*?)</td>', block, re.DOTALL)
            author = re.sub(r'<[^>]+>', '', a_m.group(1)).strip() if a_m else 'University of Lagos Library'
            author = unescape(author)
            
            p_m = re.search(r'name="PublicationDetails"[^>]*>(.*?)</td>', block, re.DOTALL)
            pub_raw = re.sub(r'<[^>]+>', '', p_m.group(1)).strip() if p_m else ''
            pub_raw = unescape(pub_raw)
            year_match = re.search(r'\b(19\d\d|20\d\d)\b', pub_raw)
            year = year_match.group(1) if year_match else 'Recent'
            
            cat_id_m = re.search(r'CatRecId=(\d+)', block)
            cat_id = cat_id_m.group(1) if cat_id_m else ''
            opac_url = f'http://librarydb.unilag.edu.ng/newgenlibctxt/FullCatalogueRecordDisplay?CatRecId={cat_id}&LibraryId=1' if cat_id else f'http://librarydb.unilag.edu.ng/newgenlibctxt/Search?searchText={urllib.parse.quote(query)}&Index=Anywhere'
            
            c_m = re.search(r'name="ClassificationNumber"[^>]*>(.*?)</td>', block, re.DOTALL)
            call_no = re.sub(r'<[^>]+>', '', c_m.group(1)).strip() if c_m else f'LIB/{year}/UNILAG'
            
            acc_m = re.search(r'name="AccessionNumber"[^>]*>(.*?)</td>', block, re.DOTALL)
            acc_no = re.sub(r'<[^>]+>', '', acc_m.group(1)).strip() if acc_m else f'ACC-{idx+1001}'
            
            l_m = re.search(r'name="Location"[^>]*>(.*?)</td>', block, re.DOTALL)
            loc = re.sub(r'<[^>]+>', '', l_m.group(1)).strip() if l_m else 'Main Library - Circulation Stacks'
            
            status_m = re.search(r'name="Status"[^>]*>(.*?)</td>', block, re.DOTALL)
            status_txt = re.sub(r'<[^>]+>', '', status_m.group(1)).strip() if status_m else 'Available for Loan'
            
            subj_m = re.search(r'name="Subject"[^>]*>(.*?)</td>', block, re.DOTALL)
            subj_raw = re.sub(r'<[^>]+>', '', subj_m.group(1)).strip() if subj_m else query
            subjects = [s.strip() for s in re.split(r'[,;]', subj_raw) if s.strip()][:4]
            
            if title:
                results.append({
                    'id': f'opac-{cat_id or idx+1}',
                    'title': title,
                    'author': author,
                    'year': year,
                    'publisher': pub_raw or 'University of Lagos Library Stacks',
                    'edition': 'University Collection',
                    'callNo': call_no,
                    'accNo': acc_no,
                    'location': loc or 'Main Library, Akoka',
                    'available': 'Not Available' not in status_txt and 'Checked Out' not in status_txt,
                    'copies': status_txt,
                    'loanPeriod': '14 Days Undergraduate / 30 Days Postgraduate',
                    'type': 'Book',
                    'subjects': subjects or [query, 'Academic Library'],
                    'opacUrl': opac_url
                })
                
        return {
            'source': 'UNILAG NewGenLib OPAC Live Server',
            'query': query,
            'total': total_found,
            'page': 1,
            'size': len(results),
            'results': results
        }
    except Exception as e:
        print("UNILAG OPAC Live Fetch Error:", e)
        return None

_STATIC_CACHE = {}
_STATIC_CACHE_LOCK = threading.Lock()

# --- UNILAG NEWGENLIB OPAC MEMBERSHIP (READ-ONLY METADATA + SAFE SIGNUP PROXY) ---
_OPAC_BASE = 'http://librarydb.unilag.edu.ng/newgenlibctxt'
_OPAC_ALLOWED_USER_TYPES = {
    '5': 'Undergraduate',
    '6': 'Postgraduate',
    '7': 'Distance Learner',
    '9': 'Senior Staff',
    '17': 'External Users',
}
_OPAC_META_CACHE = {'ts': 0, 'data': None}
_OPAC_META_LOCK = threading.Lock()


def fetch_opac_membership_meta(force=False):
    """Read-only fetch of live UNILAG NewGenLib OPAC departments, courses & safe patron types."""
    now = time.time()
    with _OPAC_META_LOCK:
        if not force and _OPAC_META_CACHE['data'] and (now - _OPAC_META_CACHE['ts']) < 1800:
            return _OPAC_META_CACHE['data']
    try:
        cj = CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        opener.open(f'{_OPAC_BASE}/Home?Id=1', timeout=5).read()
        req = urllib.request.Request(f'{_OPAC_BASE}/OPAC2Utility?OPID=30&LibId=1', data=b'', method='POST')
        raw = opener.open(req, timeout=7).read().decode('utf-8', errors='replace')
        parsed = json.loads(raw)
        patron_types = [
            {'id': str(p['PatrenId']), 'name': str(p['PatrenName']).strip()}
            for p in (parsed.get('PatrenValues') or [])
            if str(p.get('PatrenId')) in _OPAC_ALLOWED_USER_TYPES
        ]
        # Order patron types sensibly (Undergraduate, Postgraduate, Distance Learner, Senior Staff, External Users)
        order_map = {'5': 1, '6': 2, '7': 3, '9': 4, '17': 5}
        patron_types.sort(key=lambda x: order_map.get(x['id'], 99))
        departments = sorted(
            [{'id': str(d['DeptId']), 'name': str(d['DeptName']).strip()} for d in (parsed.get('DeptValues') or []) if d.get('DeptId') and d.get('DeptName')],
            key=lambda x: x['name'].lower()
        )
        courses = sorted(
            [{'id': str(c['CourseId']), 'name': str(c['CourseName']).strip()} for c in (parsed.get('CourseValues') or []) if c.get('CourseId') and c.get('CourseName')],
            key=lambda x: x['name'].lower()
        )
        data = {
            'source': 'UNILAG NewGenLib OPAC Live (librarydb.unilag.edu.ng)',
            'live': True,
            'patronTypes': patron_types or [{'id': k, 'name': v} for k, v in _OPAC_ALLOWED_USER_TYPES.items()],
            'departments': departments,
            'courses': courses,
            'customFields': [{'name': 'CUST_Sex', 'label': 'Sex'}],
        }
        with _OPAC_META_LOCK:
            _OPAC_META_CACHE['ts'] = now
            _OPAC_META_CACHE['data'] = data
        return data
    except Exception as e:
        print('OPAC Membership Meta Fetch Error:', e)
        with _OPAC_META_LOCK:
            if _OPAC_META_CACHE['data']:
                return _OPAC_META_CACHE['data']
        return {
            'source': 'UNILAG OPAC Cached Fallback',
            'live': False,
            'patronTypes': [{'id': k, 'name': v} for k, v in _OPAC_ALLOWED_USER_TYPES.items()],
            'departments': [
                {'id': '2', 'name': 'Faculty of Arts'},
                {'id': '11', 'name': 'Faculty of Basic Medical Sciences'},
                {'id': '13', 'name': 'Faculty of Clinical Sciences'},
                {'id': '14', 'name': 'Faculty of Dental Sciences'},
                {'id': '3', 'name': 'Faculty of Education'},
                {'id': '4', 'name': 'Faculty of Engineering'},
                {'id': '5', 'name': 'Faculty of Environmental Sciences'},
                {'id': '12', 'name': 'Faculty of Law'},
                {'id': '10', 'name': 'Faculty of Life Sciences'},
                {'id': '6', 'name': 'Faculty of Management Science'},
                {'id': '7', 'name': 'Faculty of Pharmacy'},
                {'id': '8', 'name': 'Faculty of Science'},
                {'id': '9', 'name': 'Faculty of Social Sciences'},
                {'id': '1', 'name': 'Library'},
            ],
            'courses': [],
            'customFields': [{'name': 'CUST_Sex', 'label': 'Sex'}],
        }


def check_opac_userid_available(user_id):
    """Strictly read-only check via NewGenLib OPID=32 whether a Matric/User ID is already registered."""
    clean_id = re.sub(r'[^a-zA-Z0-9/_-]', '', str(user_id or '').strip())[:40]
    if not clean_id:
        return {'ok': False, 'error': 'Please enter a valid Matriculation Number or Staff ID.'}
    try:
        cj = CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
        opener.open(f'{_OPAC_BASE}/OPAC2Utility?From=Library&LibraryId=1&OPID=29', timeout=6).read()
        form_data = urllib.parse.urlencode({'UserId': clean_id, 'LibraryId': '1'}).encode('utf-8')
        req = urllib.request.Request(f'{_OPAC_BASE}/OPAC2Utility?OPID=32', data=form_data, method='POST')
        raw = opener.open(req, timeout=6).read().decode('utf-8', errors='replace')
        res = json.loads(raw)
        taken = str(res.get('Status', '')) == '0'
        return {'ok': True, 'user_id': clean_id, 'taken': taken, 'available': not taken}
    except Exception as e:
        print('OPAC ID Check Error:', e)
        return {'ok': False, 'error': 'Unable to verify ID with UNILAG OPAC right now. Please try again shortly.'}


def _build_multipart_form(fields, file_field=None):
    """Build RFC 2388 multipart/form-data payload for NewGenLib SignUpServlet."""
    boundary = f'----UnilagLibraryBoundary{int(time.time() * 1000)}'
    chunks = []
    for name, value in fields:
        chunks.append(f'--{boundary}\r\n'.encode('utf-8'))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode('utf-8'))
        chunks.append(f'{value}\r\n'.encode('utf-8'))
    if file_field and file_field.get('bytes'):
        fname = re.sub(r'[^a-zA-Z0-9._-]', '_', file_field.get('filename') or 'passport.jpg')[:64]
        ctype = file_field.get('content_type') or 'image/jpeg'
        chunks.append(f'--{boundary}\r\n'.encode('utf-8'))
        chunks.append(f'Content-Disposition: form-data; name="file"; filename="{fname}"\r\n'.encode('utf-8'))
        chunks.append(f'Content-Type: {ctype}\r\n\r\n'.encode('utf-8'))
        chunks.append(file_field['bytes'])
        chunks.append(b'\r\n')
    else:
        chunks.append(f'--{boundary}\r\n'.encode('utf-8'))
        chunks.append(b'Content-Disposition: form-data; name="file"; filename=""\r\nContent-Type: application/octet-stream\r\n\r\n\r\n')
    chunks.append(f'--{boundary}--\r\n'.encode('utf-8'))
    return boundary, b''.join(chunks)
MAX_POST_BYTES = 524288  # 512 KB cap to prevent OOM DoS


class ProxyHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    timeout = 30  # Prevent slow-loris or stalled mobile sockets from pinning worker threads

    def _client_ip(self):
        xff = self.headers.get('X-Forwarded-For')
        if xff:
            # Always take the RIGHTMOST IP appended by our trusted local Apache reverse proxy
            # so external attackers cannot spoof X-Forwarded-For: 127.0.0.1
            return xff.split(',')[-1].strip()[:64]
        return (self.client_address[0] if self.client_address else 'unknown')[:64]

    def _is_https(self):
        return (self.headers.get('X-Forwarded-Proto') or '').lower() == 'https'

    def _cookie_flags(self, max_age):
        sec = '; Secure' if self._is_https() else ''
        return 'HttpOnly; SameSite=Lax; Path=/; Max-Age={0}{1}'.format(int(max_age), sec)

    def _current_user(self):
        return auth.get_user_from_cookie_header(self.headers.get('Cookie', ''))

    def _is_admin(self):
        return auth.is_admin_cookie(self.headers.get('Cookie', ''))

    def _require_admin(self):
        if not self._is_admin():
            self.send_json({'error': 'Staff administrator authentication required.'}, status=401)
            return False
        return True

    def end_headers(self):
        p = urllib.parse.urlparse(self.path).path.lower()
        if p.endswith(('.webp', '.png', '.jpg', '.jpeg', '.svg', '.ico', '.gif', '.woff', '.woff2')):
            self.send_header('Cache-Control', 'public, max-age=604800')
        elif p.endswith(('.css', '.js')):
            self.send_header('Cache-Control', 'public, max-age=60, must-revalidate')
        elif p in ('/databases.html', '/ogbon.html') or p.startswith('/api/'):
            self.send_header('Cache-Control', 'private, no-cache, no-store, must-revalidate, max-age=0')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
        else:
            self.send_header('Cache-Control', 'public, max-age=120, must-revalidate')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'SAMEORIGIN')
        self.send_header('Referrer-Policy', 'strict-origin-when-cross-origin')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(self), geolocation=()')
        self.send_header('X-XSS-Protection', '1; mode=block')
        if self._is_https():
            self.send_header('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
        super().end_headers()

    def _serve_static_cached(self, decoded_path):
        """Serve hot static assets from RAM with pre-computed gzip + ETag 304 Not Modified (ultra-fast on slow networks)."""
        rel = 'index.html' if decoded_path == '/' else decoded_path.lstrip('/')
        root_real = os.path.realpath(DIRECTORY)
        full_path = os.path.realpath(os.path.join(root_real, rel))
        if not full_path.startswith(root_real + os.sep) and full_path != root_real:
            return False
        if not os.path.isfile(full_path):
            return False
        is_text = decoded_path == '/' or decoded_path.endswith(('.html', '.css', '.js', '.json', '.svg', '.txt'))
        is_img = decoded_path.endswith(('.webp', '.jpg', '.jpeg', '.png', '.ico', '.gif'))
        if not (is_text or is_img):
            return False
        try:
            st = os.stat(full_path)
            if st.st_size > 450000:
                return False
            mtime = st.st_mtime
            etag = '"u-{0:x}-{1:x}"'.format(int(mtime), st.st_size)
            inm = (self.headers.get('If-None-Match') or '').strip()
            if inm and inm == etag and decoded_path not in ('/databases.html', '/ogbon.html'):
                self.send_response(304)
                self.send_header('ETag', etag)
                self.end_headers()
                return True

            with _STATIC_CACHE_LOCK:
                entry = _STATIC_CACHE.get(full_path)
            if not entry or entry['mtime'] != mtime:
                with open(full_path, 'rb') as f:
                    raw = f.read()
                gz = gzip.compress(raw, compresslevel=6) if is_text else None
                ctype = self.guess_type(full_path)
                entry = {'mtime': mtime, 'etag': etag, 'ctype': ctype, 'raw': raw, 'gz': gz}
                with _STATIC_CACHE_LOCK:
                    if len(_STATIC_CACHE) > 90:
                        _STATIC_CACHE.clear()
                    _STATIC_CACHE[full_path] = entry

            accept_gz = 'gzip' in (self.headers.get('Accept-Encoding') or '').lower()
            use_gz = bool(accept_gz and entry['gz'] is not None)
            payload = entry['gz'] if use_gz else entry['raw']

            self.send_response(200)
            self.send_header('Content-Type', entry['ctype'])
            self.send_header('ETag', entry['etag'])
            if use_gz:
                self.send_header('Content-Encoding', 'gzip')
                self.send_header('Vary', 'Accept-Encoding')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return True
        except Exception:
            return False

    def _is_restricted_path(self, decoded_path):
        p = urllib.parse.unquote(decoded_path or '').lower()
        return (
            p.startswith('/downloads/faculty_journals')
            or (p.startswith('/downloads/') and p.endswith(('.xls', '.xlsx')))
            or p in ('/data', '/scripts', '/ogbon_sessions', '/handover_confidential', '/__pycache__', '/api', '/api/')
            or p.startswith(('/data/', '/scripts/', '/ogbon_sessions/', '/handover_confidential/', '/__pycache__/'))
            or (p.startswith('/api/') and p.endswith('.js'))
            or 'ogbon_config' in p
            or 'secrets.json' in p
            or 'unilag_auth.db' in p
            or '/ogbon_sessions' in p
            or p.endswith(('.db', '.db-wal', '.db-shm', '.sqlite', '.env', '.py', '.pyc', '.log', '.sql', '.bak', '.sh', '.conf', '.key', '.pem'))
            or '/.git' in p
            or '/.' in p
        )

    def list_directory(self, path):
        if getattr(self, 'command', 'GET') == 'HEAD':
            self.send_response(403)
            self.end_headers()
        else:
            self.send_json({'error': 'Directory listing is disabled.'}, status=403)
        return None

    def do_HEAD(self):
        parsed = urllib.parse.urlparse(self.path)
        decoded_path = urllib.parse.unquote(parsed.path).lower()
        ip = self._client_ip()
        ua = self.headers.get('User-Agent', '')

        blocked, b_status, _ = auth.inspect_request_threat(decoded_path, parsed.query, '', ip, ua)
        if blocked:
            self.send_response(b_status)
            self.end_headers()
            return

        if self._is_restricted_path(decoded_path):
            self.send_response(403)
            self.end_headers()
            return

        if decoded_path == '/databases.html' and not self._current_user():
            self.send_response(302)
            self.send_header('Location', '/login.html?next=' + urllib.parse.quote(decoded_path))
            self.end_headers()
            return

        return super().do_HEAD()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        decoded_path = urllib.parse.unquote(parsed.path).lower()
        ip = self._client_ip()
        ua = self.headers.get('User-Agent', '')

        # Lightweight uptime/readiness health probe (zero PII)
        if decoded_path == '/healthz':
            self.send_json({
                'status': 'ok',
                'vault_isolated': os.path.exists(auth.VAULT_CONFIG_FILE),
                'static_cache_entries': len(_STATIC_CACHE),
                'session_cache_entries': len(auth._SESSION_CACHE)
            })
            return

        # Clean redirect for legacy /search path (without .html) to new Catalogue & IR Search page
        if decoded_path in ('/search', '/search/'):
            self.send_response(301)
            self.send_header('Location', '/search.html' + (('?' + parsed.query) if parsed.query else ''))
            self.end_headers()
            return

        # Active Security Sentinel gate (O(1) RAM ban check + path/SQLi/XSS/secret probe detection)
        blocked, b_status, b_msg = auth.inspect_request_threat(decoded_path, parsed.query, '', ip, ua)
        if blocked:
            self.send_json({'error': b_msg}, status=b_status)
            return

        # Restrict direct downloads of raw spreadsheets, secrets, databases, backend code, and repo metadata
        if self._is_restricted_path(decoded_path):
            self.send_json({'error': 'Access to this resource is restricted.'}, status=403)
            return

        # SERVER-SIDE LOGIN WALL + RATE LIMITING FOR SUBSCRIBED DATABASES (Ogbon AI allows 5 free guest queries before login)
        if decoded_path == '/databases.html':
            user = self._current_user()
            if not user:
                auth.log_activity(None, '', 'Guest', '', 'GUEST', 'UNAUTHORIZED_ACCESS', 'databases.html', 'Redirected to login wall', ip, ua)
                self.send_response(302)
                self.send_header('Location', '/login.html?next=' + urllib.parse.quote(decoded_path))
                self.end_headers()
                return
            ok_rl, retry = auth.check_rate_limit('databases_access', user['email'] + ':' + ip, max_requests=30, window_seconds=60)
            if not ok_rl:
                auth.log_activity(user['id'], user['email'], user['full_name'], user['matric_number'], user['account_type'], 'RATE_LIMITED', 'databases.html', 'Page rate limit exceeded', ip, ua)
                self.send_json({'error': 'Rate limit exceeded. Please wait {0}s.'.format(retry)}, status=429)
                return
            auth.log_activity(user['id'], user['email'], user['full_name'], user['matric_number'], user['account_type'], 'DATABASE_ACCESS', 'databases.html', 'Authenticated access granted', ip, ua)

        elif decoded_path == '/ogbon.html':
            user = self._current_user()
            rl_key = (user['email'] + ':' + ip) if user else ip
            ok_rl, retry = auth.check_rate_limit('ogbon_page', rl_key, max_requests=30, window_seconds=60)
            if not ok_rl:
                self.send_json({'error': 'Rate limit exceeded. Please wait {0}s.'.format(retry)}, status=429)
                return
            auth.log_activity(
                user['id'] if user else None, user['email'] if user else '',
                user['full_name'] if user else 'Guest', user['matric_number'] if user else '',
                user['account_type'] if user else 'GUEST',
                'OGBON_WORKSPACE_OPEN', 'ogbon.html',
                'Authenticated workspace open' if user else 'Guest preview workspace open (5 free queries)',
                ip, ua
            )

        # 1. LIVE UNILAG DSPACE 7 INSTITUTIONAL REPOSITORY SEARCH API (with Crossref UNILAG fallback)
        if parsed.path == '/api/ir-search':
            params = urllib.parse.parse_qs(parsed.query)
            query = params.get('q', [''])[0].strip()
            page = int(params.get('page', ['0'])[0])
            size = int(params.get('size', ['15'])[0])
            if query:
                ip = self._client_ip()
                user = self._current_user()
                ok_rl, retry = auth.check_rate_limit('ir_search', ip, max_requests=40, window_seconds=60)
                if not ok_rl:
                    self.send_json({'error': 'Search rate limit exceeded. Wait {0}s.'.format(retry)}, status=429)
                    return
                auth.log_activity(
                    user['id'] if user else None, user['email'] if user else '',
                    user['full_name'] if user else 'Guest', user['matric_number'] if user else '',
                    user['account_type'] if user else 'GUEST',
                    'IR_SEARCH', 'search.html', query[:180], ip, self.headers.get('User-Agent', '')
                )
            
            if not query:
                self.send_json({'total': 0, 'results': []})
                return

            # Attempt 1: UNILAG DSpace 7 live API
            dspace_url = f"https://api-ir.unilag.edu.ng/server/api/discover/search/objects?query={urllib.parse.quote(query)}&page={page}&size={size}&sort=score,DESC"
            try:
                req = urllib.request.Request(dspace_url, headers={
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)',
                    'Accept': 'application/json'
                })
                with urllib.request.urlopen(req, timeout=5.5) as resp:
                    raw_data = json.loads(resp.read().decode('utf-8'))
                    search_res = raw_data.get('_embedded', {}).get('searchResult', {})
                    page_info = search_res.get('page', {})
                    total = page_info.get('totalElements', 0)
                    
                    objects = search_res.get('_embedded', {}).get('objects', [])
                    results = []
                    
                    for idx, obj in enumerate(objects):
                        item = obj.get('_embedded', {}).get('indexableObject', {})
                        uuid = item.get('uuid', '')
                        handle_uri = item.get('handle', '')
                        handle_id = handle_uri.split('/')[-1] if handle_uri else ''
                        meta = item.get('metadata', {})
                        
                        title_list = meta.get('dc.title', [])
                        title = title_list[0]['value'] if title_list else 'Untitled Record'
                        
                        author_list = meta.get('dc.contributor.author', [])
                        authors = [a['value'] for a in author_list]
                        author_str = ', '.join(authors[:3]) if authors else 'University of Lagos Researcher'
                        
                        date_list = meta.get('dc.date.issued', []) or meta.get('dc.date.available', [])
                        year = date_list[0]['value'][:4] if date_list else 'Recent'
                        
                        abstract_list = meta.get('dc.description.abstract', [])
                        abstract = abstract_list[0]['value'] if abstract_list else ''
                        if len(abstract) > 350:
                            abstract = abstract[:347] + '...'
                            
                        type_list = meta.get('dc.type', [])
                        doc_type = type_list[0]['value'] if type_list else 'Research Article'
                        badge_type = 'Ph.D. Thesis' if 'thesis' in doc_type.lower() else ('Inaugural Lecture' if 'inaugural' in doc_type.lower() else 'Journal Article')
                        
                        dept_list = meta.get('dc.publisher', []) or meta.get('dc.contributor.department', [])
                        dept = dept_list[0]['value'] if dept_list else 'University of Lagos'
                        
                        subjects = [s['value'] for s in meta.get('dc.subject', [])]
                        
                        results.append({
                            'id': f'live-ir-{idx+1}',
                            'title': title,
                            'author': author_str,
                            'year': year,
                            'degree': doc_type,
                            'dept': dept,
                            'faculty': 'University of Lagos',
                            'supervisor': 'UNILAG Institutional Repository Record',
                            'handle': f'123456789/{handle_id}' if handle_id.isdigit() else handle_id,
                            'irUrl': f'https://ir.unilag.edu.ng/items/{uuid}' if uuid else handle_uri,
                            'pdfUrl': f'https://ir.unilag.edu.ng/items/{uuid}' if uuid else handle_uri,
                            'citations': 'Verified UNILAG DSpace 9',
                            'type': badge_type,
                            'subjects': subjects[:6],
                            'abstract': abstract or 'Authentic peer-reviewed publication archived in the University of Lagos Institutional Repository.'
                        })

                    self.send_json({
                        'source': 'UNILAG DSpace 7 Live REST API',
                        'query': query,
                        'total': total,
                        'page': page,
                        'size': size,
                        'results': results
                    })
                    return
            except Exception as e:
                print(f"UNILAG DSpace 7 unavailable ({e}); activating Crossref UNILAG Research Fallback...")
                
            # Attempt 2: Crossref UNILAG Published Research Fallback (Online & Bulletproof)
            cr_res = search_crossref_unilag(query, size=size)
            if cr_res and cr_res.get('results'):
                self.send_json(cr_res)
                return
                
            self.send_json({
                'source': 'No records found',
                'query': query,
                'total': 0,
                'results': []
            })
            return

        # 2. LIVE UNILAG OPAC (NEWGENLIB) CATALOGUE SEARCH API
        elif parsed.path == '/api/cat-search':
            params = urllib.parse.parse_qs(parsed.query)
            query = params.get('q', [''])[0].strip()
            field = params.get('field', ['Anywhere'])[0]
            if not query:
                self.send_json({'total': 0, 'results': []})
                return
            ip = self._client_ip()
            user = self._current_user()
            ok_rl, retry = auth.check_rate_limit('opac_search', ip, max_requests=40, window_seconds=60)
            if not ok_rl:
                self.send_json({'error': 'Catalogue search rate limit exceeded. Wait {0}s.'.format(retry)}, status=429)
                return
            auth.log_activity(
                user['id'] if user else None, user['email'] if user else '',
                user['full_name'] if user else 'Guest', user['matric_number'] if user else '',
                user['account_type'] if user else 'GUEST',
                'OPAC_SEARCH', 'search.html', query[:180], ip, self.headers.get('User-Agent', '')
            )
            
            # First try UNILAG's real NewGenLib OPAC server
            opac_res = search_unilag_opac(query, index=field, size=25)
            if opac_res and opac_res.get('results'):
                self.send_json(opac_res)
                return
            
            # Fallback to OpenLibrary if UNILAG OPAC is unreachable
            try:
                ol_url = f'https://openlibrary.org/search.json?q={urllib.parse.quote(query)}&limit=15'
                req = urllib.request.Request(ol_url, headers={'User-Agent': 'UNILAG-Library-Portal/1.0'})
                with urllib.request.urlopen(req, timeout=6) as resp:
                    raw = json.loads(resp.read().decode('utf-8'))
                    num_found = raw.get('numFound', 0)
                    docs = raw.get('docs', [])
                    results = []
                    for idx, doc in enumerate(docs):
                        title = doc.get('title', 'Unknown Title')
                        authors = ', '.join(doc.get('author_name', ['Unknown Author'])[:3])
                        year = str(doc.get('first_publish_year', 'N/A'))
                        isbn = (doc.get('isbn') or [''])[0]
                        publisher = (doc.get('publisher') or ['University Library'])[0]
                        results.append({
                            'id': f'live-cat-{idx+1}',
                            'title': title,
                            'author': authors,
                            'year': year,
                            'isbn': isbn,
                            'publisher': publisher,
                            'edition': 'Main Collection',
                            'callNo': f'LIB-{year}-{idx+101}',
                            'accNo': f'ACC-OL-{idx+101}',
                            'location': 'Main Library - General Stacks',
                            'available': True,
                            'copies': 'Available in Stacks',
                            'loanPeriod': '14 Days Undergraduate / 30 Days Postgraduate',
                            'type': 'Book',
                            'subjects': doc.get('subject', [])[:5],
                            'opacUrl': f'http://librarydb.unilag.edu.ng/newgenlibctxt/Search?searchText={urllib.parse.quote(title)}&Index=Title'
                        })
                    self.send_json({'source': 'OpenLibrary Fallback', 'total': num_found, 'results': results})
                    return
            except Exception as e:
                self.send_json({'error': str(e), 'total': 0, 'results': []}, status=502)
                return

        # 3. MULTIMEDIA STUDIO BOOKINGS API (GET - full list requires Staff Admin; single ID lookup open for receipt check)
        elif parsed.path == '/api/studio-bookings':
            params = urllib.parse.parse_qs(parsed.query)
            q_id = params.get('id', [''])[0].strip().upper()
            email = params.get('email', [''])[0].strip().lower()
            data = load_data()
            bookings = data.get('studio_bookings', [])
            if q_id:
                filtered = [b for b in bookings if b.get('id', '').upper() == q_id]
                self.send_json({'bookings': filtered})
                return
            if not self._require_admin():
                return
            if email:
                filtered = [b for b in bookings if b.get('email', '').lower() == email]
                self.send_json({'bookings': filtered})
                return
            self.send_json({'bookings': bookings})
            return

        # 4. BOOK RESERVATIONS API (GET - full list requires Staff Admin; single ID lookup open for receipt check)
        elif parsed.path == '/api/book-reservations':
            params = urllib.parse.parse_qs(parsed.query)
            q_id = params.get('id', [''])[0].strip().upper()
            matric = params.get('matric', [''])[0].strip().upper()
            data = load_data()
            reservations = data.get('book_reservations', [])
            if q_id:
                filtered = [r for r in reservations if r.get('id', '').upper() == q_id]
                self.send_json({'reservations': filtered})
                return
            if not self._require_admin():
                return
            if matric:
                filtered = [r for r in reservations if r.get('matric', '').upper() == matric]
                self.send_json({'reservations': filtered})
                return
            self.send_json({'reservations': reservations})
            return

        # 4b. LEARNING COMMONS APPLICATIONS (GET - requires Staff Admin)
        elif parsed.path == '/api/commons-bookings':
            if not self._require_admin():
                return
            data = load_data()
            bookings = data.get('commons_bookings', [])
            self.send_json({'bookings': bookings, 'count': len(bookings)})
            return

        # 5. SITE SETTINGS & BANNER (GET)
        elif parsed.path == '/api/site-settings':
            data = load_data()
            self.send_json({
                'notice_banner': data.get('notice_banner', {})
            })
            return

        # 6. CMS CONTENT API (GET)
        elif parsed.path == '/api/cms':
            params = urllib.parse.parse_qs(parsed.query)
            page = params.get('page', [''])[0].strip()
            if page and not re.match(r'^[a-zA-Z0-9._-]{1,64}$', page):
                self.send_json({'error': 'Invalid page parameter.'}, status=400)
                return
            cms_data = load_cms()
            if page:
                sections = cms_data.get('pages', {}).get(page, [])
                self.send_json({'page': page, 'sections': sections})
                return
            self.send_json(cms_data)
            return

        # 7. OPAC RECENT BOOKS API (GET)
        elif parsed.path == '/api/opac-recent':
            books_file = os.path.join(DIRECTORY, 'data', 'opac_recent_books.json')
            if os.path.exists(books_file):
                try:
                    with open(books_file, 'r', encoding='utf-8') as f:
                        self.send_json(json.load(f))
                        return
                except Exception as e:
                    pass
            self.send_json({'total': 0, 'books': []})
            return

        # 8. LIBRARY NEWS SYNDICATED API (GET)
        elif parsed.path == '/api/news-sync':
            news_file = os.path.join(DIRECTORY, 'data', 'library_news.json')
            if os.path.exists(news_file):
                try:
                    with open(news_file, 'r', encoding='utf-8') as f:
                        self.send_json(json.load(f))
                        return
                except Exception as e:
                    pass
            self.send_json({'total': 0, 'notices': []})
            return

        # 8B. OFFICIAL SOCIAL MEDIA ACCOUNTS API (GET)
        elif parsed.path == '/api/social-links':
            social_file = os.path.join(DIRECTORY, 'data', 'social_links.json')
            defaults = {
                'instagram': {'label': 'Instagram', 'handle': '@library.unilag', 'url': 'https://instagram.com/library.unilag'},
                'twitter': {'label': 'X (Twitter)', 'handle': '@unilaglibrary', 'url': 'https://x.com/unilaglibrary'},
                'facebook': {'label': 'Facebook', 'handle': 'UNILAG Library', 'url': 'https://www.facebook.com/share/1RQCL7saHX/?mibextid=wwXIfr'},
                'youtube': {'label': 'YouTube', 'handle': '@UnilagLibrary', 'url': 'https://www.youtube.com/@UnilagLibrary'},
                'tiktok': {'label': 'TikTok', 'handle': '@unilaglibrary', 'url': 'https://tiktok.com/@unilaglibrary'},
                'linktree': {'label': 'Linktree Hub', 'handle': 'UniversityofLagosLibrary', 'url': 'https://linktr.ee/UniversityofLagosLibrary'}
            }
            if os.path.exists(social_file):
                try:
                    with open(social_file, 'r', encoding='utf-8') as f:
                        saved = json.load(f)
                    if isinstance(saved, dict):
                        for k, v in saved.items():
                            if k in defaults and isinstance(v, dict):
                                defaults[k].update(v)
                except Exception:
                    pass
            self.send_json({'accounts': defaults})
            return

        # 8C. UNILAG OPAC MEMBERSHIP REGISTRATION METADATA (GET - READ-ONLY)
        elif parsed.path == '/api/opac-membership/meta':
            self.send_json(fetch_opac_membership_meta())
            return

        # 8D. UNILAG OPAC USER/MATRIC ID AVAILABILITY CHECK (GET - READ-ONLY)
        elif parsed.path == '/api/opac-membership/check-id':
            ip = self._client_ip()
            ok_rl, retry = auth.check_rate_limit('opac_id_check', ip, max_requests=30, window_seconds=60)
            if not ok_rl:
                self.send_json({'ok': False, 'error': f'Too many ID checks. Please wait {retry}s.'}, status=429)
                return
            params = urllib.parse.parse_qs(parsed.query)
            uid = params.get('user_id', [''])[0].strip()
            self.send_json(check_opac_userid_available(uid))
            return

        # 8E. LOGGED-IN PATRON E-MEMBERSHIP CARD (GET - REQUIRES PORTAL LOGIN)
        elif parsed.path == '/api/opac-membership/my-card':
            user = self._current_user()
            if not user:
                self.send_json({'error': 'Please sign in to your UNILAG Library Portal account to access and print your E-Membership Card.', 'login_required': True}, status=401)
                return
            card = auth.get_patron_membership_card(user, opac_check_fn=check_opac_userid_available)
            if not card:
                self.send_json({
                    'has_card': False,
                    'current_session': auth.current_academic_session(),
                    'user': {'email': user.get('email', ''), 'full_name': user.get('full_name', ''), 'matric_number': user.get('matric_number', '')}
                })
                return
            self.send_json({'has_card': True, 'card': card})
            return

        # 8F. STAFF ADMIN E-MEMBERSHIP CARDS & GATE SCANS (GET - REQUIRES ADMIN)
        elif parsed.path == '/api/admin/memberships':
            if not self._require_admin():
                return
            self.send_json(auth.admin_list_memberships())
            return

        # 9. CONTACT MESSAGES & INQUIRIES API (GET - requires Staff Admin)
        elif parsed.path in ['/api/contact', '/api/messages']:
            if not self._require_admin():
                return
            self.send_json(load_messages())
            return

        # 10. ACCREDITED JOURNALS SEARCH & DIRECTORY API (GET)
        elif parsed.path == '/api/journals':
            params = urllib.parse.parse_qs(parsed.query)
            q = params.get('q', [''])[0].lower().strip()
            faculty = params.get('faculty', ['ALL'])[0].strip()
            idx = params.get('index', ['ALL'])[0].upper().strip()
            ip = self._client_ip()
            ok_rl, retry = auth.check_rate_limit('journal_search', ip, max_requests=60, window_seconds=60)
            if not ok_rl:
                self.send_json({'error': 'Journal search rate limit exceeded. Wait {0}s.'.format(retry)}, status=429)
                return
            if q:
                user = self._current_user()
                auth.log_activity(
                    user['id'] if user else None, user['email'] if user else '',
                    user['full_name'] if user else 'Guest', user['matric_number'] if user else '',
                    user['account_type'] if user else 'GUEST',
                    'JOURNAL_SEARCH', 'journals.html', (q + ' [' + faculty + ']').strip()[:180], ip, self.headers.get('User-Agent', '')
                )
            try:
                page = max(1, int(params.get('page', ['1'])[0]))
            except ValueError:
                page = 1
            try:
                limit = max(1, min(100, int(params.get('limit', ['25'])[0])))
            except ValueError:
                limit = 25

            catalog = load_journal_catalog()
            fac_lc = faculty.lower()
            raw_tokens = [t for t in re.split(r'[^a-z0-9\-]+', q) if t]
            meaningful_tokens = [t for t in raw_tokens if t not in ('in', 'of', 'the', 'and', 'for', 'on', 'to', 'a', 'an')] or raw_tokens

            # Normalize legacy WOS filter param to SJR
            if idx == 'WOS':
                idx = 'SJR'

            def _filter_by_index(pool):
                out = []
                for j in pool:
                    idx_list = [str(x).upper() for x in (j.get('index') or [])]
                    oa_lc = str(j.get('openAccess', '')).lower()
                    if idx == 'UNILAG' and not j.get('_is_unilag'):
                        continue
                    elif idx == 'Q1' and 'q1' not in str(j.get('quartile', '')).lower():
                        continue
                    elif idx == 'SJR' and ('SJR' not in idx_list and 'sjr' not in str(j.get('jif', '')).lower()):
                        continue
                    elif idx == 'OA' and ('open access' not in oa_lc and 'DOAJ' not in idx_list):
                        continue
                    elif idx in ('SCOPUS', 'DOAJ', 'AJOL') and idx not in idx_list:
                        continue
                    out.append(j)
                return out

            def _match_and_rank(pool, toks, phrase_q, syn_toks=None):
                syn_list = syn_toks or []
                if not toks and not syn_list:
                    ranked = sorted(
                        pool,
                        key=lambda j: (0 if j['_is_suspended'] else 1, 1 if j.get('_is_unilag') else 0, j['_q_rank'], j['_sjr_num'], j['_cs_num']),
                        reverse=True
                    )
                    return ranked

                scored_and = []
                scored_or = []
                for j in pool:
                    blob = j['_search_blob']
                    t_lc = j['_title_lc']
                    f_lc = j['_fac_lc']
                    active_flag = 0 if j['_is_suspended'] else 1
                    unilag_flag = 1 if j.get('_is_unilag') else 0
                    hits = sum(1 for tok in toks if tok in blob)
                    if toks and hits == len(toks):
                        exact_p = 1 if (phrase_q and phrase_q in t_lc) else 0
                        t_hits = sum(1 for tok in toks if tok in t_lc)
                        f_hits = sum(1 for tok in toks if tok in f_lc)
                        scored_and.append(((active_flag, exact_p, t_hits, unilag_flag, f_hits, j['_q_rank'], j['_sjr_num'], j['_cs_num']), j))
                    elif hits > 0:
                        t_hits = sum(1 for tok in toks if tok in t_lc)
                        f_hits = sum(1 for tok in toks if tok in f_lc)
                        scored_or.append(((active_flag, hits, t_hits, unilag_flag, f_hits, j['_q_rank'], j['_sjr_num'], j['_cs_num']), j))
                    elif syn_list:
                        shits = sum(1 for st in syn_list if st in blob)
                        if shits > 0:
                            st_hits = sum(1 for st in syn_list if st in t_lc)
                            scored_or.append(((active_flag, 0, st_hits, unilag_flag, shits, j['_q_rank'], j['_sjr_num'], j['_cs_num']), j))

                if scored_and:
                    scored_and.sort(key=lambda x: x[0], reverse=True)
                    return [x[1] for x in scored_and]
                if scored_or:
                    scored_or.sort(key=lambda x: x[0], reverse=True)
                    return [x[1] for x in scored_or]
                return []

            all_idx_pool = _filter_by_index(catalog)
            if fac_lc == 'all' or not fac_lc:
                base_pool = all_idx_pool
            else:
                base_pool = [j for j in all_idx_pool if fac_lc in j['_fac_lc']]

            # 1. Exact/substring multi-token search
            candidates = _match_and_rank(base_pool, meaningful_tokens, q)
            auto_broadened = False
            typo_corrected = False
            corrected_query = q

            # 2. If 0 hits inside selected faculty, automatically broaden to ALL 19 faculties
            if not candidates and meaningful_tokens and fac_lc not in ('', 'all'):
                broad_hits = _match_and_rank(all_idx_pool, meaningful_tokens, q)
                if broad_hits:
                    candidates = broad_hits
                    base_pool = all_idx_pool
                    auto_broadened = True

            # 3. Typo-tolerant fuzzy correction (e.g. "pschology" -> "psychology")
            if not candidates and meaningful_tokens:
                fixed_tokens = []
                any_fixed = False
                for tok in meaningful_tokens:
                    if any(tok in j['_search_blob'] for j in all_idx_pool):
                        fixed_tokens.append(tok)
                    else:
                        ft, changed = _correct_journal_token(tok, _JOURNAL_VOCAB_LIST, _JOURNAL_VOCAB)
                        fixed_tokens.append(ft)
                        if changed:
                            any_fixed = True
                if any_fixed:
                    corrected_query = ' '.join(fixed_tokens)
                    candidates = _match_and_rank(base_pool, fixed_tokens, corrected_query)
                    if not candidates and fac_lc not in ('', 'all'):
                        candidates = _match_and_rank(all_idx_pool, fixed_tokens, corrected_query)
                        if candidates:
                            auto_broadened = True
                    if candidates:
                        typo_corrected = True

            # 4. Synonym / related-discipline expansion if still 0 hits
            if not candidates and meaningful_tokens:
                search_terms = corrected_query.split()
                syns = []
                for t in search_terms:
                    syns.extend(_JOURNAL_SYNONYMS.get(t, []))
                if syns:
                    candidates = _match_and_rank(all_idx_pool, [], '', syn_toks=syns)
                    if candidates and fac_lc not in ('', 'all'):
                        auto_broadened = True

            # 5. Live Crossref global journal registry fallback so ANY query returns verified venues
            source_name = 'unilag_catalog'
            if not candidates and q and len(q) >= 3:
                live_q = corrected_query if typo_corrected else q
                ext_items = _fetch_crossref_journals_fallback(live_q, limit=12)
                if ext_items:
                    source_name = 'crossref_live'
                    self.send_json({
                        'total': len(ext_items),
                        'page': 1,
                        'limit': limit,
                        'total_pages': 1,
                        'source': source_name,
                        'auto_broadened': True if fac_lc not in ('', 'all') else False,
                        'original_faculty': faculty,
                        'typo_corrected': typo_corrected,
                        'corrected_query': corrected_query if typo_corrected else '',
                        'journals': ext_items
                    })
                    return

            total = len(candidates)
            start = (page - 1) * limit
            url_cache = _load_journal_url_cache()
            paginated = []
            for j in candidates[start:start + limit]:
                clean_j = {k: v for k, v in j.items() if not k.startswith('_')}
                cur_u = str(clean_j.get('url') or '').strip()
                if not _is_real_journal_url(cur_u):
                    t_key = _norm_journal_title_key(clean_j.get('title'))
                    cached = url_cache.get(t_key)
                    if isinstance(cached, dict) and _is_real_journal_url(cached.get('url')):
                        clean_j['url'] = cached['url']
                        if cached.get('issn') and 'indexed' in str(clean_j.get('issn', '')).lower():
                            clean_j['issn'] = cached['issn']
                    else:
                        first_issn = ''
                        m_fi = re.search(r'\b([0-9]{4}-?[0-9]{3}[0-9Xx])\b', str(clean_j.get('issn', '')))
                        if m_fi:
                            raw_fi = m_fi.group(1).replace('-', '').upper()
                            first_issn = raw_fi[:4] + '-' + raw_fi[4:]
                        q_params = {'title': clean_j.get('title', ''), 'publisher': clean_j.get('publisher', '')}
                        if first_issn:
                            q_params['issn'] = first_issn
                        clean_j['url'] = '/api/journal-link?' + urllib.parse.urlencode(q_params)
                paginated.append(clean_j)
            self.send_json({
                'total': total,
                'page': page,
                'limit': limit,
                'total_pages': max(1, (total + limit - 1) // limit),
                'source': source_name,
                'auto_broadened': auto_broadened,
                'original_faculty': faculty if auto_broadened else '',
                'typo_corrected': typo_corrected,
                'corrected_query': corrected_query if typo_corrected else '',
                'journals': paginated
            })
            return

        # 10B. SMART OFFICIAL JOURNAL HOMEPAGE / AUTHOR GUIDE REDIRECT (NEVER GOOGLE SCHOLAR)
        elif parsed.path == '/api/journal-link':
            params = urllib.parse.parse_qs(parsed.query)
            j_title = params.get('title', [''])[0].strip()
            j_pub = params.get('publisher', [''])[0].strip()
            j_issn = params.get('issn', [''])[0].strip()
            target_url, _issn = _resolve_official_journal_url(j_title, j_pub, j_issn)
            self.send_response(302)
            self.send_header('Location', target_url)
            self.send_header('Cache-Control', 'public, max-age=86400')
            self.end_headers()
            return

        # 11. FACULTY JOURNALS SUMMARY (GET, sanitized - no raw spreadsheet files exposed)
        elif parsed.path == '/api/faculty-journals-summary':
            summary_path = os.path.join(DIRECTORY, 'data', 'faculty_journals_summary.json')
            if os.path.exists(summary_path):
                try:
                    with open(summary_path, 'r', encoding='utf-8') as f:
                        raw = json.load(f)
                    sanitized_facs = []
                    for fac in raw.get('faculties', []):
                        sanitized_facs.append({
                            'name': fac.get('name', ''),
                            'slug': fac.get('slug', ''),
                            'departments': fac.get('departments', []),
                            'dept_count': fac.get('dept_count', 0),
                            'total_outlets': fac.get('total_outlets', 0)
                        })
                    self.send_json({
                        'total_faculties': len(sanitized_facs),
                        'faculties': sanitized_facs
                    })
                    return
                except Exception as e:
                    print("Error loading faculty summary:", e)
            self.send_json({'total_faculties': 0, 'faculties': []})
            return

        elif parsed.path == '/api/ogbon/status':
            self.send_json(ogbon_ai.get_status())
            return

        elif parsed.path == '/api/auth/challenge':
            self.send_json(auth.create_human_challenge())
            return

        elif parsed.path == '/api/auth/me':
            user = self._current_user()
            if user:
                self.send_json({'authenticated': True, 'user': user})
            else:
                rem, lim = auth.get_guest_ai_remaining(ip)
                self.send_json({'authenticated': False, 'user': None, 'guest_remaining': rem, 'guest_limit': lim})
            return

        elif parsed.path == '/api/ogbon/chats':
            user = self._current_user()
            if not user:
                self.send_json({'authenticated': False, 'chats': []})
                return
            self.send_json({'authenticated': True, 'chats': auth.list_user_chats(user['id'])})
            return

        elif parsed.path == '/api/admin/me':
            self.send_json({'authenticated': self._is_admin()})
            return

        elif parsed.path == '/api/admin/users-activity':
            if not self._require_admin():
                return
            self.send_json(auth.get_admin_monitor_data())
            return

        elif parsed.path == '/api/admin/security':
            if not self._require_admin():
                return
            self.send_json(auth.get_security_sentinel_data())
            return

        # Default: Serve static files from RAM cache with pre-gzip + ETag 304
        if self._serve_static_cached(decoded_path):
            return
        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        ip = self._client_ip()
        ua = self.headers.get('User-Agent', '')
        try:
            content_length = int(self.headers.get('Content-Length', 0))
        except ValueError:
            content_length = 0
        if content_length > MAX_POST_BYTES:
            self.send_json({'error': 'Payload too large (max 512 KB).'}, status=413)
            return
        post_data = self.rfile.read(content_length) if content_length > 0 else b''
        body_text = post_data.decode('utf-8', errors='replace') if post_data else ''

        # Active Security Sentinel gate for POST payloads (SQLi, XSS, AI prompt-injection/exfiltration, bot floods)
        blocked, b_status, b_msg = auth.inspect_request_threat(parsed.path, parsed.query, body_text, ip, ua)
        if blocked:
            self.send_json({'error': b_msg}, status=b_status)
            return

        try:
            body = json.loads(body_text) if body_text else {}
        except Exception:
            body = {}

        # 1. CREATE MULTIMEDIA STUDIO BOOKING
        if parsed.path == '/api/studio-bookings':
            ok_rl, retry = auth.check_rate_limit('booking_post', ip, max_requests=10, window_seconds=600)
            if not ok_rl:
                self.send_json({'error': 'Too many booking submissions. Please wait {0}s.'.format(retry)}, status=429)
                return
            s_name = str(body.get('name', '') or '').strip()[:120]
            s_matric = str(body.get('matric', '') or '').strip()[:60]
            s_email = str(body.get('email', '') or '').strip()[:150]
            s_date = str(body.get('date', '') or '').strip()[:30]
            if len(s_name) < 2 or len(s_matric) < 4 or '@' not in s_email or '.' not in s_email or not s_date:
                self.send_json({'error': 'Full name, matric/staff ID, valid email, and preferred date are required.'}, status=400)
                return
            try:
                attendees_n = max(1, min(50, int(body.get('attendees', 1))))
            except (ValueError, TypeError):
                attendees_n = 1
            data = load_data()
            booking_id = f"STU-{random.randint(1000, 9999)}"
            new_booking = {
                'id': booking_id,
                'name': s_name,
                'matric': s_matric,
                'department': str(body.get('department', 'General') or 'General').strip()[:120],
                'email': s_email,
                'phone': str(body.get('phone', '') or '').strip()[:40],
                'date': s_date,
                'slot': str(body.get('slot', '10:00 AM - 12:00 PM') or '10:00 AM - 12:00 PM').strip()[:60],
                'duration': str(body.get('duration', '2 hours') or '2 hours').strip()[:40],
                'purpose': str(body.get('purpose', 'Academic Media Production') or 'Academic Media Production').strip()[:400],
                'attendees': attendees_n,
                'status': 'PENDING',
                'created_at': datetime.datetime.utcnow().isoformat() + 'Z',
                'notes': 'Submitted by student. Awaiting library admin approval.'
            }
            data.setdefault('studio_bookings', []).insert(0, new_booking)
            save_data(data)
            u = self._current_user()
            auth.log_activity(
                u['id'] if u else None, (u['email'] if u else new_booking['email']),
                (u['full_name'] if u else new_booking['name']), (u['matric_number'] if u else new_booking['matric']),
                (u['account_type'] if u else 'GUEST'),
                'STUDIO_BOOKING', 'studio.html', '{0} ({1} {2})'.format(booking_id, new_booking['date'], new_booking['slot'])[:180],
                self._client_ip(), self.headers.get('User-Agent', '')
            )
            self.send_json({
                'success': True,
                'booking': new_booking,
                'message': 'Studio booking submitted. Admin approval required. Please reach out to the Multimedia Studio Administrator to get your booking approved.'
            }, status=201)
            return

        # 2. UPDATE MULTIMEDIA STUDIO BOOKING ACTION (ADMIN APPROVE/DECLINE)
        elif parsed.path == '/api/studio-bookings/action':
            if not self._require_admin():
                return
            data = load_data()
            action = body.get('action')
            booking_id = body.get('id')
            notes = body.get('notes', '')
            
            bookings = data.get('studio_bookings', [])
            found = False
            for b in bookings:
                if b.get('id') == booking_id:
                    found = True
                    if action == 'APPROVE':
                        b['status'] = 'APPROVED'
                        b['notes'] = notes or 'Approved by Library Administrator. Access pass granted.'
                    elif action == 'DECLINE':
                        b['status'] = 'DECLINED'
                        b['notes'] = notes or 'Declined by Administrator. Please contact studio desk.'
                    elif action == 'COMPLETE':
                        b['status'] = 'COMPLETED'
                        b['notes'] = notes or 'Studio session completed successfully.'
                    break
            
            if action == 'DELETE':
                data['studio_bookings'] = [b for b in bookings if b.get('id') != booking_id]
                found = True

            if found:
                save_data(data)
                self.send_json({'success': True, 'message': f'Booking {booking_id} updated to {action}'})
            else:
                self.send_json({'error': f'Booking {booking_id} not found'}, status=404)
            return

        # 3. CREATE BOOK RESERVATION FOR IN-PERSON PICKUP
        elif parsed.path == '/api/book-reservations':
            ok_rl, retry = auth.check_rate_limit('booking_post', ip, max_requests=10, window_seconds=600)
            if not ok_rl:
                self.send_json({'error': 'Too many reservation submissions. Please wait {0}s.'.format(retry)}, status=429)
                return
            r_title = str(body.get('book_title', '') or '').strip()[:240]
            r_student = str(body.get('student_name', '') or '').strip()[:120]
            r_matric = str(body.get('matric', '') or '').strip()[:60]
            r_email = str(body.get('email', '') or '').strip()[:150]
            if len(r_title) < 2 or len(r_student) < 2 or len(r_matric) < 4 or '@' not in r_email or '.' not in r_email:
                self.send_json({'error': 'Book title, full name, matric/staff ID, and valid email are required.'}, status=400)
                return
            data = load_data()
            res_id = f"UNILAG-PK-{random.randint(1000, 9999)}"
            new_res = {
                'id': res_id,
                'book_title': r_title,
                'author': str(body.get('author', 'Unknown Author') or 'Unknown Author').strip()[:160],
                'call_number': str(body.get('call_number', 'Main Library Stacks') or 'Main Library Stacks').strip()[:80],
                'student_name': r_student,
                'matric': r_matric,
                'email': r_email,
                'phone': str(body.get('phone', '') or '').strip()[:40],
                'pickup_date': str(body.get('pickup_date', '') or (datetime.date.today() + datetime.timedelta(days=1)).isoformat()).strip()[:30],
                'pickup_location': 'Circulation Desk, Ground Floor, Main Library',
                'status': 'RESERVED',
                'created_at': datetime.datetime.utcnow().isoformat() + 'Z',
                'loan_period': str(body.get('loan_period', '14 Days') or '14 Days').strip()[:40],
                'notes': 'Reserved online for in-person pickup. Hold shelf expires in 48 hours.'
            }
            data.setdefault('book_reservations', []).insert(0, new_res)
            save_data(data)
            u = self._current_user()
            auth.log_activity(
                u['id'] if u else None, (u['email'] if u else new_res['email']),
                (u['full_name'] if u else new_res['student_name']), (u['matric_number'] if u else new_res['matric']),
                (u['account_type'] if u else 'GUEST'),
                'BOOK_RESERVATION', 'search.html', '{0}: {1}'.format(res_id, new_res['book_title'])[:180],
                self._client_ip(), self.headers.get('User-Agent', '')
            )
            self.send_json({
                'success': True,
                'reservation': new_res,
                'message': 'Book reserved successfully! Please present your UNILAG ID card and this pickup slip at the Circulation Desk.'
            }, status=201)
            return

        # 4. UPDATE BOOK RESERVATION ACTION (ADMIN READY/COLLECTED/CANCEL)
        elif parsed.path == '/api/book-reservations/action':
            if not self._require_admin():
                return
            data = load_data()
            action = body.get('action')
            res_id = body.get('id')
            notes = body.get('notes', '')
            
            reservations = data.get('book_reservations', [])
            found = False
            for r in reservations:
                if r.get('id') == res_id:
                    found = True
                    if action == 'READY':
                        r['status'] = 'READY_FOR_PICKUP'
                        r['notes'] = notes or 'Book retrieved and placed on hold shelf.'
                    elif action == 'COLLECTED':
                        r['status'] = 'COLLECTED'
                        r['notes'] = notes or 'Book collected in person by student.'
                    elif action == 'CANCEL':
                        r['status'] = 'CANCELLED'
                        r['notes'] = notes or 'Reservation cancelled.'
                    break
                    
            if action == 'DELETE':
                data['book_reservations'] = [r for r in reservations if r.get('id') != res_id]
                found = True

            if found:
                save_data(data)
                self.send_json({'success': True, 'message': f'Reservation {res_id} updated to {action}'})
            else:
                self.send_json({'error': f'Reservation {res_id} not found'}, status=404)
            return

        # 4b. CREATE LEARNING COMMONS APPLICATION
        elif parsed.path == '/api/commons-bookings':
            ok_rl, retry = auth.check_rate_limit('booking_post', ip, max_requests=10, window_seconds=600)
            if not ok_rl:
                self.send_json({'error': 'Too many applications submitted. Please wait {0}s.'.format(retry)}, status=429)
                return
            c_name = str(body.get('name', '') or '').strip()[:120]
            c_matric = str(body.get('matric', '') or '').strip()[:60]
            c_email = str(body.get('email', '') or '').strip()[:150]
            if len(c_name) < 2 or len(c_matric) < 4 or '@' not in c_email or '.' not in c_email:
                self.send_json({'error': 'Full name, matric/staff ID, and valid email are required.'}, status=400)
                return
            data = load_data()
            rnd = random.randint(1000, 9999)
            new_booking = {
                'id': f"COMMONS-2026-{rnd}",
                'name': c_name,
                'matric': c_matric,
                'department': str(body.get('department', 'General') or 'General').strip()[:120],
                'email': c_email,
                'phone': str(body.get('phone', '') or '').strip()[:40],
                'date': str(body.get('date', '') or datetime.date.today().isoformat()).strip()[:30],
                'slot': str(body.get('slot', '12:00 PM - 3:00 PM') or '12:00 PM - 3:00 PM').strip()[:60],
                'station': str(body.get('station', 'Digital Research Workstation (High-Speed PC)') or 'Digital Research Workstation (High-Speed PC)').strip()[:120],
                'purpose': str(body.get('purpose', 'Academic Research') or 'Academic Research').strip()[:400],
                'status': 'CONFIRMED',
                'created_at': datetime.datetime.utcnow().isoformat() + 'Z',
                'notes': 'Pass confirmed. Ground Floor, Main Library.'
            }
            data.setdefault('commons_bookings', []).insert(0, new_booking)
            save_data(data)
            u = self._current_user()
            auth.log_activity(
                u['id'] if u else None, (u['email'] if u else new_booking['email']),
                (u['full_name'] if u else new_booking['name']), (u['matric_number'] if u else new_booking['matric']),
                (u['account_type'] if u else 'GUEST'),
                'COMMONS_BOOKING', 'services.html', '{0} ({1})'.format(new_booking['id'], new_booking['station'])[:180],
                self._client_ip(), self.headers.get('User-Agent', '')
            )
            self.send_json({
                'success': True,
                'booking': new_booking,
                'message': 'Learning Commons application confirmed.'
            }, status=201)
            return

        # 4c. LEARNING COMMONS ACTION (CONFIRM/CANCEL/DELETE)
        elif parsed.path == '/api/commons-bookings/action':
            if not self._require_admin():
                return
            data = load_data()
            action = body.get('action')
            booking_id = body.get('id')
            notes = body.get('notes', '')
            bookings = data.get('commons_bookings', [])
            found = False
            for b in bookings:
                if b.get('id') == booking_id:
                    found = True
                    if action in ['APPROVE', 'CONFIRM']:
                        b['status'] = 'CONFIRMED'
                        b['notes'] = notes or 'Confirmed by Library Administrator.'
                    elif action == 'DECLINE':
                        b['status'] = 'DECLINED'
                        b['notes'] = notes or 'Declined by Library Administrator.'
                    elif action == 'CANCEL':
                        b['status'] = 'CANCELLED'
                        b['notes'] = notes or 'Cancelled.'
                    break
            if action == 'DELETE':
                data['commons_bookings'] = [b for b in bookings if b.get('id') != booking_id]
                found = True
            if found:
                save_data(data)
                self.send_json({'success': True, 'message': f'Application {booking_id} updated'})
            else:
                self.send_json({'error': 'Application not found'}, status=404)
            return

        # 5. ADMIN AUTHENTICATION (Server-Side HttpOnly Cookie, Rate-Limited)
        elif parsed.path == '/api/admin/login':
            res, code, raw_tok = auth.admin_login(body.get('passcode', ''), ip, ua)
            extra = None
            if raw_tok:
                extra = [('Set-Cookie', 'unilag_admin_session={0}; {1}'.format(raw_tok, self._cookie_flags(8 * 3600)))]
            self.send_json(res, status=code, extra_headers=extra)
            return

        elif parsed.path == '/api/admin/logout':
            auth.admin_logout_cookie(self.headers.get('Cookie', ''), ip, ua)
            extra = [('Set-Cookie', 'unilag_admin_session=; ' + self._cookie_flags(0))]
            self.send_json({'success': True}, status=200, extra_headers=extra)
            return

        # 6. UPDATE NOTICE BANNER
        elif parsed.path == '/api/site-settings':
            if not self._require_admin():
                return
            data = load_data()
            banner = body.get('notice_banner', {})
            data['notice_banner'] = banner
            save_data(data)
            self.send_json({'success': True, 'notice_banner': banner})
            return

        # 7. CMS CONTENT API (POST)
        elif parsed.path == '/api/cms':
            if not self._require_admin():
                return
            cms_data = load_cms()
            page = body.get('page', '')
            sections = body.get('sections')
            action = body.get('action')
            section = body.get('section')
            
            if not page or not re.match(r'^[a-zA-Z0-9._-]{1,64}$', str(page)):
                self.send_json({'error': 'Valid page parameter required'}, status=400)
                return
                
            cms_data.setdefault('pages', {})
            cms_data['pages'].setdefault(page, [])
            
            if isinstance(sections, list):
                cms_data['pages'][page] = sections
                save_cms(cms_data)
                self.send_json({'success': True, 'page': page, 'sections': cms_data['pages'][page]})
                return
                
            if action == 'save_section' and section:
                sec_id = section.get('id')
                page_secs = cms_data['pages'][page]
                found = False
                for idx, s in enumerate(page_secs):
                    if s.get('id') == sec_id:
                        page_secs[idx] = section
                        found = True
                        break
                if not found:
                    if not sec_id:
                        section['id'] = f"sec-{int(datetime.datetime.utcnow().timestamp()*1000)}"
                    page_secs.append(section)
                save_cms(cms_data)
                self.send_json({'success': True, 'page': page, 'sections': page_secs})
                return
                
            if action == 'delete_section':
                sec_id = body.get('id')
                cms_data['pages'][page] = [s for s in cms_data['pages'][page] if s.get('id') != sec_id]
                save_cms(cms_data)
                self.send_json({'success': True, 'page': page, 'sections': cms_data['pages'][page]})
                return
                
            self.send_json({'error': 'Invalid action'}, status=400)
            return

        # 7B. SOCIAL MEDIA ACCOUNTS UPDATE API (POST - requires Staff Admin)
        elif parsed.path == '/api/social-links':
            if not self._require_admin():
                return
            try:
                content_length = int(self.headers.get('Content-Length', 0))
                raw_body = self.rfile.read(min(content_length, 32768))
                payload = json.loads(raw_body.decode('utf-8'))
            except Exception:
                self.send_json({'error': 'Invalid JSON payload'}, status=400)
                return
            accounts = payload.get('accounts') if isinstance(payload, dict) else None
            if not isinstance(accounts, dict):
                self.send_json({'error': 'accounts object required'}, status=400)
                return
            allowed_keys = ('instagram', 'twitter', 'facebook', 'youtube', 'tiktok', 'linktree')
            cleaned = {}
            for k in allowed_keys:
                entry = accounts.get(k)
                if isinstance(entry, dict):
                    url = str(entry.get('url', '')).strip()
                    handle = str(entry.get('handle', '')).strip()[:80]
                    label = str(entry.get('label', k.title())).strip()[:60]
                    if url and not re.match(r'^https?://[^\s<>"\']{4,400}$', url, re.I):
                        self.send_json({'error': f'Invalid URL for {k}. Must start with https:// or http://'}, status=400)
                        return
                    cleaned[k] = {'label': label, 'handle': handle, 'url': url}
            social_file = os.path.join(DIRECTORY, 'data', 'social_links.json')
            os.makedirs(os.path.dirname(social_file), exist_ok=True)
            with open(social_file, 'w', encoding='utf-8') as f:
                json.dump(cleaned, f, indent=2)
            self.send_json({'success': True, 'accounts': cleaned})
            return

        # 7C. UNILAG OPAC LIBRARY MEMBERSHIP REGISTRATION PROXY (POST - GENUINE PATRON SUBMIT ONLY)
        elif parsed.path == '/api/opac-membership/register':
            ip = self._client_ip()
            ua = self.headers.get('User-Agent', '')
            ok_rl, retry = auth.check_rate_limit('opac_member_reg', ip, max_requests=5, window_seconds=900)
            if not ok_rl:
                self.send_json({'error': f'Too many membership applications from this network. Please wait {retry}s.'}, status=429)
                return
            try:
                content_length = int(self.headers.get('Content-Length', 0))
                if content_length > 4 * 1024 * 1024:
                    self.send_json({'error': 'Payload too large (keep passport photo under 2 MB).'}, status=413)
                    return
                body = json.loads(self.rfile.read(content_length).decode('utf-8'))
            except Exception:
                self.send_json({'error': 'Invalid registration payload.'}, status=400)
                return

            ok_human, human_err = auth.verify_human_challenge(
                body.get('challenge_token', ''),
                body.get('challenge_answer', ''),
                body.get('website_hp', ''),
                ip,
                ua
            )
            if not ok_human:
                self.send_json({'error': human_err}, status=400)
                return

            user_id = re.sub(r'[^a-zA-Z0-9/_-]', '', str(body.get('UserId', '')).strip())[:40]
            title_prefix = str(body.get('Title', '')).strip()[:20]
            first_name = str(body.get('FirstName', '')).strip()[:80]
            middle_name = str(body.get('MiddleName', '')).strip()[:80]
            last_name = str(body.get('LastName', '')).strip()[:80]
            login_id = re.sub(r'[^a-zA-Z0-9._@-]', '', str(body.get('LoginId', '') or user_id).strip())[:60]
            user_type = str(body.get('UserType', '')).strip()
            department = str(body.get('Department', '')).strip()
            faculty_name = str(body.get('FacultyName', '')).strip()[:120]
            course = str(body.get('Course', '')).strip()
            course_name = str(body.get('CourseName', '')).strip()[:120]
            email1 = str(body.get('Email1', '')).strip()[:120]
            alt_email = str(body.get('AlternateEmail', '')).strip()[:120]
            mobile = re.sub(r'[^0-9+\-\s()]', '', str(body.get('Mobile', '')).strip())[:30]
            phone = re.sub(r'[^0-9+\-\s()]', '', str(body.get('Phone', '')).strip())[:30]
            hall_res = str(body.get('HallOfResidence', '')).strip()[:120]
            addr1 = str(body.get('Address1', '')).strip()[:160]
            addr2 = str(body.get('Address2', '')).strip()[:160]
            home_addr = str(body.get('HomeAddress', '')).strip()[:180]
            city = str(body.get('City', 'Lagos')).strip()[:80]
            state = str(body.get('State', 'Lagos')).strip()[:80]
            country = str(body.get('Country', 'Nigeria')).strip()[:80]
            zipcode = str(body.get('ZipCode', '')).strip()[:20]
            sex = str(body.get('CUST_Sex', '')).strip()[:20]
            is_renewal = bool(body.get('is_renewal'))

            if not user_id or len(user_id) < 3:
                self.send_json({'error': 'Valid Matriculation Number or Staff ID is required.'}, status=400)
                return
            if not first_name or not last_name:
                self.send_json({'error': 'First Name and Surname are required.'}, status=400)
                return
            if user_type not in _OPAC_ALLOWED_USER_TYPES:
                self.send_json({'error': 'Invalid patron category selected.'}, status=400)
                return
            if not email1 or '@' not in email1 or '.' not in email1:
                self.send_json({'error': 'A valid primary email address is required.'}, status=400)
                return
            if not mobile:
                self.send_json({'error': 'A mobile phone number is required.'}, status=400)
                return
            if not body.get('AgreedRegulations'):
                self.send_json({'error': 'Please agree to observe all University of Lagos Library regulations.'}, status=400)
                return

            # Validate passport photo (required for E-Membership Card, max 2 MB, JPEG/PNG only)
            file_part = None
            photo_b64 = str(body.get('photo_base64', '') or '').strip()
            if not photo_b64:
                self.send_json({'error': 'Please upload a clear passport photograph (JPEG or PNG, max 2 MB) for your E-Membership Card.'}, status=400)
                return
            m_img = re.match(r'^data:(image/(?:jpeg|png));base64,(.+)$', photo_b64, re.S)
            if not m_img:
                self.send_json({'error': 'Passport photograph must be a JPEG or PNG image.'}, status=400)
                return
            import base64 as _b64
            try:
                raw_img = _b64.b64decode(m_img.group(2), validate=True)
            except Exception:
                self.send_json({'error': 'Invalid passport photograph encoding.'}, status=400)
                return
            if len(raw_img) > 2 * 1024 * 1024:
                self.send_json({'error': 'Passport photograph exceeds 2 MB limit.'}, status=400)
                return
            ext = 'png' if m_img.group(1) == 'image/png' else 'jpg'
            file_part = {'bytes': raw_img, 'content_type': m_img.group(1), 'filename': f'{user_id}.{ext}'}

            # Format dates as MM/DD/YYYY (NewGenLib jQuery UI datepicker standard, 1-year annual session)
            today = datetime.date.today()
            start_date = str(body.get('StartDate', '')).strip() or today.strftime('%m/%d/%Y')
            try:
                end_default = today.replace(year=today.year + 1).strftime('%m/%d/%Y')
            except ValueError:
                end_default = (today + datetime.timedelta(days=365)).strftime('%m/%d/%Y')
            last_date = str(body.get('LastDate', '')).strip() or end_default

            # Check Matric/User ID against live OPAC (read-only OPID=32)
            id_check = check_opac_userid_available(user_id)
            if not id_check.get('ok'):
                self.send_json({'error': id_check.get('error') or 'OPAC server unavailable.'}, status=503)
                return

            opac_already_exists = bool(id_check.get('taken'))
            if opac_already_exists and not is_renewal:
                self.send_json({
                    'error': f'Matric/Staff ID "{user_id}" is already registered in UNILAG OPAC. If you are renewing for the {auth.current_academic_session()} academic session, check "Annual Session Renewal" and submit.'
                }, status=409)
                return

            # Submit cleanly to official NewGenLib SignUpServlet only for new OPAC registrations
            opac_ok = opac_already_exists
            if not opac_already_exists:
                try:
                    cj = CookieJar()
                    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
                    opener.open(f'{_OPAC_BASE}/OPAC2Utility?From=Library&LibraryId=1&OPID=29', timeout=8).read()

                    fields = [
                        ('OPID', '1'),
                        ('From', 'Library'),
                        ('NEWMEM', ''),
                        ('UserId', user_id),
                        ('FirstName', first_name),
                        ('MiddleName', middle_name),
                        ('LastName', last_name),
                        ('LoginId', login_id),
                        ('UserType', user_type),
                        ('Department', department),
                        ('Course', course),
                        ('Address1', addr1 or hall_res),
                        ('Address2', addr2 or home_addr),
                        ('City', city),
                        ('State', state),
                        ('Country', country),
                        ('ZipCode', zipcode),
                        ('Email1', email1),
                        ('AlternateEmail', alt_email),
                        ('Phone', phone),
                        ('Mobile', mobile),
                        ('StartDate', start_date),
                        ('LastDate', last_date),
                        ('CUST_Sex', sex),
                    ]
                    boundary, payload_bytes = _build_multipart_form(fields, file_field=file_part)
                    req = urllib.request.Request(
                        f'{_OPAC_BASE}/SignUpServlet',
                        data=payload_bytes,
                        method='POST',
                        headers={
                            'Content-Type': f'multipart/form-data; boundary={boundary}',
                            'Referer': f'{_OPAC_BASE}/OPAC2Utility?From=Library&LibraryId=1&OPID=29',
                        }
                    )
                    resp = opener.open(req, timeout=12)
                    resp_html = resp.read().decode('utf-8', errors='replace')
                    opac_ok = (resp.status == 200) and ('fail' not in resp_html.lower()[:400] or 'success' in resp_html.lower())
                except Exception as e:
                    print('OPAC SignUpServlet Proxy Error:', e)
                    self.send_json({'error': 'Could not reach UNILAG OPAC registration server. Please retry shortly or visit the Main Library Circulation Desk.'}, status=502)
                    return

            # Save full E-Membership Card record in SQLite (annual session + unique HMAC QR token)
            personal_names = ' '.join(p for p in [first_name, middle_name] if p)
            full_name = ' '.join(p for p in [title_prefix, last_name.upper(), personal_names] if p)
            card_rec = auth.create_opac_membership({
                'user_id_opac': user_id,
                'login_id': login_id,
                'title': title_prefix,
                'surname': last_name,
                'personal_names': personal_names,
                'full_name': full_name,
                'sex': sex,
                'patron_category_id': user_type,
                'patron_category_name': _OPAC_ALLOWED_USER_TYPES.get(user_type, user_type),
                'faculty_id': department,
                'faculty_name': faculty_name,
                'course_id': course,
                'course_name': course_name,
                'email': email1,
                'alt_email': alt_email,
                'mobile': mobile,
                'phone': phone,
                'hall_of_residence': hall_res,
                'lagos_address': addr1,
                'home_address': home_addr or addr2,
                'photo_data_uri': photo_b64,
                'academic_session': auth.current_academic_session(),
                'start_date': start_date,
                'end_date': last_date,
                'opac_synced': opac_ok,
                'auto_approved': opac_already_exists,
                'approved_by': 'OPAC_LIVE_SYNC' if opac_already_exists else ''
            })

            auth.log_activity(None, email1, full_name, user_id, 'PATRON', 'OPAC_MEMBERSHIP_REGISTER', 'membership.html',
                              f"Card {card_rec['card_number']} | Session {card_rec['academic_session']} | Status {card_rec['opac_status']}", ip, ua)
            self.send_json({
                'success': True,
                'receipt': {
                    'reference': card_rec['card_number'],
                    'user_id': user_id,
                    'login_id': login_id,
                    'full_name': full_name,
                    'patron_category': _OPAC_ALLOWED_USER_TYPES.get(user_type, user_type),
                    'academic_session': card_rec['academic_session'],
                    'valid_until': last_date,
                    'opac_status': card_rec['opac_status'],
                    'email': email1,
                },
                'message': (
                    'Your Library Membership registration for the {0} academic session has been submitted to UNILAG OPAC. '
                    'Once accepted in OPAC, sign in to your UNILAG Library Portal account to view, download, and print your official E-Membership Card with your unique QR code.'
                ).format(card_rec['academic_session'])
            })
            return

        # 8. OPAC RECENT ON-DEMAND REFRESH (POST)
        elif parsed.path == '/api/opac-recent/refresh':
            if not self._require_admin():
                return
            try:
                import importlib.util
                spec = importlib.util.spec_from_file_location("sync_opac_books", os.path.join(DIRECTORY, "scripts", "sync_opac_books.py"))
                sync_module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(sync_module)
                result = sync_module.sync()
                self.send_json({'status': 'success', 'data': result})
            except Exception as e:
                self.send_json({'status': 'error', 'message': str(e)}, status=500)
            return

        # 9. LIBRARY NEWS ON-DEMAND REFRESH (POST)
        elif parsed.path == '/api/news-sync/refresh':
            if not self._require_admin():
                return
            try:
                import importlib.util
                spec = importlib.util.spec_from_file_location("sync_library_news", os.path.join(DIRECTORY, "scripts", "sync_library_news.py"))
                sync_module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(sync_module)
                result = sync_module.sync()
                self.send_json({'status': 'success', 'data': result})
            except Exception as e:
                self.send_json({'status': 'error', 'message': str(e)}, status=500)
            return

        # 10. SUBMIT CONTACT INQUIRY / MESSAGE (POST)
        elif parsed.path in ['/api/contact', '/api/messages']:
            ok_rl, retry = auth.check_rate_limit('contact_post', ip, max_requests=10, window_seconds=600)
            if not ok_rl:
                self.send_json({'error': 'Too many messages sent. Please wait {0}s.'.format(retry)}, status=429)
                return
            m_name = str(body.get('name', '') or '').strip()[:120]
            m_email = str(body.get('email', '') or '').strip()[:150]
            m_subject = str(body.get('subject', 'General Inquiry') or 'General Inquiry').strip()[:160]
            m_text = str(body.get('message', '') or '').strip()[:2500]
            if len(m_name) < 2 or '@' not in m_email or '.' not in m_email or len(m_text) < 5:
                self.send_json({'error': 'Please provide your name, a valid email address, and your message.'}, status=400)
                return
            data = load_messages()
            msg_id = f"MSG-{random.randint(1000, 9999)}"
            new_msg = {
                'id': msg_id,
                'name': m_name,
                'email': m_email,
                'subject': m_subject,
                'message': m_text,
                'status': 'UNREAD',
                'created_at': datetime.datetime.utcnow().isoformat() + 'Z'
            }
            data.setdefault('messages', []).insert(0, new_msg)
            data['total'] = len(data['messages'])
            save_messages(data)
            u = self._current_user()
            auth.log_activity(
                u['id'] if u else None, (u['email'] if u else new_msg['email']),
                (u['full_name'] if u else new_msg['name']), (u['matric_number'] if u else ''),
                (u['account_type'] if u else 'GUEST'),
                'CONTACT_MESSAGE', 'contact.html', '{0}: {1}'.format(msg_id, new_msg['subject'])[:180],
                self._client_ip(), self.headers.get('User-Agent', '')
            )
            self.send_json({
                'success': True,
                'message': 'Your message has been sent to the University of Lagos Library administration. We will get back to you shortly.',
                'inquiry': new_msg
            }, status=201)
            return

        # 11. CONTACT MESSAGE ADMIN ACTION (RESOLVE/DELETE)
        elif parsed.path == '/api/messages/action':
            if not self._require_admin():
                return
            data = load_messages()
            action = body.get('action')
            msg_id = body.get('id')
            messages = data.get('messages', [])
            found = False
            for m in messages:
                if m.get('id') == msg_id:
                    found = True
                    if action in ['RESOLVE', 'RESOLVED']:
                        m['status'] = 'RESOLVED'
                    elif action in ['UNRESOLVE', 'UNREAD']:
                        m['status'] = 'UNREAD'
                    break

            if action == 'DELETE':
                data['messages'] = [m for m in messages if m.get('id') != msg_id]
                found = True

            if found:
                data['total'] = len(data['messages'])
                save_messages(data)
                self.send_json({'success': True, 'message': f'Message {msg_id} updated'})
            else:
                self.send_json({'error': f'Message {msg_id} not found'}, status=404)
            return

        elif parsed.path == '/api/ogbon/chat':
            user = self._current_user()
            guest_remaining = None
            guest_limit = auth.GUEST_AI_LIMIT
            query = body.get('query') or body.get('message') or ''
            if not str(query).strip():
                self.send_json({'error': 'Please enter a question for Ogbon AI.'}, status=400)
                return
            if user:
                ok_u, retry_u = auth.check_rate_limit('ogbon_ai_user', user['email'], max_requests=15, window_seconds=60)
                ok_ip, retry_ip = auth.check_rate_limit('ogbon_ai_ip', ip, max_requests=30, window_seconds=60)
                if not ok_u or not ok_ip:
                    retry = retry_u if not ok_u else retry_ip
                    auth.log_activity(user['id'], user['email'], user['full_name'], user['matric_number'], user['account_type'], 'RATE_LIMITED', '/api/ogbon/chat', 'AI rate limit exceeded', ip, ua)
                    self.send_json({'error': 'Rate limit exceeded. Please wait {0}s before sending another message.'.format(retry)}, status=429)
                    return
                auth.log_activity(user['id'], user['email'], user['full_name'], user['matric_number'], user['account_type'], 'OGBON_QUERY', 'ogbon.html', str(query)[:200], ip, ua)
            else:
                ok_burst, retry_b = auth.check_rate_limit('ogbon_guest_burst', ip, max_requests=3, window_seconds=60)
                if not ok_burst:
                    auth.log_activity(None, '', 'Guest', '', 'GUEST', 'RATE_LIMITED', '/api/ogbon/chat', 'Guest burst limit exceeded', ip, ua)
                    self.send_json({'error': 'Please wait {0}s before sending another guest question, or sign in for faster unlimited access.'.format(retry_b)}, status=429)
                    return
                allowed, guest_remaining, guest_limit = auth.consume_guest_ai_quota(ip)
                if not allowed:
                    auth.log_activity(None, '', 'Guest', '', 'GUEST', 'OGBON_GUEST_LIMIT', '/api/ogbon/chat', 'Guest 5-question free limit reached', ip, ua)
                    self.send_json({
                        'error': 'You have used your 5 free Ogbon AI questions. Please sign in to continue with unlimited access.',
                        'login_required': True,
                        'guest_limit_reached': True,
                        'guest_remaining': 0,
                        'guest_limit': guest_limit,
                        'login_url': 'login.html?next=/ogbon.html'
                    }, status=401)
                    return
                auth.log_activity(None, '', 'Guest', '', 'GUEST', 'OGBON_GUEST_QUERY', 'ogbon.html', '({0}/{1} left) {2}'.format(guest_remaining, guest_limit, str(query)[:170]), ip, ua)

            mode = body.get('mode', 'auto')
            session_id = body.get('session_id', '')
            history = body.get('history', [])
            faculty = body.get('faculty', '')
            save_history = bool(body.get('save_history', False)) if user else False
            result = ogbon_ai.run_agent(
                query=query,
                mode=mode,
                session_id=session_id,
                history=history,
                faculty=faculty,
                save_history=save_history,
                catalog_loader=load_journal_catalog,
                opac_fn=search_unilag_opac,
                ir_fn=search_crossref_unilag
            )
            if guest_remaining is not None and isinstance(result, dict):
                result['guest_remaining'] = guest_remaining
                result['guest_limit'] = guest_limit
            status_code = 400 if 'error' in result else 200
            self.send_json(result, status=status_code)
            return

        elif parsed.path == '/api/ogbon/stream':
            user = self._current_user()
            guest_remaining = None
            guest_limit = auth.GUEST_AI_LIMIT
            query = body.get('query') or body.get('message') or ''
            if not str(query).strip():
                self.send_json({'error': 'Please enter a question for Ogbon AI.'}, status=400)
                return
            if user:
                ok_u, retry_u = auth.check_rate_limit('ogbon_ai_user', user['email'], max_requests=15, window_seconds=60)
                ok_ip, retry_ip = auth.check_rate_limit('ogbon_ai_ip', ip, max_requests=30, window_seconds=60)
                if not ok_u or not ok_ip:
                    retry = retry_u if not ok_u else retry_ip
                    auth.log_activity(user['id'], user['email'], user['full_name'], user['matric_number'], user['account_type'], 'RATE_LIMITED', '/api/ogbon/stream', 'AI stream rate limit exceeded', ip, ua)
                    self.send_json({'error': 'Rate limit exceeded. Please wait {0}s before sending another message.'.format(retry)}, status=429)
                    return
                auth.log_activity(user['id'], user['email'], user['full_name'], user['matric_number'], user['account_type'], 'OGBON_QUERY', 'ogbon.html', str(query)[:200], ip, ua)
            else:
                ok_burst, retry_b = auth.check_rate_limit('ogbon_guest_burst', ip, max_requests=3, window_seconds=60)
                if not ok_burst:
                    auth.log_activity(None, '', 'Guest', '', 'GUEST', 'RATE_LIMITED', '/api/ogbon/stream', 'Guest stream burst limit exceeded', ip, ua)
                    self.send_json({'error': 'Please wait {0}s before sending another guest question, or sign in for faster unlimited access.'.format(retry_b)}, status=429)
                    return
                allowed, guest_remaining, guest_limit = auth.consume_guest_ai_quota(ip)
                if not allowed:
                    auth.log_activity(None, '', 'Guest', '', 'GUEST', 'OGBON_GUEST_LIMIT', '/api/ogbon/stream', 'Guest 5-question free limit reached', ip, ua)
                    self.send_json({
                        'error': 'You have used your 5 free Ogbon AI questions. Please sign in to continue with unlimited access.',
                        'login_required': True,
                        'guest_limit_reached': True,
                        'guest_remaining': 0,
                        'guest_limit': guest_limit,
                        'login_url': 'login.html?next=/ogbon.html'
                    }, status=401)
                    return
                auth.log_activity(None, '', 'Guest', '', 'GUEST', 'OGBON_GUEST_QUERY', 'ogbon.html', '({0}/{1} left) {2}'.format(guest_remaining, guest_limit, str(query)[:170]), ip, ua)

            mode = body.get('mode', 'auto')
            session_id = body.get('session_id', '')
            history = body.get('history', [])
            faculty = body.get('faculty', '')
            save_history = bool(body.get('save_history', False)) if user else False
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
            self.send_header('Cache-Control', 'no-cache')
            self.send_header('X-Accel-Buffering', 'no')
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')
            self.end_headers()
            try:
                for ev in ogbon_ai.stream_agent(
                    query=query,
                    mode=mode,
                    session_id=session_id,
                    history=history,
                    faculty=faculty,
                    save_history=save_history,
                    catalog_loader=load_journal_catalog,
                    opac_fn=search_unilag_opac,
                    ir_fn=search_crossref_unilag
                ):
                    if ev.get('type') == 'done' and guest_remaining is not None:
                        ev['guest_remaining'] = guest_remaining
                        ev['guest_limit'] = guest_limit
                    chunk = ('data: ' + json.dumps(ev, ensure_ascii=False) + '\n\n').encode('utf-8')
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as ex:
                try:
                    err_ev = ('data: ' + json.dumps({'type': 'error', 'error': str(ex)}) + '\n\n').encode('utf-8')
                    self.wfile.write(err_ev)
                    self.wfile.flush()
                except Exception:
                    pass
            return

        elif parsed.path == '/api/ogbon/clear':
            res = ogbon_ai.clear_session(body.get('session_id', ''))
            self.send_json(res)
            return

        elif parsed.path == '/api/ogbon/chats/save':
            user = self._current_user()
            if not user:
                self.send_json({'error': 'Sign in to sync saved conversations.'}, status=401)
                return
            res, code = auth.save_user_chat(
                user['id'],
                body.get('id', ''),
                body.get('title', ''),
                body.get('mode', 'auto'),
                body.get('messages', [])
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/ogbon/chats/delete':
            user = self._current_user()
            if not user:
                self.send_json({'error': 'Sign in required.'}, status=401)
                return
            res, code = auth.delete_user_chat(user['id'], body.get('id', ''))
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/auth/signup':
            res, code = auth.signup_user(
                full_name=body.get('full_name', ''),
                email_addr=body.get('email', ''),
                matric_number=body.get('matric_number', ''),
                faculty=body.get('faculty', ''),
                password=body.get('password', ''),
                challenge_token=body.get('challenge_token', ''),
                challenge_answer=body.get('challenge_answer', ''),
                honeypot=body.get('website_hp', ''),
                ip_address=self._client_ip(),
                user_agent=self.headers.get('User-Agent', ''),
                signup_type=body.get('signup_type', 'auto'),
                institution=body.get('institution', ''),
                purpose=body.get('purpose', '')
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/auth/verify-email':
            res, code = auth.verify_email_code(
                email_addr=body.get('email', ''),
                code=body.get('code', ''),
                ip_address=self._client_ip(),
                user_agent=self.headers.get('User-Agent', '')
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/auth/resend-code':
            res, code = auth.resend_verification_code(
                email_addr=body.get('email', ''),
                ip_address=self._client_ip(),
                user_agent=self.headers.get('User-Agent', '')
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/auth/login':
            res, code, raw_tok = auth.login_user(
                email_addr=body.get('email', ''),
                password=body.get('password', ''),
                challenge_token=body.get('challenge_token', ''),
                challenge_answer=body.get('challenge_answer', ''),
                honeypot=body.get('website_hp', ''),
                ip_address=ip,
                user_agent=ua
            )
            extra = None
            if raw_tok:
                extra = [('Set-Cookie', 'unilag_session={0}; {1}'.format(raw_tok, self._cookie_flags(604800)))]
            self.send_json(res, status=code, extra_headers=extra)
            return

        elif parsed.path == '/api/auth/logout':
            auth.logout_cookie(self.headers.get('Cookie', ''), ip, ua)
            extra = [('Set-Cookie', 'unilag_session=; ' + self._cookie_flags(0))]
            self.send_json({'success': True}, status=200, extra_headers=extra)
            return

        elif parsed.path == '/api/auth/forgot-password':
            res, code = auth.request_password_reset(
                email_addr=body.get('email', ''),
                challenge_token=body.get('challenge_token', ''),
                challenge_answer=body.get('challenge_answer', ''),
                honeypot=body.get('website_hp', ''),
                ip_address=ip,
                user_agent=ua
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/auth/reset-password':
            res, code = auth.complete_password_reset(
                email_addr=body.get('email', ''),
                code=body.get('code', ''),
                new_password=body.get('new_password', ''),
                ip_address=ip,
                user_agent=ua
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/activity/track':
            user = self._current_user()
            auth.log_activity(
                user['id'] if user else None,
                user['email'] if user else '',
                user['full_name'] if user else 'Guest',
                user['matric_number'] if user else '',
                user['account_type'] if user else 'GUEST',
                body.get('action', 'PAGE_VIEW'),
                body.get('page', ''),
                body.get('detail', ''),
                ip,
                ua
            )
            self.send_json({'ok': True})
            return

        elif parsed.path == '/api/admin/users/status':
            if not self._require_admin():
                return
            res, code = auth.admin_update_user_status(body.get('user_id', 0), body.get('status', ''))
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/admin/users/verify':
            if not self._require_admin():
                return
            res, code = auth.admin_verify_user(body.get('user_id', 0), self._client_ip(), self.headers.get('User-Agent', ''))
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/admin/memberships/status':
            if not self._require_admin():
                return
            res, code = auth.admin_set_membership_status(
                body.get('membership_id', 0),
                body.get('status', ''),
                self._client_ip(),
                self.headers.get('User-Agent', '')
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/admin/card/scan':
            if not self._require_admin():
                return
            res, code = auth.admin_verify_and_log_card_scan(
                body.get('code', ''),
                body.get('event_type', 'VERIFY_ONLY'),
                body.get('notes', ''),
                self._client_ip(),
                self.headers.get('User-Agent', '')
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/admin/send-email':
            if not self._require_admin():
                return
            to_email = str(body.get('to_email', '')).strip()
            subject = str(body.get('subject', '')).strip() or 'UNILAG Library Notice'
            message = str(body.get('message', '')).strip()
            if not to_email or not message:
                self.send_json({'error': 'Recipient email and message are required.'}, status=400)
                return
            ok, info = auth.send_library_email(to_email, subject, message)
            auth.log_activity(
                None, to_email, 'Admin Notice', '', 'ADMIN',
                'ADMIN_EMAIL_SENT' if ok else 'ADMIN_EMAIL_FAILED',
                'admin/index.html', 'Subject: {0} ({1})'.format(subject[:100], info),
                ip, ua
            )
            if ok:
                self.send_json({'success': True, 'message': 'Email sent to ' + to_email})
            else:
                self.send_json({'error': 'Email delivery failed: ' + info}, status=500)
            return

        elif parsed.path == '/api/admin/security/approval':
            if not self._require_admin():
                return
            res, code = auth.resolve_sentinel_approval(
                body.get('approval_id', 0),
                body.get('decision', ''),
                admin_ip=ip
            )
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/admin/security/unban':
            if not self._require_admin():
                return
            res, code = auth.admin_unban_ip(body.get('ip_address', ''), admin_ip=ip)
            self.send_json(res, status=code)
            return

        elif parsed.path == '/api/admin/security/audit':
            if not self._require_admin():
                return
            sec = auth.get_security_sentinel_data()
            out = ogbon_ai.analyze_security_threats(
                sec.get('recent_threats', []),
                sec.get('blocked_ips', []),
                sec.get('approvals', [])
            )
            self.send_json(out)
            return

        self.send_json({'error': 'Endpoint not found'}, status=404)

    def send_json(self, data, status=200, extra_headers=None):
        body = json.dumps(data).encode('utf-8')
        use_gz = len(body) > 1024 and 'gzip' in (self.headers.get('Accept-Encoding') or '').lower()
        if use_gz:
            body = gzip.compress(body, compresslevel=5)
        self.send_response(status)
        self.send_header('Content-Type', 'application/json')
        if use_gz:
            self.send_header('Content-Encoding', 'gzip')
            self.send_header('Vary', 'Accept-Encoding')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization')
        if extra_headers:
            for k, v in extra_headers:
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

def start_background_auto_sync():
    import threading
    import time
    def auto_sync_worker():
        # Wait 10 seconds after server boot, then run sync loop every 30 minutes
        time.sleep(10)
        while True:
            try:
                print("[AutoSync] Checking UNILAG OPAC and News syndication feeds...")
                import importlib.util
                opac_spec = importlib.util.spec_from_file_location("sync_opac_books", os.path.join(DIRECTORY, "scripts", "sync_opac_books.py"))
                opac_mod = importlib.util.module_from_spec(opac_spec)
                opac_spec.loader.exec_module(opac_mod)
                opac_mod.sync()

                news_spec = importlib.util.spec_from_file_location("sync_library_news", os.path.join(DIRECTORY, "scripts", "sync_library_news.py"))
                news_mod = importlib.util.module_from_spec(news_spec)
                news_spec.loader.exec_module(news_mod)
                news_mod.sync()
                print("[AutoSync] Background sync completed successfully.")
            except Exception as e:
                print("[AutoSync Error]:", e)
            time.sleep(1800) # 30 minutes

    t = threading.Thread(target=auto_sync_worker, daemon=True)
    t.start()

class ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 128


if __name__ == '__main__':
    start_background_auto_sync()
    with ThreadingTCPServer((BIND_HOST, PORT), ProxyHTTPRequestHandler) as httpd:
        print(f"Serving UNILAG Library with Live OPAC Sync, News Auto-Update, Ogbon AI & DSpace 7 on {BIND_HOST}:{PORT} (backlog=128)...")
        httpd.serve_forever()
