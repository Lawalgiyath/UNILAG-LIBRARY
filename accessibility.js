/* University of Lagos Main Library - Clean Topbar Dropdown Accessibility, Visually Impaired & Two-Way Voice Dialogue Suite (WCAG 2.1 AA+/AAA) */
(function () {
  'use strict';

  if (typeof window === 'undefined' || typeof document === 'undefined') return;
  if (window.UNILAG_A11Y) return;

  var STORAGE_KEY = 'unilag_a11y_v3';
  var DEFAULTS = {
    enabled: false,            // Master Accessibility / Visually Impaired toggle
    contrast: 'default',       // default | hc-yellow | hc-white | sepia | mono
    fontScale: 100,            // 100 | 115 | 130 | 150
    dyslexia: false,
    highlightLinks: false,
    reduceMotion: false,
    readingGuide: false,
    largeTargets: false,
    screenReaderHover: false,
    autoReadAI: false,
    dialogueMode: false,       // Off by default until toggled ON by user
    speechRate: 0.98,
    speechLang: 'en-NG',
    voiceName: ''
  };

  var state = {};
  function loadState() {
    var saved = {};
    try { saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}') || {}; } catch (e) { saved = {}; }
    for (var k in DEFAULTS) {
      if (Object.prototype.hasOwnProperty.call(DEFAULTS, k)) {
        state[k] = (saved[k] !== undefined && saved[k] !== null) ? saved[k] : DEFAULTS[k];
      }
    }
  }
  function saveState() {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(state)); } catch (e) { }
  }
  loadState();

  function hasAnyActiveSetting() {
    return !!(
      state.enabled ||
      state.dialogueMode ||
      state.contrast !== 'default' ||
      Number(state.fontScale) !== 100 ||
      state.dyslexia ||
      state.highlightLinks ||
      state.reduceMotion ||
      state.readingGuide ||
      state.largeTargets ||
      state.screenReaderHover ||
      state.autoReadAI
    );
  }

  /* ---------------- Audio Chimes (Web Audio API) ---------------- */
  var audioCtx = null;
  function playChime(kind) {
    try {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      if (!audioCtx) audioCtx = new Ctx();
      if (audioCtx.state === 'suspended') audioCtx.resume();
      var now = audioCtx.currentTime;
      var osc = audioCtx.createOscillator();
      var gain = audioCtx.createGain();
      osc.type = 'sine';
      if (kind === 'start') {
        osc.frequency.setValueAtTime(440, now);
        osc.frequency.exponentialRampToValueAtTime(660, now + 0.11);
      } else {
        osc.frequency.setValueAtTime(620, now);
        osc.frequency.exponentialRampToValueAtTime(380, now + 0.11);
      }
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.exponentialRampToValueAtTime(0.07, now + 0.02);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.14);
      osc.connect(gain);
      gain.connect(audioCtx.destination);
      osc.start(now);
      osc.stop(now + 0.15);
    } catch (e) { }
  }

  /* ---------------- Screen Reader Live Announcer ---------------- */
  var livePolite = null;
  var liveAssertive = null;
  function ensureLiveRegions() {
    if (!livePolite) {
      livePolite = document.createElement('div');
      livePolite.id = 'ua-live-polite';
      livePolite.className = 'ua-sr-only';
      livePolite.setAttribute('aria-live', 'polite');
      livePolite.setAttribute('aria-atomic', 'true');
      document.body.appendChild(livePolite);
    }
    if (!liveAssertive) {
      liveAssertive = document.createElement('div');
      liveAssertive.id = 'ua-live-assertive';
      liveAssertive.className = 'ua-sr-only';
      liveAssertive.setAttribute('aria-live', 'assertive');
      liveAssertive.setAttribute('aria-atomic', 'true');
      document.body.appendChild(liveAssertive);
    }
  }
  function announce(msg, assertive) {
    ensureLiveRegions();
    var target = assertive ? liveAssertive : livePolite;
    target.textContent = '';
    setTimeout(function () { target.textContent = String(msg || ''); }, 30);
  }

  /* ---------------- Natural Female Voice Picker + TTS Engine ---------------- */
  var synthSupported = typeof window.speechSynthesis !== 'undefined' && typeof window.SpeechSynthesisUtterance !== 'undefined';
  var isReadingPage = false;
  var isSpeakingNow = false;
  var pageReadQueue = [];
  var pageReadIdx = 0;
  var currentHighlightedEl = null;
  var activeChunkQueue = [];
  var speechGeneration = 0;
  var isNavigatingAway = false;

  var FEMALE_TIER1 = [
    'ezinne', 'aria', 'sonia', 'jenny', 'libby', 'natasha', 'ava', 'emma',
    'google uk english female', 'google us english', 'samantha', 'victoria',
    'karen', 'moira', 'tessa', 'fiona', 'serena', 'sara', 'clara', 'neerja',
    'olivia', 'chloe', 'mia', 'zoe', 'emily', 'abigail', 'michelle', 'ana'
  ];
  var FEMALE_TIER2 = [
    'zira', 'hazel', 'susan', 'linda', 'catherine', 'heera', 'veena', 'lekha',
    'female', 'woman', 'allison', 'joanna', 'kendra', 'kimberly', 'salli'
  ];
  var MALE_NAMES = [
    'david', 'mark', 'george', 'daniel', 'ryan', 'guy', 'christopher', 'abeo',
    'thomas', 'james', 'alex', 'fred', 'rishi', 'sean', 'richard', 'william',
    'eric', 'andrew', 'brian', 'roger', 'steffan', 'male'
  ];

  function scoreFemaleVoice(v) {
    var name = String(v.name || '').toLowerCase();
    var lang = String(v.lang || '').toLowerCase();
    if (lang.indexOf('en') !== 0) return -100;
    var score = 10;
    if (lang.indexOf('en-ng') === 0) score += 25;
    else if (lang.indexOf('en-gb') === 0) score += 16;
    else if (lang.indexOf('en-us') === 0) score += 14;
    if (name.indexOf('natural') !== -1 || name.indexOf('neural') !== -1 || name.indexOf('online') !== -1) score += 22;
    for (var i = 0; i < FEMALE_TIER1.length; i++) {
      if (name.indexOf(FEMALE_TIER1[i]) !== -1) { score += 60 - Math.min(20, i); break; }
    }
    for (var j = 0; j < FEMALE_TIER2.length; j++) {
      if (name.indexOf(FEMALE_TIER2[j]) !== -1) { score += 35; break; }
    }
    for (var m = 0; m < MALE_NAMES.length; m++) {
      if (name.indexOf(MALE_NAMES[m]) !== -1 && name.indexOf('female') === -1) { score -= 50; break; }
    }
    return score;
  }

  function pickFemaleVoice() {
    if (!synthSupported) return null;
    var voices = window.speechSynthesis.getVoices() || [];
    if (!voices.length) return null;
    if (state.voiceName) {
      for (var i = 0; i < voices.length; i++) {
        if (voices[i].name === state.voiceName) return voices[i];
      }
    }
    var best = null;
    var bestScore = -999;
    for (var j = 0; j < voices.length; j++) {
      var sc = scoreFemaleVoice(voices[j]);
      if (sc > bestScore) { bestScore = sc; best = voices[j]; }
    }
    return best || voices[0];
  }

  function cleanTextForSpeech(raw) {
    var txt = String(raw || '');
    txt = txt.replace(/```(?:svg|xml|html)?\s*<svg[\s\S]*?<\/svg>\s*```/gi, ' Visual diagram displayed. ');
    txt = txt.replace(/<svg[\s\S]*?<\/svg>/gi, ' Visual diagram displayed. ');
    txt = txt.replace(/<[^>]+>/g, ' ');
    txt = txt.replace(/```[\s\S]*?```/g, ' Code block omitted for speech. ');
    txt = txt.replace(/\$\$[\s\S]*?\$\$/g, ' Mathematical formula. ');
    txt = txt.replace(/\\\[[\s\S]*?\\\]/g, ' Mathematical formula. ');
    txt = txt.replace(/\\\(([^)]+)\\\)/g, ' $1 ');
    txt = txt.replace(/[#*_`~|>]+/g, ' ');
    txt = txt.replace(/https?:\/\/\S+/g, ' web link ');
    txt = txt.replace(/\s+/g, ' ').trim();
    return txt;
  }

  function splitIntoChunks(text, maxLen) {
    maxLen = maxLen || 200;
    var clean = cleanTextForSpeech(text);
    if (!clean) return [];
    var sentences = clean.match(/[^.!?]+[.!?]*\s*/g) || [clean];
    var chunks = [];
    var cur = '';
    for (var i = 0; i < sentences.length; i++) {
      var s = sentences[i].trim();
      if (!s) continue;
      if ((cur + ' ' + s).trim().length <= maxLen) {
        cur = (cur + ' ' + s).trim();
      } else {
        if (cur) chunks.push(cur);
        if (s.length > maxLen) {
          var words = s.split(/\s+/);
          var part = '';
          for (var w = 0; w < words.length; w++) {
            if ((part + ' ' + words[w]).trim().length <= maxLen) part = (part + ' ' + words[w]).trim();
            else { if (part) chunks.push(part); part = words[w]; }
          }
          cur = part;
        } else {
          cur = s;
        }
      }
    }
    if (cur) chunks.push(cur);
    return chunks;
  }

  function clearSpeechHighlight() {
    if (currentHighlightedEl) {
      currentHighlightedEl.classList.remove('ua-speaking-focus');
      currentHighlightedEl = null;
    }
  }

  function stopSpeaking(silent) {
    speechGeneration++;
    isReadingPage = false;
    isSpeakingNow = false;
    pageReadQueue = [];
    pageReadIdx = 0;
    activeChunkQueue = [];
    clearSpeechHighlight();
    if (synthSupported) {
      try { window.speechSynthesis.cancel(); } catch (e) { }
    }
    updateReadButtonsUI();
    updateDialogueUI();
    if (!silent) announce('Speech stopped.');
  }

  function speak(text, opts) {
    opts = opts || {};
    var clean = cleanTextForSpeech(text);
    if (!clean) return false;
    if (!synthSupported) {
      announce(clean);
      if (typeof opts.onEnd === 'function') opts.onEnd();
      return false;
    }
    if (recMode && !opts.keepListening) stopListening(true);
    stopSpeaking(true);
    var gen = speechGeneration;
    activeChunkQueue = splitIntoChunks(clean, 200);
    if (!activeChunkQueue.length) return false;

    isSpeakingNow = true;
    var idx = 0;
    var chosenVoice = pickFemaleVoice();
    if (opts.logToDialogue !== false) appendDialogueLog('Assistant', clean);
    updateDialogueUI('Speaking...');

    function finishAll() {
      if (gen !== speechGeneration) return;
      isSpeakingNow = false;
      updateReadButtonsUI();
      updateDialogueUI();
      if (typeof opts.onEnd === 'function') opts.onEnd();
      else if (opts.listenAfter && !isNavigatingAway) scheduleListenBack(340);
    }

    function speakNext() {
      if (gen !== speechGeneration) return;
      if (idx >= activeChunkQueue.length) { finishAll(); return; }
      var u = new SpeechSynthesisUtterance(activeChunkQueue[idx++]);
      u.rate = Math.min(1.8, Math.max(0.65, parseFloat(state.speechRate) || 0.98));
      u.pitch = 1.04;
      u.lang = (chosenVoice && chosenVoice.lang) ? chosenVoice.lang : (state.speechLang || 'en-GB');
      if (chosenVoice) u.voice = chosenVoice;
      u.onend = function () { speakNext(); };
      u.onerror = function () { speakNext(); };
      try { window.speechSynthesis.speak(u); } catch (e) { finishAll(); }
    }
    updateReadButtonsUI();
    speakNext();
    return true;
  }

  /* ---------------- Page Narration & Command Guide ---------------- */
  function collectReadableBlocks() {
    var root = document.querySelector('main') || document.body;
    var nodes = root.querySelectorAll('h1, h2, h3, h4, p, li, td, th, blockquote, .auth-perk');
    var blocks = [];
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (el.closest('#ua-dd-menu, #unilag-a11y-dialogue, #ogbon-widget-root, .drawer, .sov, script, style, [aria-hidden="true"]')) continue;
      if (el.offsetParent === null) continue;
      if (el.tagName === 'P' && el.closest('li')) continue;
      var txt = cleanTextForSpeech(el.innerText || el.textContent || '');
      if (txt.length >= 3) blocks.push({ el: el, text: txt });
    }
    return blocks;
  }

  function summarizeCurrentPage() {
    var title = document.title ? document.title.split('|')[0].trim() : 'University of Lagos Library';
    var h1 = document.querySelector('main h1, h1');
    var h1Txt = h1 ? cleanTextForSpeech(h1.innerText || h1.textContent) : '';
    var headings = [];
    var hs = document.querySelectorAll('main h2, main h3');
    for (var i = 0; i < hs.length && headings.length < 5; i++) {
      if (hs[i].offsetParent !== null) {
        var t = cleanTextForSpeech(hs[i].innerText || hs[i].textContent);
        if (t && t.length > 2) headings.push(t);
      }
    }
    var msg = 'You are on ' + title + '. ';
    if (h1Txt && h1Txt.toLowerCase() !== title.toLowerCase()) msg += 'Main heading: ' + h1Txt + '. ';
    if (headings.length) msg += 'Sections include: ' + headings.join(', ') + '. ';
    msg += 'Say read page to listen, or say read out commands.';
    speak(msg, { listenAfter: state.dialogueMode });
  }

  function readPageAloud() {
    if (!synthSupported) { showHud('Text-to-speech is not supported in this browser.', 3500); return; }
    if (isReadingPage) { stopSpeaking(false); showHud('Stopped reading page.', 2200); return; }
    if (recMode) stopListening(true);
    var blocks = collectReadableBlocks();
    if (!blocks.length) { speak(document.title || 'University of Lagos Library.', { listenAfter: state.dialogueMode }); return; }
    stopSpeaking(true);
    isReadingPage = true;
    isSpeakingNow = true;
    pageReadQueue = blocks;
    pageReadIdx = 0;
    var gen = speechGeneration;
    updateReadButtonsUI();
    updateDialogueUI('Reading page aloud...');
    showHud('Reading page aloud. Press Alt+S or Escape to stop.', 4000);

    function nextBlock() {
      if (gen !== speechGeneration || !isReadingPage) return;
      clearSpeechHighlight();
      if (pageReadIdx >= pageReadQueue.length) {
        isReadingPage = false;
        isSpeakingNow = false;
        updateReadButtonsUI();
        updateDialogueUI();
        if (state.dialogueMode) speak('Finished reading this page. What would you like to do next?', { listenAfter: true });
        else showHud('Finished reading page.', 2600);
        return;
      }
      var item = pageReadQueue[pageReadIdx++];
      currentHighlightedEl = item.el;
      item.el.classList.add('ua-speaking-focus');
      try { item.el.scrollIntoView({ behavior: state.reduceMotion ? 'auto' : 'smooth', block: 'center' }); } catch (e) { }
      var chunks = splitIntoChunks(item.text, 200);
      var cIdx = 0;
      var chosenVoice = pickFemaleVoice();
      function nextChunk() {
        if (gen !== speechGeneration || !isReadingPage) return;
        if (cIdx >= chunks.length) { nextBlock(); return; }
        var u = new SpeechSynthesisUtterance(chunks[cIdx++]);
        u.rate = Math.min(1.8, Math.max(0.65, parseFloat(state.speechRate) || 0.98));
        u.pitch = 1.04;
        u.lang = (chosenVoice && chosenVoice.lang) ? chosenVoice.lang : (state.speechLang || 'en-GB');
        if (chosenVoice) u.voice = chosenVoice;
        u.onend = function () { nextChunk(); };
        u.onerror = function () { nextBlock(); };
        try { window.speechSynthesis.speak(u); } catch (e) { nextBlock(); }
      }
      nextChunk();
    }
    nextBlock();
  }

  function readOutAllCommands() {
    openDialogueCard(true);
    var speechParts = [
      'Here are the voice commands available on the University of Lagos Library portal.',
      'Navigation: say go home, open catalogue, open databases, open Ogbon AI, where to publish, open services, open OER, open news, open contact, sign in, or go back.',
      'Catalogue search: say search for followed by your topic, for example search for constitutional law.',
      'Ogbon AI: say ask Ogbon followed by any question, and I will read the answer aloud to you.',
      'Reading: say read page, summarize page, where am I, scroll down, scroll up, pause, resume, or stop reading.',
      'Voice typing: focus any search or form box and say voice type, or press Alt plus D.',
      'Visual settings: say visually impaired mode, high contrast, bigger text, smaller text, dyslexia font, or reset settings.',
      'To turn off voice mode, say stop listening or goodbye. I am listening now. What would you like to do?'
    ];
    speak(speechParts.join(' '), { listenAfter: true });
  }

  /* ---------------- Speech Recognition (Two-Way Dialogue + Voice Typing) ---------------- */
  var SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  var activeRec = null;
  var recMode = null;
  var activeDictateTarget = null;
  var activeDictateOpts = null;
  var listenBackTimer = null;
  var idleSilenceRetries = 0;

  function stopListening(silent) {
    clearTimeout(listenBackTimer);
    if (activeRec) {
      var r = activeRec;
      activeRec = null;
      try { r.onend = null; r.onerror = null; r.onresult = null; r.stop(); } catch (e) { }
    }
    if (activeDictateTarget) activeDictateTarget.classList.remove('ua-dictating-field');
    if (activeDictateOpts && typeof activeDictateOpts.onStop === 'function') {
      try { activeDictateOpts.onStop(); } catch (e) { }
    }
    var prev = recMode;
    recMode = null;
    activeDictateTarget = null;
    activeDictateOpts = null;
    if (prev && !silent) playChime('stop');
    updateVoiceButtonsUI();
    updateDialogueUI();
  }

  function scheduleListenBack(delayMs) {
    clearTimeout(listenBackTimer);
    if (!SpeechRec || isNavigatingAway) return;
    listenBackTimer = setTimeout(function () {
      if (isSpeakingNow || isReadingPage || isNavigatingAway) return;
      if (state.dialogueMode) startVoiceListening('dialogue');
    }, delayMs || 350);
  }

  function createRecognizer(lang) {
    if (!SpeechRec) return null;
    var rec = new SpeechRec();
    rec.lang = lang || state.speechLang || 'en-NG';
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    rec.continuous = false;
    return rec;
  }

  function getFieldLabel(el) {
    if (!el) return 'text field';
    var aria = el.getAttribute('aria-label');
    if (aria) return aria;
    if (el.id) {
      var lbl = document.querySelector('label[for="' + el.id + '"]');
      if (lbl) return cleanTextForSpeech(lbl.textContent).slice(0, 48);
    }
    return (el.placeholder || 'text field').slice(0, 48);
  }

  function startDictation(targetEl, opts) {
    opts = opts || {};
    if (!SpeechRec) { showHud('Voice typing requires Chrome, Edge, or Safari over HTTPS.', 4000); return false; }
    if (!targetEl) {
      targetEl = document.activeElement;
      if (!targetEl || !/^(INPUT|TEXTAREA)$/i.test(targetEl.tagName)) {
        targetEl = document.querySelector('#ogInput, #ogwInput, #sovInput, input[type="search"], input[type="text"], textarea');
      }
    }
    if (!targetEl || !/^(INPUT|TEXTAREA)$/i.test(targetEl.tagName) || targetEl.type === 'password') {
      showHud('Focus a text or search field first, then press Alt+D to voice type.', 3500);
      return false;
    }
    if (recMode === 'dictate' && activeDictateTarget === targetEl) { stopListening(false); return false; }
    stopSpeaking(true);
    stopListening(true);
    recMode = 'dictate';
    activeDictateTarget = targetEl;
    activeDictateOpts = opts;
    targetEl.focus();
    targetEl.classList.add('ua-dictating-field');

    var baseValue = targetEl.value || '';
    var prefix = baseValue ? (baseValue.replace(/\s+$/, '') + ' ') : '';
    var finalAccum = '';
    var fieldName = getFieldLabel(targetEl);

    function launch(langToUse, retried) {
      var rec = createRecognizer(langToUse);
      activeRec = rec;
      rec.onstart = function () {
        playChime('start');
        updateVoiceButtonsUI();
        showHud('Voice typing into "' + fieldName + '"... Speak now.', 0, true);
        if (typeof opts.onStart === 'function') opts.onStart();
      };
      rec.onresult = function (event) {
        var interim = '';
        for (var i = event.resultIndex; i < event.results.length; i++) {
          var t = event.results[i][0].transcript;
          if (event.results[i].isFinal) finalAccum += t + ' ';
          else interim += t;
        }
        var combined = (finalAccum + interim).trim();
        if (combined.toLowerCase() === 'clear field' || combined.toLowerCase() === 'clear text') {
          targetEl.value = ''; prefix = ''; finalAccum = '';
          targetEl.dispatchEvent(new Event('input', { bubbles: true }));
          return;
        }
        targetEl.value = (prefix + combined).trim();
        targetEl.dispatchEvent(new Event('input', { bubbles: true }));
        targetEl.dispatchEvent(new Event('change', { bubbles: true }));
        showHud('Dictating: "' + combined.slice(-90) + '"', 0, true);
      };
      rec.onerror = function (ev) {
        if (!retried && ev && ev.error === 'language-not-supported' && langToUse !== 'en-US') { launch('en-US', true); return; }
        var errMsg = (ev && ev.error === 'not-allowed') ? 'Microphone permission denied. Allow microphone access in your browser.' : 'No speech detected. Try again.';
        stopListening(true);
        showHud(errMsg, 4000);
      };
      rec.onend = function () {
        var spoken = finalAccum.trim();
        var savedOpts = activeDictateOpts;
        var savedTarget = activeDictateTarget;
        stopListening(false);
        if (spoken) {
          showHud('Typed: "' + spoken.slice(0, 80) + '"', 2600);
          if (savedOpts && typeof savedOpts.onResult === 'function') savedOpts.onResult(savedTarget ? savedTarget.value : spoken, spoken);
          else if (state.dialogueMode && savedTarget && savedTarget.id === 'ogInput') {
            var form = document.getElementById('ogComposer');
            if (form) form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
          }
        }
      };
      try { rec.start(); } catch (e) { stopListening(true); }
    }
    launch(state.speechLang || 'en-NG', false);
    return true;
  }

  var NAV_ROUTES = [
    { keys: ['home', 'main page', 'homepage'], url: 'index.html', label: 'Library Home' },
    { keys: ['catalogue', 'catalog', 'search books', 'opac', 'find books'], url: 'search.html', label: 'Catalogue and Search' },
    { keys: ['database', 'databases', 'e-database', 'subscribed'], url: 'databases.html', label: 'Subscribed E-Databases' },
    { keys: ['ogbon', 'ai assistant', 'ask ai', 'study coach'], url: 'ogbon.html', label: 'Ogbon AI Assistant' },
    { keys: ['publish', 'journal', 'journals', 'accredited', 'scopus', 'ajol'], url: 'journals-accredited.html', label: 'Where to Publish' },
    { keys: ['open educational', 'oer', 'textbooks'], url: 'oer.html', label: 'Open Educational Resources' },
    { keys: ['service', 'services', 'multimedia', 'studio', 'learning commons', 'makerspace'], url: 'services.html', label: 'Services and Spaces' },
    { keys: ['accessibility', 'disability', 'inclusion'], url: 'accessibility.html', label: 'Accessibility and Inclusion' },
    { keys: ['about', 'librarian', 'welcome'], url: 'about.html', label: 'About the Library' },
    { keys: ['department', 'departments', 'units'], url: 'departments.html', label: 'Departments and Units' },
    { keys: ['faculty libraries', 'college libraries', 'libraries'], url: 'libraries.html', label: 'Faculty and College Libraries' },
    { keys: ['news', 'events', 'notices'], url: 'news.html', label: 'News and Notices' },
    { keys: ['archive', 'archives', 'gandhi'], url: 'archives.html', label: 'University Archives' },
    { keys: ['museum', 'artefacts'], url: 'museum.html', label: 'Library Museum' },
    { keys: ['help', 'faq'], url: 'help.html', label: 'Help and FAQs' },
    { keys: ['contact', 'map'], url: 'contact.html', label: 'Contact the Library' },
    { keys: ['sign in', 'login', 'register', 'account'], url: 'login.html', label: 'Patron Sign In' }
  ];

  function activateFullDialogue(announceWelcome) {
    state.enabled = true;
    state.dialogueMode = true;
    state.autoReadAI = true;
    saveState();
    applyAllSettings();
    closeDropdown();
    openDialogueCard(true);
    if (announceWelcome) {
      speak(
        'I am listening. I am your University of Lagos Library voice assistant. ' +
        'Say read out commands to hear every voice command and what it does, ' +
        'or tell me what you need, such as search for a book, ask Ogbon AI, open databases, or read this page.',
        { listenAfter: true }
      );
    } else {
      startVoiceListening('dialogue');
    }
  }

  function deactivateDialogue(sayBye) {
    state.dialogueMode = false;
    saveState();
    applyAllSettings();
    stopListening(true);
    if (sayBye) speak('Voice dialogue turned off. Open the Accessibility menu in the top bar anytime to turn it back on.', { listenAfter: false });
    openDialogueCard(false);
    updateDialogueUI();
  }

  function executeVoiceCommand(rawTranscript) {
    var raw = String(rawTranscript || '').trim();
    var cmd = raw.toLowerCase().replace(/[.,!?]+/g, '').replace(/\s+/g, ' ').trim();
    if (!cmd) return;
    appendDialogueLog('You', raw);
    idleSilenceRetries = 0;

    if (/^(listen|listening|hey library|start|start listening|wake up|help me)$/.test(cmd)) { activateFullDialogue(true); return; }
    if (/^(stop listening|exit voice|turn off voice|goodbye|bye|close dialogue)$/.test(cmd)) { deactivateDialogue(true); return; }
    if (/read out command|read command|list command|all command|voice command|what can i say|voice help/.test(cmd)) { readOutAllCommands(); return; }

    var askMatch = cmd.match(/^(?:ask ogbon|ask ai|hey ogbon|ogbon)\s+(.+)$/i);
    if (askMatch && askMatch[1]) {
      var q = askMatch[1].trim();
      var ogInput = document.getElementById('ogInput');
      var ogForm = document.getElementById('ogComposer');
      if (ogInput && ogForm) {
        ogInput.value = q;
        ogInput.dispatchEvent(new Event('input', { bubbles: true }));
        speak('Sending your question to Ogbon AI.', { listenAfter: false });
        ogForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      } else {
        isNavigatingAway = true;
        speak('Opening Ogbon AI to answer your question.', { onEnd: function () { window.location.href = 'ogbon.html?q=' + encodeURIComponent(q); } });
      }
      return;
    }

    var searchMatch = cmd.match(/^(?:search for|search|find books on|find|look up)\s+(.+)$/i);
    if (searchMatch && searchMatch[1]) {
      var term = searchMatch[1].trim();
      isNavigatingAway = true;
      speak('Searching the library catalogue for ' + term + '.', { onEnd: function () { window.location.href = 'search.html?q=' + encodeURIComponent(term); } });
      return;
    }

    if (/^(where am i|summarize page|summarise page|page summary)/.test(cmd)) { summarizeCurrentPage(); return; }
    if (/^(read page|read this page|read aloud|start reading)/.test(cmd)) { readPageAloud(); return; }
    if (/^(stop reading|stop speaking|be quiet|silence|mute|stop)$/.test(cmd)) { stopSpeaking(false); if (state.dialogueMode) scheduleListenBack(500); return; }
    if (/^pause/.test(cmd)) { if (synthSupported && window.speechSynthesis.speaking) window.speechSynthesis.pause(); return; }
    if (/^resume/.test(cmd)) { if (synthSupported && window.speechSynthesis.paused) window.speechSynthesis.resume(); return; }
    if (/^(scroll down|page down)/.test(cmd)) { window.scrollBy({ top: Math.round(window.innerHeight * 0.72), behavior: state.reduceMotion ? 'auto' : 'smooth' }); speak('Scrolled down.', { listenAfter: state.dialogueMode }); return; }
    if (/^(scroll up|page up)/.test(cmd)) { window.scrollBy({ top: -Math.round(window.innerHeight * 0.72), behavior: state.reduceMotion ? 'auto' : 'smooth' }); speak('Scrolled up.', { listenAfter: state.dialogueMode }); return; }
    if (/^(top of page|go to top|back to top)/.test(cmd)) { window.scrollTo({ top: 0, behavior: state.reduceMotion ? 'auto' : 'smooth' }); speak('Top of page.', { listenAfter: state.dialogueMode }); return; }
    if (/^(go back|previous page|back)$/.test(cmd)) { isNavigatingAway = true; speak('Going back.', { onEnd: function () { window.history.back(); } }); return; }
    if (/visually impaired|blind mode/.test(cmd)) { enableVisuallyImpairedPreset(); return; }
    if (/high contrast|yellow contrast/.test(cmd)) { setSetting('contrast', 'hc-yellow'); speak('High contrast yellow on black enabled.', { listenAfter: state.dialogueMode }); return; }
    if (/dark mode|white on black/.test(cmd)) { setSetting('contrast', 'hc-white'); speak('White on black contrast enabled.', { listenAfter: state.dialogueMode }); return; }
    if (/normal contrast|default colors/.test(cmd)) { setSetting('contrast', 'default'); speak('Default contrast restored.', { listenAfter: state.dialogueMode }); return; }
    if (/bigger text|larger text|zoom in/.test(cmd)) {
      var sc = [100, 115, 130, 150];
      var ni = Math.min(sc.length - 1, Math.max(0, sc.indexOf(Number(state.fontScale))) + 1);
      setSetting('fontScale', sc[ni]); speak('Text size set to ' + sc[ni] + ' percent.', { listenAfter: state.dialogueMode }); return;
    }
    if (/smaller text|zoom out/.test(cmd)) {
      var sc2 = [100, 115, 130, 150];
      var pi = Math.max(0, sc2.indexOf(Number(state.fontScale)) - 1);
      setSetting('fontScale', sc2[pi]); speak('Text size set to ' + sc2[pi] + ' percent.', { listenAfter: state.dialogueMode }); return;
    }
    if (/dyslexia/.test(cmd)) { setSetting('dyslexia', !state.dyslexia); speak('Dyslexia reading mode ' + (state.dyslexia ? 'enabled.' : 'disabled.'), { listenAfter: state.dialogueMode }); return; }
    if (/reset settings|reset accessibility/.test(cmd)) { resetAllSettings(); return; }
    if (/^(voice type|dictate)/.test(cmd)) { startDictation(); return; }

    for (var i = 0; i < NAV_ROUTES.length; i++) {
      for (var k = 0; k < NAV_ROUTES[i].keys.length; k++) {
        if (cmd.indexOf(NAV_ROUTES[i].keys[k]) !== -1) {
          isNavigatingAway = true;
          var destUrl = NAV_ROUTES[i].url;
          speak('Opening ' + NAV_ROUTES[i].label + '.', { onEnd: function () { window.location.href = destUrl; } });
          return;
        }
      }
    }

    var onOg = document.getElementById('ogInput');
    var onOgForm = document.getElementById('ogComposer');
    if (onOg && onOgForm && raw.split(/\s+/).length >= 3) {
      onOg.value = raw;
      onOg.dispatchEvent(new Event('input', { bubbles: true }));
      speak('Asking Ogbon AI.', { listenAfter: false });
      onOgForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      return;
    }

    speak('Command not recognized. Say read out commands to hear all available options.', { listenAfter: state.dialogueMode });
  }

  function startVoiceListening(mode) {
    mode = mode || 'dialogue';
    if (!SpeechRec) { showHud('Voice recognition requires Chrome, Edge, or Safari over HTTPS.', 4000); return false; }
    if (isSpeakingNow || isReadingPage) stopSpeaking(true);
    if (recMode === mode && activeRec) return true;
    stopListening(true);
    recMode = mode;

    function launchCmd(langToUse, retried) {
      var rec = createRecognizer(langToUse);
      activeRec = rec;
      var heardFinal = '';
      var hadError = false;
      rec.onstart = function () {
        playChime('start');
        updateVoiceButtonsUI();
        updateDialogueUI('Listening...');
        showHud('Listening... Say "Read out commands", "Read page", or "Ask Ogbon ...".', 0, true);
      };
      rec.onresult = function (event) {
        var interim = '';
        for (var i = event.resultIndex; i < event.results.length; i++) {
          var t = event.results[i][0].transcript;
          if (event.results[i].isFinal) heardFinal += t + ' ';
          else interim += t;
        }
        var liveTxt = (heardFinal + interim).trim();
        showHud('Heard: "' + liveTxt + '"', 0, true);
        updateDialogueUI('Hearing: "' + liveTxt + '"');
      };
      rec.onerror = function (ev) {
        hadError = true;
        if (!retried && ev && ev.error === 'language-not-supported' && langToUse !== 'en-US') { launchCmd('en-US', true); return; }
        if (ev && ev.error === 'not-allowed') {
          stopListening(true);
          state.dialogueMode = false;
          saveState();
          showHud('Microphone access blocked. Allow microphone permission in your browser.', 5000);
          return;
        }
        if (ev && ev.error === 'no-speech') {
          stopListening(true);
          if (state.dialogueMode && idleSilenceRetries < 2) {
            idleSilenceRetries++;
            scheduleListenBack(450);
          } else if (state.dialogueMode) {
            idleSilenceRetries = 0;
            updateDialogueUI('Ready (press Alt+V or Speak Now)');
          }
          return;
        }
        stopListening(true);
      };
      rec.onend = function () {
        var finalCmd = heardFinal.trim();
        stopListening(false);
        if (finalCmd) executeVoiceCommand(finalCmd);
        else if (!hadError && state.dialogueMode && idleSilenceRetries < 2) {
          idleSilenceRetries++;
          scheduleListenBack(450);
        }
      };
      try { rec.start(); } catch (e) { stopListening(true); }
    }
    launchCmd(state.speechLang || 'en-NG', false);
    return true;
  }

  function toggleVoiceCommands() {
    if (recMode === 'dialogue' || state.dialogueMode) {
      deactivateDialogue(false);
      return false;
    }
    activateFullDialogue(true);
    return true;
  }

  /* ---------------- Visual & CSS Application ---------------- */
  function applyAllSettings() {
    var root = document.documentElement;
    root.classList.remove('ua-hc-yellow', 'ua-hc-white', 'ua-sepia', 'ua-mono');
    if (state.contrast === 'hc-yellow') root.classList.add('ua-hc-yellow');
    else if (state.contrast === 'hc-white') root.classList.add('ua-hc-white');
    else if (state.contrast === 'sepia') root.classList.add('ua-sepia');
    else if (state.contrast === 'mono') root.classList.add('ua-mono');

    root.classList.remove('ua-fs-115', 'ua-fs-130', 'ua-fs-150');
    if (Number(state.fontScale) === 115) root.classList.add('ua-fs-115');
    else if (Number(state.fontScale) === 130) root.classList.add('ua-fs-130');
    else if (Number(state.fontScale) === 150) root.classList.add('ua-fs-150');

    root.classList.toggle('ua-dyslexia', !!state.dyslexia);
    root.classList.toggle('ua-highlight-links', !!state.highlightLinks);
    root.classList.toggle('ua-reduce-motion', !!state.reduceMotion);
    root.classList.toggle('ua-large-targets', !!state.largeTargets);
    root.classList.toggle('ua-reading-guide-on', !!state.readingGuide);

    syncMenuControls();
    updateTriggerBadge();
    updateDialogueUI();
  }

  function setSetting(key, value) {
    state[key] = value;
    state.enabled = hasAnyActiveSetting();
    saveState();
    applyAllSettings();
    try { window.dispatchEvent(new CustomEvent('unilag-a11y-changed', { detail: { key: key, value: value, state: state } })); } catch (e) { }
  }

  function enableVisuallyImpairedPreset() {
    state.enabled = true;
    state.contrast = 'hc-yellow';
    state.fontScale = 130;
    state.highlightLinks = true;
    state.reduceMotion = true;
    state.largeTargets = true;
    state.screenReaderHover = true;
    state.autoReadAI = true;
    state.dialogueMode = true;
    saveState();
    applyAllSettings();
    closeDropdown();
    openDialogueCard(true);
    speak(
      'Visually Impaired Mode is now active. Yellow on black high contrast, 130 percent text, focus narration, and two-way voice dialogue are enabled. ' +
      'Say read out commands to hear all voice commands, or tell me what you need.',
      { listenAfter: true }
    );
  }

  function resetAllSettings() {
    for (var k in DEFAULTS) {
      if (Object.prototype.hasOwnProperty.call(DEFAULTS, k)) state[k] = DEFAULTS[k];
    }
    saveState();
    applyAllSettings();
    stopSpeaking(true);
    stopListening(true);
    openDialogueCard(false);
    hideHud();
    announce('Accessibility settings reset.');
  }

  /* ---------------- Hover / Focus Narration (only when enabled) ---------------- */
  var hoverTimer = null;
  var lastSpokenNode = null;
  function handleHoverOrFocus(el) {
    if (!state.screenReaderHover || isReadingPage || isSpeakingNow || recMode) return;
    if (!el || el === lastSpokenNode) return;
    var target = el.closest('a, button, input, textarea, select, h1, h2, h3, h4, [role="button"]');
    if (!target || target === lastSpokenNode || target.closest('#ua-dd-menu, #unilag-a11y-dialogue')) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(function () {
      if (!state.screenReaderHover || isReadingPage || isSpeakingNow || recMode) return;
      var label = target.getAttribute('aria-label') || cleanTextForSpeech(target.innerText || target.textContent || '');
      if (!label && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)) label = getFieldLabel(target);
      label = label.slice(0, 120);
      if (label) {
        lastSpokenNode = target;
        speak((target.tagName === 'A' ? 'Link: ' : target.tagName === 'BUTTON' ? 'Button: ' : '') + label, { logToDialogue: false, listenAfter: false });
      }
    }, 260);
  }

  /* ---------------- UI: Clean Topbar Dropdown + Optional Dialogue Card (ONLY shown when Voice Dialogue is ON) ---------------- */
  var ddWrap = null;
  var ddTrigger = null;
  var ddMenu = null;
  var hudEl = null;
  var hudTextEl = null;
  var hudStopBtn = null;
  var hudTimer = null;
  var dialogueEl = null;
  var dialogueStatusEl = null;
  var dialogueLogEl = null;
  var guideEl = null;

  function showHud(text, durationMs, showStop) {
    if (!hudEl || !hudTextEl) return;
    clearTimeout(hudTimer);
    hudTextEl.textContent = text;
    if (hudStopBtn) hudStopBtn.style.display = showStop ? 'inline-flex' : 'none';
    hudEl.classList.add('open');
    if (durationMs && durationMs > 0) hudTimer = setTimeout(function () { hideHud(); }, durationMs);
  }
  function hideHud() {
    clearTimeout(hudTimer);
    if (hudEl) hudEl.classList.remove('open');
  }

  function appendDialogueLog(speaker, text) {
    if (!dialogueLogEl || !text) return;
    var row = document.createElement('div');
    row.className = 'ua-dlg-msg ' + (speaker === 'You' ? 'user' : 'bot');
    row.innerHTML = '<strong>' + speaker + ':</strong> ' + String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    dialogueLogEl.appendChild(row);
    while (dialogueLogEl.children.length > 14) dialogueLogEl.removeChild(dialogueLogEl.firstChild);
    dialogueLogEl.scrollTop = dialogueLogEl.scrollHeight;
  }

  function openDialogueCard(open) {
    if (!dialogueEl) return;
    dialogueEl.classList.toggle('open', !!open);
    updateDialogueUI();
  }

  function updateDialogueUI(customStatus) {
    if (!dialogueStatusEl) return;
    if (customStatus) dialogueStatusEl.textContent = customStatus;
    else if (recMode === 'dialogue') dialogueStatusEl.textContent = 'Listening...';
    else if (isSpeakingNow) dialogueStatusEl.textContent = 'Speaking...';
    else if (state.dialogueMode) dialogueStatusEl.textContent = 'Ready (press Alt+V or Speak Now)';
    else dialogueStatusEl.textContent = 'Paused';
    var spBtn = document.getElementById('uaDlgSpeakBtn');
    if (spBtn) {
      var live = recMode === 'dialogue';
      spBtn.classList.toggle('is-live', live);
      spBtn.textContent = live ? 'Listening...' : 'Speak Now';
    }
  }

  function updateTriggerBadge() {
    if (!ddTrigger) return;
    var active = hasAnyActiveSetting();
    ddTrigger.classList.toggle('is-active', active);
    var dot = ddTrigger.querySelector('.ua-dd-dot');
    if (dot) dot.style.display = active ? 'inline-block' : 'none';
  }

  function updateVoiceButtonsUI() {
    var btn = document.getElementById('uaCmdBtn');
    if (btn) {
      var on = !!(recMode === 'dialogue' || state.dialogueMode);
      btn.classList.toggle('is-live', on);
      btn.textContent = on ? 'Turn Off Voice Dialogue' : 'Start Two-Way Voice Dialogue';
    }
  }

  function updateReadButtonsUI() {
    var btn = document.getElementById('uaReadBtn');
    if (btn) {
      btn.classList.toggle('is-live', isReadingPage);
      btn.textContent = isReadingPage ? 'Stop Reading Page' : 'Read Page Aloud';
    }
  }

  function syncMenuControls() {
    if (!ddMenu) return;
    var master = document.getElementById('uaMasterViToggle');
    if (master) master.checked = !!(state.contrast === 'hc-yellow' && Number(state.fontScale) >= 130 && state.dialogueMode);

    Array.prototype.forEach.call(ddMenu.querySelectorAll('[data-ua-contrast]'), function (b) {
      var on = state.contrast === b.getAttribute('data-ua-contrast');
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    Array.prototype.forEach.call(ddMenu.querySelectorAll('[data-ua-fs]'), function (b) {
      var on = Number(state.fontScale) === Number(b.getAttribute('data-ua-fs'));
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    var map = [
      ['uaTglScreenReader', 'screenReaderHover'],
      ['uaTglAutoReadAI', 'autoReadAI'],
      ['uaTglDyslexia', 'dyslexia'],
      ['uaTglLinks', 'highlightLinks'],
      ['uaTglGuide', 'readingGuide'],
      ['uaTglMotion', 'reduceMotion'],
      ['uaTglTargets', 'largeTargets']
    ];
    map.forEach(function (p) {
      var el = document.getElementById(p[0]);
      if (el) el.checked = !!state[p[1]];
    });
    var rateEl = document.getElementById('uaRateSelect');
    if (rateEl) rateEl.value = String(state.speechRate);
    var langEl = document.getElementById('uaLangSelect');
    if (langEl) langEl.value = String(state.speechLang);
  }

  function populateVoicesDropdown() {
    var sel = document.getElementById('uaVoiceSelect');
    if (!sel || !synthSupported) return;
    var voices = (window.speechSynthesis.getVoices() || []).filter(function (v) { return /^en/i.test(v.lang || ''); });
    voices.sort(function (a, b) { return scoreFemaleVoice(b) - scoreFemaleVoice(a); });
    if (!voices.length) return;
    var bestAuto = pickFemaleVoice();
    sel.innerHTML = '<option value="">Auto female (' + (bestAuto ? bestAuto.name.slice(0, 24) : 'Default') + ')</option>' + voices.map(function (v) {
      var s = (v.name === state.voiceName) ? ' selected' : '';
      return '<option value="' + v.name.replace(/"/g, '&quot;') + '"' + s + '>' + v.name + '</option>';
    }).join('');
  }

  function openDropdown() {
    if (!ddWrap || !ddTrigger) return;
    ddWrap.classList.add('open');
    ddTrigger.setAttribute('aria-expanded', 'true');
    populateVoicesDropdown();
    syncMenuControls();
  }
  function closeDropdown() {
    if (!ddWrap || !ddTrigger) return;
    ddWrap.classList.remove('open');
    ddTrigger.setAttribute('aria-expanded', 'false');
  }
  function toggleDropdown() {
    if (ddWrap && ddWrap.classList.contains('open')) closeDropdown();
    else openDropdown();
  }

  function injectStyles() {
    var css = [
      '.ua-sr-only{position:absolute!important;width:1px!important;height:1px!important;padding:0!important;margin:-1px!important;overflow:hidden!important;clip:rect(0,0,0,0)!important;white-space:nowrap!important;border:0!important;}',
      '.ua-skip-link{position:fixed;top:-90px;left:16px;z-index:10050;background:#6C0000;color:#fff;padding:10px 16px;border-radius:8px;font-family:"Inter",system-ui,sans-serif;font-size:14px;font-weight:500;text-decoration:none;border:1px solid rgba(246,242,233,0.35);transition:top .16s cubic-bezier(0.22,1,0.36,1);}',
      '.ua-skip-link:focus{top:12px;outline:3px solid #FFD400;outline-offset:2px;}',

      /* Clean Topbar Accessibility Dropdown */
      '.ua-dd-wrap{position:relative;display:inline-flex;align-items:center;}',
      '.ua-dd-trigger{display:inline-flex;align-items:center;gap:5px;color:inherit;font:inherit;letter-spacing:inherit;text-transform:inherit;padding:4px 6px;border-radius:6px;cursor:pointer;transition:color .16s ease,background .16s ease;}',
      '.ua-dd-trigger:hover,.ua-dd-wrap.open .ua-dd-trigger{color:#F7E5AE;background:rgba(255,255,255,0.08);}',
      '.ua-dd-trigger.is-active{color:#F7E5AE;}',
      '.ua-dd-dot{display:none;width:6px;height:6px;border-radius:50%;background:#C59B27;}',
      '.ua-dd-chev{width:11px;height:11px;opacity:0.75;transition:transform .18s cubic-bezier(0.22,1,0.36,1);}',
      '.ua-dd-wrap.open .ua-dd-chev{transform:rotate(180deg);}',
      '#ua-dd-menu{position:absolute;top:calc(100% + 8px);right:0;width:min(340px,calc(100vw - 24px));max-height:min(80vh,580px);overflow-y:auto;background:#FDFBF7;color:#1F1B16;border:1px solid rgba(31,27,22,0.14);border-radius:12px;box-shadow:0 16px 40px rgba(31,27,22,0.18);padding:16px;display:none;flex-direction:column;gap:14px;z-index:9998;font-family:"Inter",system-ui,sans-serif;text-transform:none;letter-spacing:0;font-size:13px;line-height:1.45;}',
      '.ua-dd-wrap.open #ua-dd-menu{display:flex;}',
      '.ua-dd-head{display:flex;align-items:center;justify-content:space-between;padding-bottom:10px;border-bottom:1px solid rgba(31,27,22,0.1);}',
      '.ua-dd-head strong{font-size:14px;font-weight:600;color:#1F1B16;}',
      '.ua-dd-close{width:26px;height:26px;border-radius:6px;color:#5E554A;display:grid;place-items:center;font-size:16px;cursor:pointer;}',
      '.ua-dd-close:hover{background:#EFE9DF;color:#1F1B16;}',
      '.ua-master-row{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:10px 12px;border-radius:8px;background:#F7F4EE;border:1px solid rgba(31,27,22,0.1);cursor:pointer;}',
      '.ua-master-row b{display:block;font-size:13px;font-weight:600;color:#1F1B16;}',
      '.ua-master-row small{display:block;font-size:11.5px;color:#5E554A;margin-top:2px;}',
      '.ua-master-row input{width:18px;height:18px;accent-color:#6C0000;flex-shrink:0;cursor:pointer;}',
      '.ua-sec{display:flex;flex-direction:column;gap:8px;padding-top:10px;border-top:1px solid rgba(31,27,22,0.08);}',
      '.ua-sec-label{font-size:11.5px;font-weight:500;color:#7B7266;}',
      '.ua-btn-stack{display:grid;gap:6px;}',
      '.ua-act-btn{width:100%;padding:8px 12px;border-radius:8px;background:#6C0000;color:#FDFBF7;font-size:12.5px;font-weight:500;text-align:left;cursor:pointer;transition:background .15s ease;}',
      '.ua-act-btn:hover{background:#520000;}',
      '.ua-act-btn.alt{background:#F7F4EE;color:#1F1B16;border:1px solid rgba(31,27,22,0.12);}',
      '.ua-act-btn.alt:hover{background:#EFE9DF;}',
      '.ua-act-btn.is-live{background:#B91C1C!important;color:#fff!important;border-color:#B91C1C!important;}',
      '.ua-chip-row{display:flex;flex-wrap:wrap;gap:6px;}',
      '.ua-chip{flex:1;min-width:64px;padding:6px 8px;border-radius:6px;background:#F7F4EE;color:#1F1B16;border:1px solid rgba(31,27,22,0.12);font-size:12px;font-weight:500;text-align:center;cursor:pointer;}',
      '.ua-chip.active{background:#6C0000;color:#FDFBF7;border-color:#6C0000;}',
      '.ua-tgl{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12.5px;color:#1F1B16;cursor:pointer;}',
      '.ua-tgl input{width:16px;height:16px;accent-color:#6C0000;cursor:pointer;}',
      '.ua-sel-grid{display:grid;grid-template-columns:1fr 1fr;gap:8px;}',
      '.ua-sel-grid label{display:flex;flex-direction:column;gap:4px;font-size:11.5px;color:#5E554A;}',
      '.ua-sel-grid select,.ua-voice-sel{padding:6px 8px;border-radius:6px;border:1px solid rgba(31,27,22,0.16);background:#fff;color:#1F1B16;font-size:12px;width:100%;}',
      '.ua-dd-foot{display:flex;align-items:center;justify-content:space-between;gap:8px;padding-top:10px;border-top:1px solid rgba(31,27,22,0.1);font-size:12px;}',
      '.ua-dd-foot a{color:#6C0000;font-weight:500;}',
      '.ua-dd-foot button{color:#5E554A;font-weight:500;cursor:pointer;}',
      '.ua-dd-foot button:hover{color:#6C0000;}',

      /* Optional Voice Dialogue Card (ONLY visible when user explicitly turns Voice Dialogue ON) */
      '#unilag-a11y-dialogue{position:fixed;left:20px;bottom:20px;width:min(360px,calc(100vw - 32px));max-height:460px;background:#1F1B16;color:#F7F4EE;border:1px solid rgba(247,244,238,0.16);border-radius:12px;box-shadow:0 16px 40px rgba(0,0,0,0.28);display:none;flex-direction:column;overflow:hidden;z-index:9997;font-family:"Inter",system-ui,sans-serif;}',
      '#unilag-a11y-dialogue.open{display:flex;}',
      '.ua-dlg-head{background:#6C0000;padding:12px 14px;display:flex;align-items:center;justify-content:space-between;gap:8px;}',
      '.ua-dlg-head strong{font-size:14px;font-weight:600;color:#fff;display:block;}',
      '.ua-dlg-status{font-family:"IBM Plex Mono",monospace;font-size:11px;color:rgba(247,244,238,0.82);display:block;margin-top:2px;}',
      '.ua-dlg-log{padding:12px 14px;overflow-y:auto;display:flex;flex-direction:column;gap:8px;max-height:200px;}',
      '.ua-dlg-msg{font-size:12.5px;line-height:1.5;padding:8px 10px;border-radius:8px;}',
      '.ua-dlg-msg.user{background:#6C0000;color:#fff;align-self:flex-end;max-width:88%;}',
      '.ua-dlg-msg.bot{background:#2A241E;color:#F7F4EE;align-self:flex-start;max-width:94%;}',
      '.ua-dlg-actions{padding:10px 14px;display:grid;grid-template-columns:1fr 1fr;gap:6px;border-top:1px solid rgba(247,244,238,0.1);}',
      '.ua-dlg-btn{padding:8px 10px;border-radius:8px;border:1px solid rgba(247,244,238,0.18);background:#2A241E;color:#F7F4EE;font-size:12px;font-weight:500;cursor:pointer;}',
      '.ua-dlg-btn.primary{background:#6C0000;color:#fff;border-color:#6C0000;grid-column:span 2;}',
      '.ua-dlg-btn.is-live{background:#B91C1C!important;border-color:#B91C1C!important;}',

      /* Live Voice Status HUD (only visible during active listening/reading feedback) */
      '#unilag-a11y-hud{position:fixed;left:50%;bottom:20px;transform:translateX(-50%);z-index:10020;background:#1F1B16;color:#F7F4EE;border:1px solid rgba(247,244,238,0.2);border-radius:10px;padding:10px 14px;display:none;align-items:center;gap:12px;max-width:min(92vw,540px);box-shadow:0 12px 30px rgba(0,0,0,0.28);font-family:"Inter",system-ui,sans-serif;font-size:13px;}',
      '#unilag-a11y-hud.open{display:flex;}',
      '#ua-hud-stop{background:#B91C1C;color:#fff;border:none;border-radius:6px;padding:4px 10px;font-size:11.5px;font-weight:500;cursor:pointer;flex-shrink:0;}',

      /* Visual Modes (only active when user enables them) */
      'html.ua-fs-115{font-size:115%!important;}',
      'html.ua-fs-130{font-size:130%!important;}',
      'html.ua-fs-150{font-size:148%!important;}',
      'html.ua-hc-yellow,html.ua-hc-yellow body,html.ua-hc-yellow main,html.ua-hc-yellow section,html.ua-hc-yellow header,html.ua-hc-yellow footer,html.ua-hc-yellow aside,html.ua-hc-yellow .topbar,html.ua-hc-yellow .site-head,html.ua-hc-yellow .auth-card,html.ua-hc-yellow .og-sidebar,html.ua-hc-yellow .og-chat-card,html.ua-hc-yellow .og-msg,html.ua-hc-yellow .drawer,html.ua-hc-yellow .nav-dd,html.ua-hc-yellow #ua-dd-menu{background:#000!important;background-color:#000!important;color:#FFE600!important;border-color:#FFE600!important;box-shadow:none!important;}',
      'html.ua-hc-yellow p,html.ua-hc-yellow span,html.ua-hc-yellow li,html.ua-hc-yellow h1,html.ua-hc-yellow h2,html.ua-hc-yellow h3,html.ua-hc-yellow h4,html.ua-hc-yellow label,html.ua-hc-yellow strong,html.ua-hc-yellow small,html.ua-hc-yellow div{color:#FFE600!important;}',
      'html.ua-hc-yellow a{color:#00F0FF!important;text-decoration:underline!important;}',
      'html.ua-hc-yellow button,html.ua-hc-yellow .btn{background:#FFE600!important;color:#000!important;border:2px solid #FFE600!important;font-weight:600!important;}',
      'html.ua-hc-yellow input,html.ua-hc-yellow textarea,html.ua-hc-yellow select{background:#111!important;color:#FFE600!important;border:2px solid #FFE600!important;}',
      'html.ua-hc-white,html.ua-hc-white body,html.ua-hc-white main,html.ua-hc-white section,html.ua-hc-white header,html.ua-hc-white footer,html.ua-hc-white .topbar,html.ua-hc-white .site-head,html.ua-hc-white #ua-dd-menu{background:#0B0B0B!important;background-color:#0B0B0B!important;color:#FFFFFF!important;border-color:#FFFFFF!important;}',
      'html.ua-hc-white p,html.ua-hc-white span,html.ua-hc-white li,html.ua-hc-white h1,html.ua-hc-white h2,html.ua-hc-white h3,html.ua-hc-white label,html.ua-hc-white strong,html.ua-hc-white div{color:#FFFFFF!important;}',
      'html.ua-hc-white a{color:#7DD3FC!important;text-decoration:underline!important;}',
      'html.ua-sepia body{filter:sepia(0.24) contrast(0.96);}',
      'html.ua-mono body{filter:grayscale(1) contrast(1.06);}',
      'html.ua-dyslexia body,html.ua-dyslexia p,html.ua-dyslexia li,html.ua-dyslexia a,html.ua-dyslexia span,html.ua-dyslexia button,html.ua-dyslexia input,html.ua-dyslexia textarea{font-family:Verdana,Arial,Helvetica,sans-serif!important;letter-spacing:0.06em!important;word-spacing:0.14em!important;line-height:1.85!important;}',
      'html.ua-highlight-links a{text-decoration:underline!important;text-underline-offset:3px!important;}',
      'html.ua-highlight-links :focus-visible{outline:3px solid #FFD400!important;outline-offset:3px!important;}',
      'html.ua-reduce-motion *,html.ua-reduce-motion *::before,html.ua-reduce-motion *::after{animation-duration:0.001ms!important;transition-duration:0.001ms!important;scroll-behavior:auto!important;}',
      'html.ua-large-targets a,html.ua-large-targets button,html.ua-large-targets input,html.ua-large-targets select{min-height:44px!important;}',
      '.ua-speaking-focus{outline:2px solid #B08A46!important;outline-offset:4px!important;background:rgba(176,138,70,0.14)!important;border-radius:6px!important;}',
      '.ua-dictating-field{outline:2px solid #B91C1C!important;}',
      '#ua-reading-guide{position:fixed;left:0;right:0;height:44px;top:40vh;pointer-events:none;z-index:9980;display:none;border-top:2px solid #B08A46;border-bottom:2px solid #B08A46;background:rgba(176,138,70,0.1);}',
      'html.ua-reading-guide-on #ua-reading-guide{display:block;}'
    ].join('\n');

    var st = document.createElement('style');
    st.id = 'unilag-a11y-styles';
    st.textContent = css;
    document.head.appendChild(st);
  }

  function buildDropdownHtml() {
    return [
      '<div class="ua-dd-head">',
      '  <strong>Accessibility &amp; Voice</strong>',
      '  <button type="button" class="ua-dd-close" id="uaDdClose" aria-label="Close accessibility menu">&times;</button>',
      '</div>',
      '<label class="ua-master-row">',
      '  <div><b>Visually Impaired &amp; Voice Mode</b><small>High-contrast yellow on black, 130% text &amp; female voice dialogue</small></div>',
      '  <input type="checkbox" id="uaMasterViToggle">',
      '</label>',
      '<div class="ua-sec">',
      '  <span class="ua-sec-label">Voice &amp; Narration</span>',
      '  <div class="ua-btn-stack">',
      '    <button type="button" class="ua-act-btn" id="uaCmdBtn">Start Two-Way Voice Dialogue</button>',
      '    <button type="button" class="ua-act-btn alt" id="uaListCmdsBtn">Read Out Voice Commands</button>',
      '    <button type="button" class="ua-act-btn alt" id="uaReadBtn">Read Page Aloud</button>',
      '    <button type="button" class="ua-act-btn alt" id="uaDictateBtn">Voice Type Active Field (Alt+D)</button>',
      '  </div>',
      '  <label class="ua-tgl"><span>Speak elements on focus/hover</span><input type="checkbox" id="uaTglScreenReader"></label>',
      '  <label class="ua-tgl"><span>Auto-read Ogbon AI replies</span><input type="checkbox" id="uaTglAutoReadAI"></label>',
      '  <div class="ua-sel-grid">',
      '    <label>Speed<select id="uaRateSelect"><option value="0.75">0.75x</option><option value="0.98">1.0x</option><option value="1.2">1.2x</option><option value="1.45">1.45x</option></select></label>',
      '    <label>Accent<select id="uaLangSelect"><option value="en-NG">English (Nigeria)</option><option value="en-GB">English (UK)</option><option value="en-US">English (US)</option></select></label>',
      '  </div>',
      '  <select id="uaVoiceSelect" class="ua-voice-sel" aria-label="Reader voice"><option value="">Auto female voice</option></select>',
      '</div>',
      '<div class="ua-sec">',
      '  <span class="ua-sec-label">Contrast &amp; Text Size</span>',
      '  <div class="ua-chip-row">',
      '    <button type="button" class="ua-chip" data-ua-contrast="default">Default</button>',
      '    <button type="button" class="ua-chip" data-ua-contrast="hc-yellow">Yellow/Black</button>',
      '    <button type="button" class="ua-chip" data-ua-contrast="hc-white">White/Black</button>',
      '    <button type="button" class="ua-chip" data-ua-contrast="sepia">Low Glare</button>',
      '  </div>',
      '  <div class="ua-chip-row">',
      '    <button type="button" class="ua-chip" data-ua-fs="100">100%</button>',
      '    <button type="button" class="ua-chip" data-ua-fs="115">115%</button>',
      '    <button type="button" class="ua-chip" data-ua-fs="130">130%</button>',
      '    <button type="button" class="ua-chip" data-ua-fs="150">150%</button>',
      '  </div>',
      '  <label class="ua-tgl"><span>Dyslexia-friendly spacing</span><input type="checkbox" id="uaTglDyslexia"></label>',
      '  <label class="ua-tgl"><span>Highlight links &amp; focus rings</span><input type="checkbox" id="uaTglLinks"></label>',
      '  <label class="ua-tgl"><span>Reading guide ruler</span><input type="checkbox" id="uaTglGuide"></label>',
      '  <label class="ua-tgl"><span>Reduce motion</span><input type="checkbox" id="uaTglMotion"></label>',
      '  <label class="ua-tgl"><span>Larger tap targets</span><input type="checkbox" id="uaTglTargets"></label>',
      '</div>',
      '<div class="ua-dd-foot">',
      '  <a href="accessibility.html">Accessibility Centre &rarr;</a>',
      '  <button type="button" id="uaResetBtn">Reset all</button>',
      '</div>'
    ].join('\n');
  }

  function mountUI() {
    injectStyles();
    ensureLiveRegions();

    // 1. Skip-to-main link (invisible until keyboard Tab focus)
    var mainEl = document.querySelector('main');
    if (mainEl && !mainEl.id) mainEl.id = 'main-content';
    if (mainEl && !document.querySelector('.ua-skip-link')) {
      var skip = document.createElement('a');
      skip.href = '#' + mainEl.id;
      skip.className = 'ua-skip-link';
      skip.textContent = 'Skip to main content';
      document.body.insertBefore(skip, document.body.firstChild);
    }

    // 2. Replace the existing "Accessibility" link in .topbar .tb-r with a clean dropdown toggle
    var tbR = document.querySelector('.topbar .tb-r');
    var existingA11yLink = tbR ? tbR.querySelector('a[href="accessibility.html"]') : null;
    ddWrap = document.createElement('div');
    ddWrap.className = 'ua-dd-wrap';
    ddWrap.id = 'ua-dd-wrap';

    ddTrigger = document.createElement('button');
    ddTrigger.type = 'button';
    ddTrigger.className = 'ua-dd-trigger';
    ddTrigger.id = 'ua-dd-trigger';
    ddTrigger.setAttribute('aria-expanded', 'false');
    ddTrigger.setAttribute('aria-haspopup', 'true');
    ddTrigger.setAttribute('aria-controls', 'ua-dd-menu');
    ddTrigger.innerHTML =
      '<span class="ua-dd-dot" aria-hidden="true"></span>' +
      '<span>Accessibility</span>' +
      '<svg class="ua-dd-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>';

    ddMenu = document.createElement('div');
    ddMenu.id = 'ua-dd-menu';
    ddMenu.setAttribute('role', 'dialog');
    ddMenu.setAttribute('aria-label', 'Accessibility and Voice Controls');
    ddMenu.innerHTML = buildDropdownHtml();

    ddWrap.appendChild(ddTrigger);
    ddWrap.appendChild(ddMenu);

    if (existingA11yLink && existingA11yLink.parentNode) {
      existingA11yLink.parentNode.replaceChild(ddWrap, existingA11yLink);
    } else if (tbR) {
      var dotSep = document.createElement('span');
      dotSep.className = 'dot';
      tbR.insertBefore(ddWrap, tbR.firstChild);
      tbR.insertBefore(dotSep, ddWrap.nextSibling);
    }

    // 3. Reading guide & HUD & Voice Dialogue card (hidden unless active)
    guideEl = document.createElement('div');
    guideEl.id = 'ua-reading-guide';
    guideEl.setAttribute('aria-hidden', 'true');
    document.body.appendChild(guideEl);
    window.addEventListener('mousemove', function (e) {
      if (state.readingGuide && guideEl) guideEl.style.top = Math.max(0, e.clientY - 22) + 'px';
    }, { passive: true });

    hudEl = document.createElement('div');
    hudEl.id = 'unilag-a11y-hud';
    hudEl.setAttribute('role', 'status');
    hudEl.innerHTML = '<span id="ua-hud-text"></span><button type="button" id="ua-hud-stop">Stop</button>';
    document.body.appendChild(hudEl);
    hudTextEl = document.getElementById('ua-hud-text');
    hudStopBtn = document.getElementById('ua-hud-stop');
    hudStopBtn.addEventListener('click', function () { stopListening(false); stopSpeaking(false); });

    dialogueEl = document.createElement('div');
    dialogueEl.id = 'unilag-a11y-dialogue';
    dialogueEl.setAttribute('role', 'dialog');
    dialogueEl.setAttribute('aria-label', 'UNILAG Library Voice Assistant');
    dialogueEl.innerHTML = [
      '<div class="ua-dlg-head">',
      '  <div><strong>UNILAG Voice Assistant</strong><span class="ua-dlg-status" id="uaDlgStatus">Ready</span></div>',
      '  <button type="button" class="ua-dd-close" style="color:#fff" id="uaDlgClose" aria-label="Close voice assistant">&times;</button>',
      '</div>',
      '<div class="ua-dlg-log" id="uaDlgLog" aria-live="polite">',
      '  <div class="ua-dlg-msg bot"><strong>Assistant:</strong> Say &ldquo;Read out commands&rdquo; or tell me what you need.</div>',
      '</div>',
      '<div class="ua-dlg-actions">',
      '  <button type="button" class="ua-dlg-btn primary" id="uaDlgSpeakBtn">Speak Now</button>',
      '  <button type="button" class="ua-dlg-btn" id="uaDlgCmdsBtn">Read Commands</button>',
      '  <button type="button" class="ua-dlg-btn" id="uaDlgReadPageBtn">Read Page</button>',
      '  <button type="button" class="ua-dlg-btn" id="uaDlgEndBtn" style="grid-column:span 2">Turn Off Voice Dialogue</button>',
      '</div>'
    ].join('\n');
    document.body.appendChild(dialogueEl);
    dialogueStatusEl = document.getElementById('uaDlgStatus');
    dialogueLogEl = document.getElementById('uaDlgLog');

    // Event wiring
    ddTrigger.addEventListener('click', function (e) { e.stopPropagation(); toggleDropdown(); });
    document.getElementById('uaDdClose').addEventListener('click', closeDropdown);
    document.addEventListener('click', function (e) {
      if (ddWrap && ddWrap.classList.contains('open') && !ddWrap.contains(e.target)) closeDropdown();
    });

    document.getElementById('uaMasterViToggle').addEventListener('change', function (e) {
      if (e.target.checked) enableVisuallyImpairedPreset();
      else resetAllSettings();
    });
    document.getElementById('uaCmdBtn').addEventListener('click', function () { toggleVoiceCommands(); });
    document.getElementById('uaListCmdsBtn').addEventListener('click', function () {
      closeDropdown();
      state.dialogueMode = true;
      saveState();
      readOutAllCommands();
    });
    document.getElementById('uaReadBtn').addEventListener('click', function () { closeDropdown(); readPageAloud(); });
    document.getElementById('uaDictateBtn').addEventListener('click', function () { closeDropdown(); startDictation(); });
    document.getElementById('uaResetBtn').addEventListener('click', function () { resetAllSettings(); });

    Array.prototype.forEach.call(ddMenu.querySelectorAll('[data-ua-contrast]'), function (b) {
      b.addEventListener('click', function () { setSetting('contrast', b.getAttribute('data-ua-contrast')); });
    });
    Array.prototype.forEach.call(ddMenu.querySelectorAll('[data-ua-fs]'), function (b) {
      b.addEventListener('click', function () { setSetting('fontScale', Number(b.getAttribute('data-ua-fs'))); });
    });

    [
      ['uaTglScreenReader', 'screenReaderHover'],
      ['uaTglAutoReadAI', 'autoReadAI'],
      ['uaTglDyslexia', 'dyslexia'],
      ['uaTglLinks', 'highlightLinks'],
      ['uaTglGuide', 'readingGuide'],
      ['uaTglMotion', 'reduceMotion'],
      ['uaTglTargets', 'largeTargets']
    ].forEach(function (pair) {
      var el = document.getElementById(pair[0]);
      if (el) el.addEventListener('change', function () { setSetting(pair[1], !!el.checked); });
    });

    document.getElementById('uaRateSelect').addEventListener('change', function (e) { setSetting('speechRate', parseFloat(e.target.value) || 0.98); });
    document.getElementById('uaLangSelect').addEventListener('change', function (e) { setSetting('speechLang', e.target.value || 'en-NG'); });
    document.getElementById('uaVoiceSelect').addEventListener('change', function (e) { setSetting('voiceName', e.target.value || ''); });

    document.getElementById('uaDlgClose').addEventListener('click', function () { openDialogueCard(false); });
    document.getElementById('uaDlgSpeakBtn').addEventListener('click', function () {
      if (recMode === 'dialogue') stopListening(false);
      else startVoiceListening('dialogue');
    });
    document.getElementById('uaDlgCmdsBtn').addEventListener('click', function () { readOutAllCommands(); });
    document.getElementById('uaDlgReadPageBtn').addEventListener('click', function () { readPageAloud(); });
    document.getElementById('uaDlgEndBtn').addEventListener('click', function () { deactivateDialogue(true); });

    if (synthSupported && typeof window.speechSynthesis.onvoiceschanged !== 'undefined') {
      window.speechSynthesis.onvoiceschanged = populateVoicesDropdown;
    }
    populateVoicesDropdown();
    applyAllSettings();
    updateVoiceButtonsUI();

    document.addEventListener('focusin', function (e) { handleHoverOrFocus(e.target); });
    document.addEventListener('mouseover', function (e) { handleHoverOrFocus(e.target); }, { passive: true });

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        closeDropdown();
        if (recMode) stopListening(false);
        if (isReadingPage || isSpeakingNow) stopSpeaking(false);
        return;
      }
      if (!e.altKey || e.ctrlKey || e.metaKey) return;
      var k = String(e.key || '').toLowerCase();
      if (k === 'a') { e.preventDefault(); toggleDropdown(); }
      else if (k === 'v') { e.preventDefault(); toggleVoiceCommands(); }
      else if (k === 'd') { e.preventDefault(); startDictation(); }
      else if (k === 'r') { e.preventDefault(); readPageAloud(); }
      else if (k === 's') { e.preventDefault(); stopSpeaking(false); stopListening(false); }
    });

    // Only resume voice narration automatically if the user explicitly toggled Dialogue Mode ON
    if (state.dialogueMode) {
      openDialogueCard(true);
      var pageTitle = document.title ? document.title.split('|')[0].trim() : 'University of Lagos Library';
      speak('You are now on ' + pageTitle + '. Say read page, read out commands, or tell me what you need.', { listenAfter: true });
    }
  }

  window.UNILAG_A11Y = {
    openPanel: openDropdown,
    closePanel: closeDropdown,
    togglePanel: toggleDropdown,
    enableVisuallyImpairedPreset: enableVisuallyImpairedPreset,
    activateFullDialogue: activateFullDialogue,
    deactivateDialogue: deactivateDialogue,
    readOutAllCommands: readOutAllCommands,
    summarizeCurrentPage: summarizeCurrentPage,
    resetAll: resetAllSettings,
    speak: speak,
    speakAIReply: function (replyText) {
      if (!state.autoReadAI && !state.dialogueMode) return;
      speak(replyText, {
        onEnd: function () {
          if (state.dialogueMode && !isNavigatingAway) {
            speak('Would you like to ask a follow-up question or say another command?', { listenAfter: true });
          }
        }
      });
    },
    stopSpeaking: stopSpeaking,
    readPageAloud: readPageAloud,
    toggleVoiceCommands: toggleVoiceCommands,
    startDictation: startDictation,
    stopListening: stopListening,
    setSetting: setSetting,
    getState: function () { return Object.assign({}, state); },
    isAutoReadAI: function () { return !!(state.autoReadAI || state.dialogueMode); },
    isDialogueMode: function () { return !!state.dialogueMode; }
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mountUI);
  else mountUI();
})();
