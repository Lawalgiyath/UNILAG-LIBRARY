// Vercel Serverless Function: Accredited Journals Search & Directory API
import fs from 'fs';
import path from 'path';

let cachedCatalog = null;
let cachedVocab = null;

function normalizeIndexes(rawIdx, jifVal) {
  const seen = new Set();
  const out = [];
  const hasSjr = String(jifVal || '').toLowerCase().includes('sjr');
  for (const x of (Array.isArray(rawIdx) ? rawIdx : [])) {
    let tok = String(x || '').trim();
    if (!tok) continue;
    if (tok.toUpperCase() === 'WOS') tok = 'SJR';
    const k = tok.toUpperCase();
    if (!seen.has(k)) {
      seen.add(k);
      out.push(tok);
    }
  }
  if (hasSjr && !seen.has('SJR')) out.push('SJR');
  return out;
}

function editDistance(a, b) {
  if (Math.abs(a.length - b.length) > 2) return 99;
  const dp = Array.from({ length: a.length + 1 }, () => new Array(b.length + 1).fill(0));
  for (let i = 0; i <= a.length; i++) dp[i][0] = i;
  for (let j = 0; j <= b.length; j++) dp[0][j] = j;
  for (let i = 1; i <= a.length; i++) {
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      dp[i][j] = Math.min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost);
    }
  }
  return dp[a.length][b.length];
}

function getCatalog() {
  if (cachedCatalog) return { catalog: cachedCatalog, vocab: cachedVocab };
  try {
    const p = path.join(process.cwd(), 'data', 'accredited_journals_catalog.json');
    if (fs.existsSync(p)) {
      const raw = JSON.parse(fs.readFileSync(p, 'utf8'));
      const vocab = new Set();
      cachedCatalog = raw.map(j => {
        const idx = normalizeIndexes(j.index, j.jif);
        const qUp = String(j.quartile || '').toUpperCase();
        const isSusp = qUp.includes('INACTIVE') || qUp.includes('SUSPENDED');
        const qRank = qUp.includes('Q1') ? 5 : qUp.includes('Q2') ? 4 : qUp.includes('Q3') ? 3 : qUp.includes('Q4') ? 2 : isSusp ? 0 : 1;
        const csNum = parseFloat(String(j.citescore || '')) || 0;
        const blob = [j.title, j.issn, j.publisher, j.faculty, j.discipline, j.scope, j.quartile, idx.join(' ')].join(' ').toLowerCase();
        for (const w of blob.match(/[a-z]{4,}/g) || []) vocab.add(w);
        return {
          ...j,
          index: idx,
          _blob: blob,
          _titleLc: String(j.title || '').toLowerCase(),
          _facLc: `${j.faculty || ''} ${j.discipline || ''}`.toLowerCase(),
          _isSusp: isSusp,
          _qRank: qRank,
          _csNum: csNum
        };
      });
      cachedVocab = Array.from(vocab);
      return { catalog: cachedCatalog, vocab: cachedVocab };
    }
  } catch (e) {
    console.error('Error reading journals catalog:', e);
  }
  return { catalog: [], vocab: [] };
}

function correctToken(tok, vocab) {
  if (!tok || tok.length < 4 || /^\d+$/.test(tok) || vocab.includes(tok)) return { tok, fixed: false };
  const maxD = tok.length >= 7 ? 2 : 1;
  let best = null;
  let bestD = 99;
  for (const w of vocab) {
    if (w[0] !== tok[0]) continue;
    const d = editDistance(tok, w);
    if (d <= maxD && d < bestD) {
      bestD = d;
      best = w;
    }
  }
  return best ? { tok: best, fixed: true } : { tok, fixed: false };
}

export default async function handler(req, res) {
  res.setHeader('Access-Control-Allow-Origin', '*');
  res.setHeader('Access-Control-Allow-Methods', 'GET, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type');

  if (req.method === 'OPTIONS') {
    return res.status(200).end();
  }

  const { catalog, vocab } = getCatalog();
  const q = String(req.query.q || '').toLowerCase().trim();
  const faculty = String(req.query.faculty || 'ALL').trim();
  let index = String(req.query.index || 'ALL').toUpperCase().trim();
  if (index === 'WOS') index = 'SJR';
  const page = Math.max(1, parseInt(req.query.page || '1', 10) || 1);
  const limit = Math.min(100, Math.max(1, parseInt(req.query.limit || '20', 10) || 20));
  const tokens = q.split(/[^a-z0-9\-]+/).filter(Boolean);
  const facLc = faculty.toLowerCase();

  const idxPool = catalog.filter(j => {
    const idxUp = (j.index || []).map(x => x.toUpperCase());
    const oaLc = String(j.openAccess || '').toLowerCase();
    if (index === 'UNILAG') return true;
    if (index === 'SJR') return idxUp.includes('SJR') || String(j.jif || '').toLowerCase().includes('sjr');
    if (index === 'OA' || index === 'DOAJ') return oaLc.includes('open access') || idxUp.includes('DOAJ');
    if (index === 'SCOPUS') return idxUp.includes('SCOPUS');
    if (index === 'AJOL') return idxUp.includes('AJOL');
    return true;
  });

  const runMatch = (pool, toks, phrase) => {
    if (!toks.length) {
      return [...pool].sort((a, b) => (a._isSusp - b._isSusp) || (b._qRank - a._qRank) || (b._csNum - a._csNum));
    }
    const andHits = [];
    const orHits = [];
    for (const j of pool) {
      const hits = toks.filter(t => j._blob.includes(t)).length;
      if (hits === toks.length) andHits.push(j);
      else if (hits > 0) orHits.push({ j, hits });
    }
    const rankFn = (a, b) => {
      const aAct = a._isSusp ? 0 : 1, bAct = b._isSusp ? 0 : 1;
      if (aAct !== bAct) return bAct - aAct;
      const aP = phrase && a._titleLc.includes(phrase) ? 1 : 0;
      const bP = phrase && b._titleLc.includes(phrase) ? 1 : 0;
      if (aP !== bP) return bP - aP;
      const aT = toks.filter(t => a._titleLc.includes(t)).length;
      const bT = toks.filter(t => b._titleLc.includes(t)).length;
      if (aT !== bT) return bT - aT;
      if (a._qRank !== b._qRank) return b._qRank - a._qRank;
      return b._csNum - a._csNum;
    };
    if (andHits.length) return andHits.sort(rankFn);
    if (orHits.length) return orHits.sort((a, b) => (b.hits - a.hits) || rankFn(a.j, b.j)).map(x => x.j);
    return [];
  };

  let basePool = (facLc === 'all' || !facLc) ? idxPool : idxPool.filter(j => j._facLc.includes(facLc));
  let filtered = runMatch(basePool, tokens, q);
  let autoBroadened = false;
  let typoCorrected = false;
  let correctedQuery = q;

  if (!filtered.length && tokens.length && facLc !== 'all' && facLc) {
    const broad = runMatch(idxPool, tokens, q);
    if (broad.length) {
      filtered = broad;
      basePool = idxPool;
      autoBroadened = true;
    }
  }

  if (!filtered.length && tokens.length) {
    let anyFixed = false;
    const fixedToks = tokens.map(t => {
      if (idxPool.some(j => j._blob.includes(t))) return t;
      const r = correctToken(t, vocab);
      if (r.fixed) anyFixed = true;
      return r.tok;
    });
    if (anyFixed) {
      correctedQuery = fixedToks.join(' ');
      filtered = runMatch(basePool, fixedToks, correctedQuery);
      if (!filtered.length && facLc !== 'all' && facLc) {
        filtered = runMatch(idxPool, fixedToks, correctedQuery);
        if (filtered.length) autoBroadened = true;
      }
      if (filtered.length) typoCorrected = true;
    }
  }

  const total = filtered.length;
  const start = (page - 1) * limit;
  const paginated = filtered.slice(start, start + limit).map(j => {
    const clean = { ...j };
    delete clean._blob;
    delete clean._titleLc;
    delete clean._facLc;
    delete clean._isSusp;
    delete clean._qRank;
    delete clean._csNum;
    const rawU = String(clean.url || '').trim();
    if (!rawU || rawU.toLowerCase().includes('scholar.google.com') || rawU.toLowerCase().includes('google.com/search')) {
      clean.url = `https://library.unilag.edu.ng/api/journal-link?title=${encodeURIComponent(clean.title || '')}&publisher=${encodeURIComponent(clean.publisher || '')}`;
    }
    return clean;
  });

  return res.status(200).json({
    total,
    page,
    limit,
    total_pages: Math.max(1, Math.ceil(total / limit)),
    source: 'unilag_catalog',
    auto_broadened: autoBroadened,
    original_faculty: autoBroadened ? faculty : '',
    typo_corrected: typoCorrected,
    corrected_query: typoCorrected ? correctedQuery : '',
    journals: paginated
  });
}
