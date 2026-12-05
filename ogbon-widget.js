/* Ogbon v3 Floating Widget + Site Activity Monitor + Account Topbar Sync */
(function () {
  'use strict';

  if (typeof window === 'undefined' || typeof document === 'undefined') return;

  // 1. Track page activity across the entire library portal (lightweight beacon)
  try {
    var pageName = (window.location.pathname.split('/').pop() || 'index.html');
    fetch('/api/activity/track', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        action: 'PAGE_VIEW',
        page: pageName,
        detail: document.title ? document.title.slice(0, 100) : pageName
      })
    }).catch(function () { });
  } catch (e) { }

  // 2. Inject Sign In / Patron Account link into topbar on every page
  try {
    var tbR = document.querySelector('.topbar .tb-r');
    if (tbR && !document.getElementById('topAuthLink')) {
      var dot = document.createElement('span');
      dot.className = 'dot';
      var a = document.createElement('a');
      a.id = 'topAuthLink';
      a.href = 'login.html';
      a.style.cssText = 'color:var(--gold,#C59B27);font-weight:600';
      a.textContent = 'Sign In';
      tbR.insertBefore(a, tbR.firstChild);
      tbR.insertBefore(dot, a.nextSibling);
    }
    fetch('/api/auth/me')
      .then(function (r) { return r.json(); })
      .then(function (res) {
        var lnk = document.getElementById('topAuthLink');
        if (lnk && res && res.authenticated && res.user) {
          lnk.textContent = res.user.full_name.split(' ')[0] + ' (' + (res.user.account_type === 'UNILAG' ? 'UNILAG' : 'Guest') + ')';
        }
      })
      .catch(function () { });
  } catch (e) { }

  if (window.OGBON_FULL_PAGE || /(?:^|\/)(ogbon|login)\.html$/i.test(window.location.pathname)) {
    return;
  }
  if (document.getElementById('ogbon-widget-root')) return;

  // Lazy-load KaTeX for crisp equations inside widget
  var katexLoaded = false;
  function ensureKatex(cb) {
    if (typeof window.renderMathInElement === 'function') {
      if (cb) cb();
      return;
    }
    if (!katexLoaded) {
      katexLoaded = true;
      var css = document.createElement('link');
      css.rel = 'stylesheet';
      css.href = 'https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css';
      document.head.appendChild(css);
      var s1 = document.createElement('script');
      s1.src = 'https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js';
      s1.onload = function () {
        var s2 = document.createElement('script');
        s2.src = 'https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js';
        s2.onload = function () { if (cb) cb(); };
        document.head.appendChild(s2);
      };
      document.head.appendChild(s1);
    }
  }

  function renderMath(el) {
    if (typeof window.renderMathInElement === 'function') {
      try {
        window.renderMathInElement(el, {
          delimiters: [
            { left: '$$', right: '$$', display: true },
            { left: '\\[', right: '\\]', display: true },
            { left: '\\(', right: '\\)', display: false },
            { left: '$', right: '$', display: false }
          ],
          throwOnError: false
        });
      } catch (e) { }
    }
  }

  var STORAGE_KEY = 'unilag_ogbon_widget_v3';
  var TOOL_LABELS = {
    get_unilag_library_policy: 'UNILAG Policy',
    search_accredited_journals: 'Accredited Journals',
    search_unilag_catalogue: 'UNILAG OPAC',
    search_unilag_repository: 'UNILAG Repository',
    search_scholarly_papers: 'OpenAlex Papers',
    search_encyclopedia: 'Encyclopedia'
  };

  function newSid() {
    return 'ogw_' + Math.random().toString(36).slice(2, 10) + Date.now().toString(36);
  }

  var style = document.createElement('style');
  style.textContent = [
    '#ogbon-widget-root{position:fixed;right:18px;bottom:74px;z-index:9990;font-family:"Inter",system-ui,-apple-system,sans-serif;}',
    '#ogbon-fab{display:inline-flex;align-items:center;gap:9px;padding:11px 16px;border-radius:999px;background:#6C0000;color:#fff;border:1px solid rgba(197,155,39,0.55);box-shadow:0 10px 28px rgba(24,10,10,0.28);cursor:pointer;font-size:13px;font-weight:600;letter-spacing:0.01em;transition:transform .2s ease,background .2s ease,box-shadow .2s ease;}',
    '#ogbon-fab:hover{background:#520000;transform:translateY(-2px);box-shadow:0 14px 34px rgba(24,10,10,0.34);}',
    '#ogbon-fab svg{width:17px;height:17px;color:#C59B27;flex-shrink:0;}',
    '#ogbon-fab .og-badge{font-family:"IBM Plex Mono",monospace;font-size:10px;padding:2px 6px;border-radius:999px;background:rgba(197,155,39,0.2);color:#F7E5AE;border:1px solid rgba(197,155,39,0.4);}',
    '#ogbon-panel{position:fixed;right:18px;bottom:128px;width:min(430px,calc(100vw - 28px));height:min(610px,calc(100vh - 150px));background:#FCFBF8;border:1px solid rgba(28,22,19,0.14);border-radius:16px;box-shadow:0 24px 60px rgba(20,12,10,0.24);display:none;flex-direction:column;overflow:hidden;z-index:9991;}',
    '#ogbon-panel.open{display:flex;}',
    '.ogw-head{background:#6C0000;color:#fff;padding:13px 15px;display:flex;align-items:center;justify-content:space-between;gap:8px;border-bottom:2px solid #C59B27;}',
    '.ogw-title{display:flex;flex-direction:column;gap:2px;}',
    '.ogw-title strong{font-family:"Instrument Serif",Georgia,serif;font-size:20px;font-weight:400;line-height:1.1;}',
    '.ogw-title span{font-family:"IBM Plex Mono",monospace;font-size:10px;color:rgba(255,255,255,0.78);text-transform:uppercase;letter-spacing:0.06em;}',
    '.ogw-head-actions{display:flex;align-items:center;gap:5px;}',
    '.ogw-link{color:#F7E5AE;font-size:11px;font-weight:600;text-decoration:none;padding:5px 8px;border-radius:6px;border:1px solid rgba(247,229,174,0.35);background:transparent;cursor:pointer;}',
    '.ogw-link:hover{background:rgba(255,255,255,0.12);}',
    '.ogw-close{background:transparent;border:none;color:#fff;font-size:20px;line-height:1;cursor:pointer;padding:2px 6px;border-radius:6px;}',
    '.ogw-close:hover{background:rgba(255,255,255,0.15);}',
    '.ogw-modes{display:flex;gap:6px;padding:9px 12px;background:#F3EFE6;border-bottom:1px solid rgba(28,22,19,0.08);overflow-x:auto;}',
    '.ogw-mode{border:1px solid rgba(28,22,19,0.15);background:#fff;color:#2c2520;font-size:11.5px;font-weight:500;padding:4px 10px;border-radius:999px;cursor:pointer;white-space:nowrap;}',
    '.ogw-mode.active{background:#6C0000;color:#fff;border-color:#6C0000;}',
    '.ogw-body{flex:1;overflow-y:auto;padding:13px;display:flex;flex-direction:column;gap:11px;background:#FCFBF8;}',
    '.ogw-msg{max-width:95%;padding:10px 12px;border-radius:12px;font-size:13px;line-height:1.54;color:#1e1916;}',
    '.ogw-msg.user{align-self:flex-end;background:#6C0000;color:#fff;border-bottom-right-radius:4px;}',
    '.ogw-msg.bot{align-self:flex-start;background:#fff;border:1px solid rgba(28,22,19,0.1);border-bottom-left-radius:4px;}',
    '.ogw-msg.bot h3,.ogw-msg.bot h4,.ogw-msg.bot h5{margin:8px 0 4px;font-size:13.5px;font-weight:600;color:#6C0000;}',
    '.ogw-msg.bot h3:first-child,.ogw-msg.bot h4:first-child{margin-top:0;}',
    '.ogw-msg.bot p{margin:0 0 7px;}',
    '.ogw-msg.bot ul,.ogw-msg.bot ol{margin:4px 0 8px 18px;padding:0;}',
    '.ogw-msg.bot li{margin-bottom:4px;}',
    '.ogw-msg.bot a{color:#6C0000;text-decoration:underline;font-weight:500;word-break:break-word;}',
    '.ogw-msg.bot code{font-family:"IBM Plex Mono",monospace;font-size:11.5px;background:#F3EFE6;padding:1px 4px;border-radius:4px;}',
    '.ogw-msg.bot .og-code{background:#1F1A17;color:#F8F4EB;padding:10px;border-radius:8px;overflow-x:auto;font-size:11.5px;margin:8px 0;}',
    '.ogw-msg.bot .og-code code{background:transparent;color:inherit;padding:0;}',
    '.ogw-msg.bot .og-svg-card{background:#fff;border:1px solid rgba(197,155,39,0.4);border-radius:8px;padding:8px;margin:8px 0;overflow-x:auto;}',
    '.ogw-msg.bot .og-svg-card svg{max-width:100%;height:auto;display:block;}',
    '.ogw-msg.bot .og-quote{margin:7px 0;padding:7px 10px;border-left:3px solid #6C0000;background:#F7F3E9;font-style:italic;}',
    '.ogw-msg.bot .og-math-block{margin:7px 0;overflow-x:auto;text-align:center;}',
    '.ogw-msg.bot .og-tbl-wrap{overflow-x:auto;margin:6px 0;}',
    '.ogw-msg.bot .og-tbl{width:100%;border-collapse:collapse;font-size:11.5px;}',
    '.ogw-msg.bot .og-tbl th,.ogw-msg.bot .og-tbl td{padding:4px 6px;border:1px solid rgba(28,22,19,0.12);text-align:left;}',
    '.ogw-msg.bot .og-tbl th{background:#F5EFE2;}',
    '.ogw-steps{display:flex;flex-direction:column;gap:4px;margin-bottom:7px;padding:7px 9px;border-radius:8px;background:#F7F3E9;border:1px solid rgba(197,155,39,0.35);}',
    '.ogw-step{display:flex;align-items:center;gap:7px;font-family:"IBM Plex Mono",monospace;font-size:10.5px;color:#523e13;}',
    '.ogw-dot{width:6px;height:6px;border-radius:50%;background:#6C0000;flex-shrink:0;}',
    '.ogw-dot.done{background:#1e8e4e;}',
    '.ogw-stream{white-space:pre-wrap;word-break:break-word;}',
    '.ogw-tools{display:flex;flex-wrap:wrap;gap:4px;margin-top:7px;padding-top:6px;border-top:1px dashed rgba(28,22,19,0.12);}',
    '.ogw-tool{font-family:"IBM Plex Mono",monospace;font-size:10px;background:#F5EFE2;color:#5c4514;padding:2px 6px;border-radius:4px;border:1px solid rgba(197,155,39,0.35);}',
    '.ogw-starters{display:flex;flex-direction:column;gap:6px;margin-top:4px;}',
    '.ogw-starter{text-align:left;background:#fff;border:1px solid rgba(28,22,19,0.13);border-radius:8px;padding:8px 10px;font-size:12px;color:#2c2520;cursor:pointer;}',
    '.ogw-starter:hover{border-color:#6C0000;background:#FFF9F7;}',
    '.ogw-foot{padding:10px 12px;border-top:1px solid rgba(28,22,19,0.1);background:#fff;display:flex;gap:8px;align-items:flex-end;}',
    '.ogw-input{flex:1;border:1px solid rgba(28,22,19,0.2);border-radius:10px;padding:8px 10px;font-family:inherit;font-size:13px;resize:none;max-height:90px;min-height:38px;outline:none;}',
    '.ogw-input:focus{border-color:#6C0000;}',
    '.ogw-send{background:#6C0000;color:#fff;border:none;border-radius:10px;padding:0 14px;height:38px;font-size:12.5px;font-weight:600;cursor:pointer;}',
    '.ogw-send:disabled{opacity:0.55;cursor:not-allowed;}',
    '.ogw-mic{background:#F5EFE0;color:#6C0000;border:1.5px solid rgba(197,155,39,0.7);border-radius:10px;width:38px;height:38px;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;flex-shrink:0;}',
    '.ogw-mic:hover{background:#6C0000;color:#fff;border-color:#6C0000;}',
    '.ogw-mic.is-live{background:#DC2626!important;color:#fff!important;border-color:#DC2626!important;}',
    '.ogw-read{background:#fff;color:#6C0000;border:1px solid rgba(108,0,0,0.3);border-radius:999px;padding:2px 8px;font-family:"IBM Plex Mono",monospace;font-size:9.5px;font-weight:600;cursor:pointer;}',
    '.ogw-read:hover{background:#6C0000;color:#fff;}',
    '@media(max-width:560px){#ogbon-panel{right:10px;left:10px;width:auto;bottom:124px;}#ogbon-widget-root{right:12px;bottom:68px;}}'
  ].join('\n');
  document.head.appendChild(style);

  var root = document.createElement('div');
  root.id = 'ogbon-widget-root';
  root.innerHTML = [
    '<div id="ogbon-panel" role="dialog" aria-label="Ogbon UNILAG Library AI Assistant">',
    '  <div class="ogw-head">',
    '    <div class="ogw-title" style="display:flex;flex-direction:row;align-items:center;gap:9px">',
    '      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#fff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0"><path d="M3 18.5V7.5c0-.8.6-1.4 1.4-1.5 2.4-.2 5 .5 7.6 2.2 2.6-1.7 5.2-2.4 7.6-2.2.8.1 1.4.7 1.4 1.5v11c0 .8-.7 1.4-1.5 1.4-2.3-.1-4.8.5-7.5 2.1-2.7-1.6-5.2-2.2-7.5-2.1-.8 0-1.5-.6-1.5-1.4z"/><path d="M12 8.2V22"/><path d="M12 1.6l1.1 2.5 2.5 1.1-2.5 1.1L12 8.8l-1.1-2.5-2.5-1.1 2.5-1.1L12 1.6z" fill="#C59B27" stroke="#C59B27" stroke-width="0.6"/></svg>',
    '      <div><strong style="display:block">&#7884;gb&#7885;&#769;n AI</strong>',
    '      <span id="ogwSubLabel">UNILAG Study, Search &amp; Library Agent</span></div>',
    '    </div>',
    '    <div class="ogw-head-actions">',
    '      <button type="button" class="ogw-link" id="ogwClear">New</button>',
    '      <a class="ogw-link" href="ogbon.html">Full View</a>',
    '      <button type="button" class="ogw-close" id="ogwClose" aria-label="Close assistant">&times;</button>',
    '    </div>',
    '  </div>',
    '  <div class="ogw-modes" id="ogwModes">',
    '    <button type="button" class="ogw-mode active" data-mode="auto">All-in-One</button>',
    '    <button type="button" class="ogw-mode" data-mode="study">Study</button>',
    '    <button type="button" class="ogw-mode" data-mode="publish">Publish</button>',
    '    <button type="button" class="ogw-mode" data-mode="faq">Library FAQ</button>',
    '  </div>',
    '  <div class="ogw-body" id="ogwBody"></div>',
    '  <form class="ogw-foot" id="ogwForm">',
    '    <textarea class="ogw-input" id="ogwInput" rows="1" data-has-inline-mic="1" aria-label="Ask Ogbon AI" placeholder="Type or click mic to speak to Ogbon..."></textarea>',
    '    <button type="button" class="ogw-mic" id="ogwMic" aria-label="Speak question using voice typing" aria-pressed="false" title="Voice Type (Alt+D)"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><line x1="12" y1="17" x2="12" y2="22"/><line x1="8" y1="22" x2="16" y2="22"/></svg></button>',
    '    <button type="submit" class="ogw-send" id="ogwSend">Ask</button>',
    '  </form>',
    '</div>',
    '<button type="button" id="ogbon-fab" aria-expanded="false" aria-controls="ogbon-panel">',
    '  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 18.5V7.5c0-.8.6-1.4 1.4-1.5 2.4-.2 5 .5 7.6 2.2 2.6-1.7 5.2-2.4 7.6-2.2.8.1 1.4.7 1.4 1.5v11c0 .8-.7 1.4-1.5 1.4-2.3-.1-4.8.5-7.5 2.1-2.7-1.6-5.2-2.2-7.5-2.1-.8 0-1.5-.6-1.5-1.4z"/><path d="M12 8.2V22"/><path d="M12 1.6l1.1 2.5 2.5 1.1-2.5 1.1L12 8.8l-1.1-2.5-2.5-1.1 2.5-1.1L12 1.6z" fill="#C59B27" stroke="#C59B27" stroke-width="0.6"/></svg>',
    '  <span>Ask &#7884;gb&#7885;&#769;n</span>',
    '  <span class="og-badge">AI</span>',
    '</button>'
  ].join('\n');
  document.body.appendChild(root);

  var panel = document.getElementById('ogbon-panel');
  var fab = document.getElementById('ogbon-fab');
  var closeBtn = document.getElementById('ogwClose');
  var clearBtn = document.getElementById('ogwClear');
  var bodyEl = document.getElementById('ogwBody');
  var formEl = document.getElementById('ogwForm');
  var inputEl = document.getElementById('ogwInput');
  var sendBtn = document.getElementById('ogwSend');
  var modesEl = document.getElementById('ogwModes');

  var state = { mode: 'auto', sessionId: newSid(), messages: [] };
  var currentUser = null;
  var guestRemaining = 5;
  var guestLimit = 5;
  var subLabelEl = document.getElementById('ogwSubLabel');

  function extractFirstName(fullName) {
    var parts = String(fullName || '').trim().split(/\s+/);
    var titles = { 'prof': 1, 'prof.': 1, 'dr': 1, 'dr.': 1, 'mr': 1, 'mr.': 1, 'mrs': 1, 'mrs.': 1, 'ms': 1, 'ms.': 1, 'engr': 1, 'engr.': 1, 'arc': 1, 'arc.': 1, 'barr': 1, 'barr.': 1 };
    for (var i = 0; i < parts.length; i++) {
      if (parts[i] && !titles[parts[i].toLowerCase()]) return parts[i];
    }
    return parts[0] || '';
  }

  function updateSubLabel() {
    if (!subLabelEl) return;
    if (currentUser) {
      subLabelEl.textContent = 'Signed in as ' + extractFirstName(currentUser.full_name) + ' (Unlimited)';
    } else {
      subLabelEl.textContent = 'Guest Preview: ' + guestRemaining + '/' + guestLimit + ' free questions left';
    }
  }

  fetch('/api/auth/me')
    .then(function (r) { return r.json(); })
    .then(function (d) {
      if (d && d.authenticated && d.user) {
        currentUser = d.user;
      } else if (d && typeof d.guest_remaining === 'number') {
        guestRemaining = d.guest_remaining;
        if (typeof d.guest_limit === 'number') guestLimit = d.guest_limit;
      }
      updateSubLabel();
      if (!state.messages.length) renderMessages();
    })
    .catch(function () { });
  try {
    var saved = JSON.parse(sessionStorage.getItem(STORAGE_KEY) || 'null');
    if (saved && Array.isArray(saved.messages)) {
      state.messages = saved.messages.slice(-14);
      if (saved.mode) state.mode = saved.mode;
      if (saved.sessionId) state.sessionId = saved.sessionId;
    }
  } catch (e) { }

  function saveState() {
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify({
        mode: state.mode,
        sessionId: state.sessionId,
        messages: state.messages.slice(-14)
      }));
    } catch (e) { }
  }

  function escapeHtml(str) {
    return String(str || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function renderMessages() {
    if (!state.messages.length) {
      var fn = currentUser ? extractFirstName(currentUser.full_name) : '';
      var intro = fn
        ? '<p><strong>Hey ' + escapeHtml(fn) + ', how can I help you today?</strong></p>'
        : '<p>Welcome. I am <strong>&#7884;gb&#7885;&#769;n</strong>, the University of Lagos Library AI assistant (' + guestRemaining + ' of ' + guestLimit + ' free guest questions).</p>';
      bodyEl.innerHTML = [
        '<div class="ogw-msg bot">',
        '  ' + intro,
        '  <p>Ask me about borrowing books, worked equations &amp; diagrams, UNILAG theses, or accredited Scopus/AJOL journals.</p>',
        '</div>',
        '<div class="ogw-starters">',
        '  <button type="button" class="ogw-starter" data-q="I want to borrow a book from UNILAG Library, how do I go about it?">How to borrow a book, loan limits &amp; fines</button>',
        '  <button type="button" class="ogw-starter" data-q="Explain Thevenin\'s theorem with a diagram and worked example." data-m="study">Th&eacute;venin&rsquo;s theorem with diagram &amp; example</button>',
        '  <button type="button" class="ogw-starter" data-q="Recommend Q1 Scopus or AJOL accredited journals for engineering research." data-m="publish">Recommend Scopus/AJOL accredited journals</button>',
        '</div>'
      ].join('\n');
      return;
    }
    var html = [];
    state.messages.forEach(function (m, idx) {
      if (m.role === 'user') {
        html.push('<div class="ogw-msg user">' + escapeHtml(m.content) + '</div>');
      } else {
        var toolPills = (m.tools || []).map(function (t) {
          return '<span class="ogw-tool">' + escapeHtml(TOOL_LABELS[t] || t) + '</span>';
        }).join('');
        var readBtn = '<button type="button" class="ogw-read" data-read-idx="' + idx + '" aria-label="Read reply aloud">Read Aloud</button>';
        var toolsHtml = '<div class="ogw-tools">' + readBtn + toolPills + '</div>';
        html.push('<div class="ogw-msg bot">' + (m.html || '<p>' + escapeHtml(m.content) + '</p>') + toolsHtml + '</div>');
      }
    });
    bodyEl.innerHTML = html.join('\n');
    renderMath(bodyEl);
    bodyEl.scrollTop = bodyEl.scrollHeight;
  }

  function syncModeUI() {
    Array.prototype.forEach.call(modesEl.querySelectorAll('.ogw-mode'), function (btn) {
      btn.classList.toggle('active', btn.getAttribute('data-mode') === state.mode);
    });
  }

  function setOpen(open) {
    panel.classList.toggle('open', open);
    fab.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) {
      ensureKatex(function () { renderMath(bodyEl); });
      renderMessages();
      setTimeout(function () { inputEl.focus(); }, 40);
    }
  }

  async function askOgbon(queryText) {
    var q = String(queryText || '').trim();
    if (!q || sendBtn.disabled) return;

    state.messages.push({ role: 'user', content: q });
    saveState();
    renderMessages();

    var liveNode = document.createElement('div');
    liveNode.className = 'ogw-msg bot';
    var stepsNode = document.createElement('div');
    stepsNode.className = 'ogw-steps';
    stepsNode.innerHTML = '<div class="ogw-step"><span class="ogw-dot"></span><span>Connecting to &#7884;gb&#7885;&#769;n...</span></div>';
    var streamNode = document.createElement('div');
    streamNode.className = 'ogw-stream';
    liveNode.appendChild(stepsNode);
    liveNode.appendChild(streamNode);
    bodyEl.appendChild(liveNode);
    bodyEl.scrollTop = bodyEl.scrollHeight;

    sendBtn.disabled = true;
    inputEl.value = '';

    var histPayload = state.messages.slice(-9, -1).map(function (m) {
      return { role: m.role, content: m.content };
    });

    var stepRows = [];
    function addStep(lbl) {
      stepRows.forEach(function (r) {
        var d = r.querySelector('.ogw-dot');
        if (d) d.classList.add('done');
      });
      var row = document.createElement('div');
      row.className = 'ogw-step';
      row.innerHTML = '<span class="ogw-dot"></span><span>' + escapeHtml(lbl) + '</span>';
      if (stepRows.length === 0) stepsNode.innerHTML = '';
      stepsNode.appendChild(row);
      stepRows.push(row);
      bodyEl.scrollTop = bodyEl.scrollHeight;
    }

    var streamedText = '';
    var finalData = null;

    try {
      var res = await fetch('/api/ogbon/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          query: q,
          mode: state.mode,
          session_id: state.sessionId,
          save_history: false,
          history: histPayload
        })
      });
      if (!res.ok || !res.body) {
        var errBody = {};
        try { errBody = await res.json(); } catch (e) { }
        if (res.status === 401 && errBody.login_required) {
          guestRemaining = 0;
          updateSubLabel();
          state.messages.push({
            role: 'assistant',
            content: errBody.error || 'Free guest limit reached. Please sign in to continue.',
            html: '<p><strong>Free Guest Limit Reached (5/5)</strong></p><p>' + escapeHtml(errBody.error || 'You have used your 5 free Ogbon AI questions.') + ' Please <a href="login.html?next=/ogbon.html">sign in or create an account</a> for unlimited access.</p>',
            tools: []
          });
          saveState();
          return;
        }
        throw new Error(errBody.error || ('HTTP ' + res.status));
      }

      var reader = res.body.getReader();
      var decoder = new TextDecoder('utf-8');
      var buf = '';

      while (true) {
        var chunk = await reader.read();
        if (chunk.done) break;
        buf += decoder.decode(chunk.value, { stream: true });
        var parts = buf.split('\n\n');
        buf = parts.pop();
        for (var i = 0; i < parts.length; i++) {
          var line = parts[i].trim();
          if (!line.startsWith('data:')) continue;
          var ev = null;
          try { ev = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
          if (ev.type === 'step') {
            addStep(ev.label || 'Thinking...');
          } else if (ev.type === 'token') {
            if (!streamedText) {
              stepRows.forEach(function (r) {
                var d = r.querySelector('.ogw-dot');
                if (d) d.classList.add('done');
              });
            }
            streamedText += ev.text || '';
            var previewTxt = streamedText
              .replace(/```(?:svg|xml|html)?\s*<svg[\s\S]*?(?:<\/svg>\s*```|$)/gi, '\n[Rendering vector diagram...]\n')
              .replace(/<svg[\s\S]*?(?:<\/svg>|$)/gi, '\n[Rendering vector diagram...]\n');
            streamNode.textContent = previewTxt;
            bodyEl.scrollTop = bodyEl.scrollHeight;
          } else if (ev.type === 'done') {
            finalData = ev;
          } else if (ev.type === 'error') {
            throw new Error(ev.error || 'Agent error');
          }
        }
      }

      if (!finalData) throw new Error('Stream ended unexpectedly');
      if (finalData.session_id) state.sessionId = finalData.session_id;
      if (typeof finalData.guest_remaining === 'number') {
        guestRemaining = finalData.guest_remaining;
        if (typeof finalData.guest_limit === 'number') guestLimit = finalData.guest_limit;
        updateSubLabel();
      }
      state.messages.push({
        role: 'assistant',
        content: finalData.reply_markdown || streamedText,
        html: finalData.reply_html || '',
        tools: finalData.tools_used || []
      });
      saveState();
      if (window.UNILAG_A11Y && window.UNILAG_A11Y.isAutoReadAI()) {
        if (typeof window.UNILAG_A11Y.speakAIReply === 'function') {
          window.UNILAG_A11Y.speakAIReply(finalData.reply_markdown || streamedText);
        } else {
          window.UNILAG_A11Y.speak(finalData.reply_markdown || streamedText);
        }
      }
    } catch (err) {
      state.messages.push({
        role: 'assistant',
        content: 'Unable to reach Ogbon right now: ' + err.message,
        html: '<p>Unable to reach &#7884;gb&#7885;&#769;n right now (' + escapeHtml(err.message) + ').</p>',
        tools: []
      });
    } finally {
      sendBtn.disabled = false;
      renderMessages();
    }
  }

  fab.addEventListener('click', function () { setOpen(!panel.classList.contains('open')); });
  closeBtn.addEventListener('click', function () { setOpen(false); });
  clearBtn.addEventListener('click', function () {
    var oldSid = state.sessionId;
    state.messages = [];
    state.sessionId = newSid();
    saveState();
    renderMessages();
    fetch('/api/ogbon/clear', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: oldSid })
    }).catch(function () { });
  });

  modesEl.addEventListener('click', function (e) {
    var btn = e.target.closest('.ogw-mode');
    if (!btn) return;
    state.mode = btn.getAttribute('data-mode') || 'auto';
    syncModeUI();
    saveState();
  });

  bodyEl.addEventListener('click', function (e) {
    var readBtn = e.target.closest('.ogw-read');
    if (readBtn) {
      var ridx = parseInt(readBtn.getAttribute('data-read-idx'), 10);
      var msgObj = state.messages[ridx];
      if (msgObj && window.UNILAG_A11Y) {
        if (readBtn.getAttribute('data-speaking') === '1') {
          window.UNILAG_A11Y.stopSpeaking(false);
          readBtn.setAttribute('data-speaking', '0');
          readBtn.textContent = 'Read Aloud';
        } else {
          readBtn.setAttribute('data-speaking', '1');
          readBtn.textContent = 'Stop';
          window.UNILAG_A11Y.speak(msgObj.content || '', {
            onEnd: function () {
              readBtn.setAttribute('data-speaking', '0');
              readBtn.textContent = 'Read Aloud';
            }
          });
        }
      }
      return;
    }
    var starter = e.target.closest('.ogw-starter');
    if (!starter) return;
    var m = starter.getAttribute('data-m');
    if (m) { state.mode = m; syncModeUI(); }
    askOgbon(starter.getAttribute('data-q'));
  });

  var micBtn = document.getElementById('ogwMic');
  if (micBtn) {
    micBtn.addEventListener('click', function () {
      if (!window.UNILAG_A11Y) return;
      window.UNILAG_A11Y.startDictation(inputEl, {
        onStart: function () {
          micBtn.classList.add('is-live');
          micBtn.setAttribute('aria-pressed', 'true');
        },
        onStop: function () {
          micBtn.classList.remove('is-live');
          micBtn.setAttribute('aria-pressed', 'false');
        }
      });
    });
  }

  formEl.addEventListener('submit', function (e) { e.preventDefault(); askOgbon(inputEl.value); });
  inputEl.addEventListener('keydown', function (e) {
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); askOgbon(inputEl.value); }
  });

  syncModeUI();
})();
