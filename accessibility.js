/* University of Lagos Main Library - Universal Accessibility, Voice Recognition, Voice Typing & Visually Impaired Suite (WCAG 2.1 AA+/AAA) */
(function () {
  'use strict';

  if (typeof window === 'undefined' || typeof document === 'undefined') return;
  if (window.UNILAG_A11Y) return;

  var STORAGE_KEY = 'unilag_a11y_v1';
  var DEFAULTS = {
    contrast: 'default',       // default | hc-yellow | hc-white | sepia | mono
    fontScale: 100,            // 100 | 115 | 130 | 150
    dyslexia: false,
    highlightLinks: false,
    reduceMotion: false,
    readingGuide: false,
    largeTargets: false,
    screenReaderHover: false,
    autoReadAI: false,
    speechRate: 1.0,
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

  /* ---------------- Audio Chimes (Web Audio API for non-visual feedback) ---------------- */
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
      } else if (kind === 'stop') {
        osc.frequency.setValueAtTime(620, now);
        osc.frequency.exponentialRampToValueAtTime(380, now + 0.11);
      } else {
        osc.frequency.setValueAtTime(520, now);
      }
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.exponentialRampToValueAtTime(0.08, now + 0.02);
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

  /* ---------------- Text-to-Speech Engine (Sentence Chunking + Voice Picking) ---------------- */
  var synthSupported = typeof window.speechSynthesis !== 'undefined' && typeof window.SpeechSynthesisUtterance !== 'undefined';
  var isReadingPage = false;
  var pageReadQueue = [];
  var pageReadIdx = 0;
  var currentHighlightedEl = null;
  var activeChunkQueue = [];
  var speechGeneration = 0;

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
    maxLen = maxLen || 210;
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
            if ((part + ' ' + words[w]).trim().length <= maxLen) {
              part = (part + ' ' + words[w]).trim();
            } else {
              if (part) chunks.push(part);
              part = words[w];
            }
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

  function pickVoice() {
    if (!synthSupported) return null;
    var voices = window.speechSynthesis.getVoices() || [];
    if (!voices.length) return null;
    if (state.voiceName) {
      for (var i = 0; i < voices.length; i++) {
        if (voices[i].name === state.voiceName) return voices[i];
      }
    }
    var preferredLangs = [state.speechLang, 'en-NG', 'en-GB', 'en-US', 'en'];
    for (var l = 0; l < preferredLangs.length; l++) {
      var prefix = String(preferredLangs[l] || '').toLowerCase();
      if (!prefix) continue;
      for (var j = 0; j < voices.length; j++) {
        if (String(voices[j].lang || '').toLowerCase().indexOf(prefix) === 0) {
          return voices[j];
        }
      }
    }
    return voices[0];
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
    pageReadQueue = [];
    pageReadIdx = 0;
    activeChunkQueue = [];
    clearSpeechHighlight();
    if (synthSupported) {
      try { window.speechSynthesis.cancel(); } catch (e) { }
    }
    updateReadButtonsUI();
    if (!silent) announce('Speech stopped.');
  }

  function speak(text, opts) {
    opts = opts || {};
    var clean = cleanTextForSpeech(text);
    if (!clean) return false;
    if (!synthSupported) {
      announce(clean);
      return false;
    }
    stopSpeaking(true);
    var gen = speechGeneration;
    activeChunkQueue = splitIntoChunks(clean, 210);
    if (!activeChunkQueue.length) return false;

    var idx = 0;
    var chosenVoice = pickVoice();
    function speakNext() {
      if (gen !== speechGeneration) return;
      if (idx >= activeChunkQueue.length) {
        if (typeof opts.onEnd === 'function') opts.onEnd();
        updateReadButtonsUI();
        return;
      }
      var u = new SpeechSynthesisUtterance(activeChunkQueue[idx++]);
      u.rate = Math.min(2.0, Math.max(0.6, parseFloat(state.speechRate) || 1.0));
      u.lang = (chosenVoice && chosenVoice.lang) ? chosenVoice.lang : (state.speechLang || 'en-GB');
      if (chosenVoice) u.voice = chosenVoice;
      u.onend = function () { speakNext(); };
      u.onerror = function () {
        if (gen === speechGeneration) {
          if (typeof opts.onEnd === 'function') opts.onEnd();
          updateReadButtonsUI();
        }
      };
      try { window.speechSynthesis.speak(u); } catch (e) { }
    }
    updateReadButtonsUI();
    speakNext();
    return true;
  }

  function collectReadableBlocks() {
    var root = document.querySelector('main') || document.body;
    var nodes = root.querySelectorAll('h1, h2, h3, h4, p, li, td, th, blockquote, .auth-perk');
    var blocks = [];
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (el.closest('#unilag-a11y-root, #ogbon-widget-root, .drawer, .sov, script, style, [aria-hidden="true"]')) continue;
      if (el.offsetParent === null) continue;
      // Avoid double-reading nested li/p
      if (el.tagName === 'P' && el.closest('li')) continue;
      var txt = cleanTextForSpeech(el.innerText || el.textContent || '');
      if (txt.length >= 3) {
        blocks.push({ el: el, text: txt });
      }
    }
    return blocks;
  }

  function readPageAloud() {
    if (!synthSupported) {
      showHud('Text-to-speech is not supported in this browser.', 3500);
      return;
    }
    if (isReadingPage) {
      stopSpeaking(false);
      showHud('Stopped reading page.', 2200);
      return;
    }
    var blocks = collectReadableBlocks();
    if (!blocks.length) {
      speak(document.title || 'University of Lagos Library.');
      return;
    }
    stopSpeaking(true);
    isReadingPage = true;
    pageReadQueue = blocks;
    pageReadIdx = 0;
    var gen = speechGeneration;
    updateReadButtonsUI();
    showHud('Reading page aloud. Press Alt+S or Escape to stop.', 4000);

    function nextBlock() {
      if (gen !== speechGeneration || !isReadingPage) return;
      clearSpeechHighlight();
      if (pageReadIdx >= pageReadQueue.length) {
        isReadingPage = false;
        updateReadButtonsUI();
        showHud('Finished reading page.', 2600);
        return;
      }
      var item = pageReadQueue[pageReadIdx++];
      currentHighlightedEl = item.el;
      item.el.classList.add('ua-speaking-focus');
      try {
        item.el.scrollIntoView({ behavior: state.reduceMotion ? 'auto' : 'smooth', block: 'center' });
      } catch (e) { }

      var chunks = splitIntoChunks(item.text, 210);
      var cIdx = 0;
      var chosenVoice = pickVoice();
      function nextChunk() {
        if (gen !== speechGeneration || !isReadingPage) return;
        if (cIdx >= chunks.length) {
          nextBlock();
          return;
        }
        var u = new SpeechSynthesisUtterance(chunks[cIdx++]);
        u.rate = Math.min(2.0, Math.max(0.6, parseFloat(state.speechRate) || 1.0));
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

  function togglePauseSpeech() {
    if (!synthSupported) return;
    if (window.speechSynthesis.paused) {
      window.speechSynthesis.resume();
      showHud('Resumed reading.', 2000);
    } else if (window.speechSynthesis.speaking) {
      window.speechSynthesis.pause();
      showHud('Paused reading.', 2000);
    }
  }

  /* ---------------- Speech Recognition (Voice Commands + Voice Typing) ---------------- */
  var SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  var activeRec = null;
  var recMode = null; // 'command' | 'dictate'
  var activeDictateTarget = null;
  var activeDictateOpts = null;

  function stopListening(silent) {
    if (activeRec) {
      var r = activeRec;
      activeRec = null;
      try { r.onend = null; r.onerror = null; r.onresult = null; r.stop(); } catch (e) { }
    }
    if (activeDictateTarget) {
      activeDictateTarget.classList.remove('ua-dictating-field');
    }
    if (activeDictateOpts && typeof activeDictateOpts.onStop === 'function') {
      try { activeDictateOpts.onStop(); } catch (e) { }
    }
    var prevMode = recMode;
    recMode = null;
    activeDictateTarget = null;
    activeDictateOpts = null;
    if (prevMode && !silent) playChime('stop');
    updateVoiceButtonsUI();
    hideHud();
  }

  function createRecognizer(lang, continuous) {
    if (!SpeechRec) return null;
    var rec = new SpeechRec();
    rec.lang = lang || state.speechLang || 'en-NG';
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    rec.continuous = !!continuous;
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
    if (el.placeholder) return el.placeholder.slice(0, 48);
    return 'text field';
  }

  function startDictation(targetEl, opts) {
    opts = opts || {};
    if (!SpeechRec) {
      var msg = 'Voice typing requires Chrome, Edge, or Safari on HTTPS.';
      showHud(msg, 4000);
      speak(msg);
      return false;
    }
    if (!targetEl) {
      targetEl = document.activeElement;
      if (!targetEl || !/^(INPUT|TEXTAREA)$/i.test(targetEl.tagName)) {
        targetEl = document.querySelector('#ogInput, #ogwInput, #sovInput, input[type="search"], input[type="text"], textarea');
      }
    }
    if (!targetEl || !/^(INPUT|TEXTAREA)$/i.test(targetEl.tagName) || targetEl.type === 'password') {
      var noField = 'Focus any text or search box first, then press Alt+D to voice type.';
      showHud(noField, 3500);
      speak(noField);
      return false;
    }

    if (recMode === 'dictate' && activeDictateTarget === targetEl) {
      stopListening(false);
      return false;
    }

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
      var rec = createRecognizer(langToUse, false);
      activeRec = rec;
      rec.onstart = function () {
        playChime('start');
        updateVoiceButtonsUI();
        showHud('Voice typing into "' + fieldName + '"... Speak now.', 0, true);
        announce('Voice typing started for ' + fieldName, true);
        if (typeof opts.onStart === 'function') opts.onStart();
      };
      rec.onresult = function (event) {
        var interim = '';
        for (var i = event.resultIndex; i < event.results.length; i++) {
          var t = event.results[i][0].transcript;
          if (event.results[i].isFinal) {
            finalAccum += t + ' ';
          } else {
            interim += t;
          }
        }
        var combined = (finalAccum + interim).trim();
        var lower = combined.toLowerCase();
        if (lower === 'clear field' || lower === 'clear text') {
          targetEl.value = '';
          prefix = '';
          finalAccum = '';
          targetEl.dispatchEvent(new Event('input', { bubbles: true }));
          showHud('Field cleared.', 1800);
          return;
        }
        var nextVal = (prefix + combined).trim();
        targetEl.value = nextVal;
        targetEl.dispatchEvent(new Event('input', { bubbles: true }));
        targetEl.dispatchEvent(new Event('change', { bubbles: true }));
        showHud('Dictating: "' + combined.slice(-90) + '"', 0, true);
      };
      rec.onerror = function (ev) {
        if (!retried && ev && ev.error === 'language-not-supported' && langToUse !== 'en-US') {
          launch('en-US', true);
          return;
        }
        var errMsg = 'Microphone error: ' + (ev && ev.error ? ev.error : 'unavailable');
        if (ev && ev.error === 'not-allowed') {
          errMsg = 'Microphone permission denied. Please allow microphone access in your browser.';
        } else if (ev && ev.error === 'no-speech') {
          errMsg = 'No speech detected. Tap the microphone again and speak clearly.';
        }
        stopListening(true);
        showHud(errMsg, 4200);
        announce(errMsg, true);
      };
      rec.onend = function () {
        var spoken = finalAccum.trim();
        var savedOpts = activeDictateOpts;
        var savedTarget = activeDictateTarget;
        stopListening(false);
        if (spoken) {
          showHud('Typed: "' + spoken.slice(0, 80) + '"', 2800);
          announce('Typed ' + spoken);
          if (savedOpts && typeof savedOpts.onResult === 'function') {
            savedOpts.onResult(savedTarget ? savedTarget.value : spoken, spoken);
          }
        }
      };
      try {
        rec.start();
      } catch (e) {
        stopListening(true);
        showHud('Could not start microphone: ' + e.message, 3500);
      }
    }

    launch(state.speechLang || 'en-NG', false);
    return true;
  }

  /* ---------------- Hands-Free Voice Command Engine ---------------- */
  var NAV_ROUTES = [
    { keys: ['home', 'main page', 'homepage', 'start page'], url: 'index.html', label: 'Library Home' },
    { keys: ['catalogue', 'catalog', 'search books', 'opac', 'find books', 'library search'], url: 'search.html', label: 'Catalogue and Search' },
    { keys: ['database', 'databases', 'e-database', 'e-databases', 'subscribed', 'sciencedirect', 'jstor'], url: 'databases.html', label: 'Subscribed E-Databases' },
    { keys: ['ogbon', 'ai assistant', 'ask ai', 'study coach', 'open ai', 'chatbot'], url: 'ogbon.html', label: 'Ogbon AI Assistant' },
    { keys: ['publish', 'journal', 'journals', 'accredited', 'scopus', 'ajol'], url: 'journals-accredited.html', label: 'Where to Publish Accredited Journals' },
    { keys: ['open educational', 'oer', 'free textbooks', 'textbooks'], url: 'oer.html', label: 'Open Educational Resources' },
    { keys: ['service', 'services', 'multimedia', 'studio', 'learning commons', 'makerspace'], url: 'services.html', label: 'Services and Spaces' },
    { keys: ['accessibility', 'disability', 'visually impaired', 'inclusion'], url: 'accessibility.html', label: 'Accessibility and Inclusion' },
    { keys: ['about', 'librarian', 'welcome'], url: 'about.html', label: 'About the Library' },
    { keys: ['department', 'departments', 'units'], url: 'departments.html', label: 'Departments and Units' },
    { keys: ['faculty libraries', 'college libraries', 'libraries'], url: 'libraries.html', label: 'Faculty and College Libraries' },
    { keys: ['news', 'events', 'notices', 'announcements'], url: 'news.html', label: 'News and Notices' },
    { keys: ['archive', 'archives', 'gandhi'], url: 'archives.html', label: 'University Archives' },
    { keys: ['museum', 'artefacts'], url: 'museum.html', label: 'Library Museum' },
    { keys: ['help', 'faq', 'frequently asked', 'purchase'], url: 'help.html', label: 'Help and FAQs' },
    { keys: ['contact', 'map', 'phone', 'email'], url: 'contact.html', label: 'Contact the Library' },
    { keys: ['sign in', 'login', 'log in', 'register', 'sign up', 'account'], url: 'login.html', label: 'Patron Sign In and Registration' },
    { keys: ['privacy', 'terms'], url: 'privacy.html', label: 'Privacy Policy and Terms' }
  ];

  function executeVoiceCommand(rawTranscript) {
    var raw = String(rawTranscript || '').trim();
    var cmd = raw.toLowerCase().replace(/[.,!?]+/g, '').replace(/\s+/g, ' ').trim();
    if (!cmd) return;

    // 1. Direct "Ask Ogbon <question>"
    var askMatch = cmd.match(/^(?:ask ogbon|ask ai|ask the ai|hey ogbon|ogbon)\s+(.+)$/i);
    if (askMatch && askMatch[1]) {
      var q = askMatch[1].trim();
      var ogInput = document.getElementById('ogInput');
      var ogForm = document.getElementById('ogComposer');
      if (ogInput && ogForm) {
        ogInput.value = q;
        ogInput.dispatchEvent(new Event('input', { bubbles: true }));
        showHud('Asking Ogbon: "' + q + '"', 3000);
        speak('Sending your question to Ogbon AI.');
        ogForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      } else {
        speak('Opening Ogbon AI to answer your question.');
        setTimeout(function () {
          window.location.href = 'ogbon.html?q=' + encodeURIComponent(q);
        }, 550);
      }
      return;
    }

    // 2. Direct "Search for <topic>"
    var searchMatch = cmd.match(/^(?:search for|search|find books on|find|look up)\s+(.+)$/i);
    if (searchMatch && searchMatch[1]) {
      var term = searchMatch[1].trim();
      speak('Searching the library catalogue for ' + term);
      setTimeout(function () {
        window.location.href = 'search.html?q=' + encodeURIComponent(term);
      }, 550);
      return;
    }

    // 3. Reading / speech controls
    if (/^(read page|read this page|read aloud|start reading|narrate)/.test(cmd)) {
      readPageAloud();
      return;
    }
    if (/^(stop reading|stop speaking|be quiet|silence|mute|stop)$/.test(cmd)) {
      stopSpeaking(false);
      showHud('Stopped speaking.', 2000);
      return;
    }
    if (/^pause/.test(cmd)) {
      togglePauseSpeech();
      return;
    }
    if (/^resume|continue reading/.test(cmd)) {
      if (synthSupported && window.speechSynthesis.paused) window.speechSynthesis.resume();
      showHud('Resumed reading.', 2000);
      return;
    }

    // 4. Scrolling & browser history
    if (/^(scroll down|page down|move down|go down)/.test(cmd)) {
      window.scrollBy({ top: Math.round(window.innerHeight * 0.72), behavior: state.reduceMotion ? 'auto' : 'smooth' });
      showHud('Scrolled down.', 1600);
      announce('Scrolled down');
      return;
    }
    if (/^(scroll up|page up|move up|go up)/.test(cmd)) {
      window.scrollBy({ top: -Math.round(window.innerHeight * 0.72), behavior: state.reduceMotion ? 'auto' : 'smooth' });
      showHud('Scrolled up.', 1600);
      announce('Scrolled up');
      return;
    }
    if (/^(top of page|go to top|scroll to top|back to top)/.test(cmd)) {
      window.scrollTo({ top: 0, behavior: state.reduceMotion ? 'auto' : 'smooth' });
      showHud('Moved to top of page.', 1800);
      speak('Top of page.');
      return;
    }
    if (/^(bottom of page|go to bottom|scroll to bottom)/.test(cmd)) {
      window.scrollTo({ top: document.body.scrollHeight, behavior: state.reduceMotion ? 'auto' : 'smooth' });
      showHud('Moved to bottom of page.', 1800);
      speak('Bottom of page.');
      return;
    }
    if (/^(go back|previous page|back)$/.test(cmd)) {
      speak('Going back.');
      setTimeout(function () { window.history.back(); }, 400);
      return;
    }

    // 5. Visual & Accessibility voice toggles
    if (/visually impaired|blind mode|low vision/.test(cmd)) {
      enableVisuallyImpairedPreset();
      return;
    }
    if (/high contrast|yellow contrast|yellow on black/.test(cmd)) {
      setSetting('contrast', 'hc-yellow');
      speak('High contrast yellow on black enabled.');
      return;
    }
    if (/dark mode|white on black|dark contrast/.test(cmd)) {
      setSetting('contrast', 'hc-white');
      speak('High contrast white on black enabled.');
      return;
    }
    if (/normal contrast|default colors|normal colors/.test(cmd)) {
      setSetting('contrast', 'default');
      speak('Default contrast restored.');
      return;
    }
    if (/bigger text|larger text|increase text|zoom in/.test(cmd)) {
      var scales = [100, 115, 130, 150];
      var curI = scales.indexOf(Number(state.fontScale));
      var nextScale = scales[Math.min(scales.length - 1, (curI < 0 ? 0 : curI) + 1)];
      setSetting('fontScale', nextScale);
      speak('Text size set to ' + nextScale + ' percent.');
      return;
    }
    if (/smaller text|decrease text|zoom out/.test(cmd)) {
      var scales2 = [100, 115, 130, 150];
      var curI2 = scales2.indexOf(Number(state.fontScale));
      var prevScale = scales2[Math.max(0, (curI2 < 0 ? 1 : curI2) - 1)];
      setSetting('fontScale', prevScale);
      speak('Text size set to ' + prevScale + ' percent.');
      return;
    }
    if (/normal text/.test(cmd)) {
      setSetting('fontScale', 100);
      speak('Text size reset to 100 percent.');
      return;
    }
    if (/dyslexia/.test(cmd)) {
      setSetting('dyslexia', !state.dyslexia);
      speak('Dyslexia friendly reading mode ' + (state.dyslexia ? 'enabled.' : 'disabled.'));
      return;
    }
    if (/screen reader on|turn on screen reader|enable screen reader/.test(cmd)) {
      setSetting('screenReaderHover', true);
      speak('Screen reader hover and focus announcements enabled.');
      return;
    }
    if (/screen reader off|turn off screen reader|disable screen reader/.test(cmd)) {
      setSetting('screenReaderHover', false);
      speak('Screen reader hover announcements disabled.');
      return;
    }
    if (/reset settings|reset accessibility|clear settings/.test(cmd)) {
      resetAllSettings();
      return;
    }
    if (/what can i say|voice help|voice commands/.test(cmd)) {
      var helpTxt = 'You can say: go home, open catalogue, open databases, open Ogbon AI, search for a topic, ask Ogbon a question, read page, stop reading, scroll down, high contrast, bigger text, visually impaired mode, or reset settings.';
      showHud(helpTxt, 7000);
      speak(helpTxt);
      return;
    }

    // 6. Dictate command
    if (/^(voice type|dictate|start typing)/.test(cmd)) {
      startDictation();
      return;
    }

    // 7. Page Navigation matching
    for (var i = 0; i < NAV_ROUTES.length; i++) {
      var route = NAV_ROUTES[i];
      for (var k = 0; k < route.keys.length; k++) {
        if (cmd.indexOf(route.keys[k]) !== -1) {
          showHud('Navigating to ' + route.label + '...', 2500);
          speak('Opening ' + route.label);
          setTimeout(function () { window.location.href = route.url; }, 550);
          return;
        }
      }
    }

    var notUnderstood = 'Command not recognized: "' + raw + '". Say "what can I say" for available voice commands.';
    showHud(notUnderstood, 4500);
    speak('Command not recognized. Say what can I say for help.');
  }

  function toggleVoiceCommands() {
    if (!SpeechRec) {
      var msg = 'Voice recognition requires Chrome, Edge, or Safari on HTTPS.';
      showHud(msg, 4000);
      speak(msg);
      return false;
    }
    if (recMode === 'command') {
      stopListening(false);
      return false;
    }
    stopSpeaking(true);
    stopListening(true);
    recMode = 'command';

    function launchCmd(langToUse, retried) {
      var rec = createRecognizer(langToUse, false);
      activeRec = rec;
      var heardFinal = '';
      rec.onstart = function () {
        playChime('start');
        updateVoiceButtonsUI();
        showHud('Listening for voice command... Try "Open Ogbon AI", "Read page", or "Search for law".', 0, true);
        announce('Voice command listening started.', true);
      };
      rec.onresult = function (event) {
        var interim = '';
        for (var i = event.resultIndex; i < event.results.length; i++) {
          var t = event.results[i][0].transcript;
          if (event.results[i].isFinal) heardFinal += t + ' ';
          else interim += t;
        }
        showHud('Heard: "' + (heardFinal + interim).trim() + '"', 0, true);
      };
      rec.onerror = function (ev) {
        if (!retried && ev && ev.error === 'language-not-supported' && langToUse !== 'en-US') {
          launchCmd('en-US', true);
          return;
        }
        var errMsg = 'Voice command error: ' + (ev && ev.error ? ev.error : 'unavailable');
        if (ev && ev.error === 'not-allowed') {
          errMsg = 'Microphone access blocked. Please allow microphone permission in your browser.';
        } else if (ev && ev.error === 'no-speech') {
          errMsg = 'No speech heard. Press Alt+V and speak a command.';
        }
        stopListening(true);
        showHud(errMsg, 4200);
        announce(errMsg, true);
      };
      rec.onend = function () {
        var finalCmd = heardFinal.trim();
        stopListening(false);
        if (finalCmd) {
          executeVoiceCommand(finalCmd);
        }
      };
      try {
        rec.start();
      } catch (e) {
        stopListening(true);
        showHud('Could not start voice commands: ' + e.message, 3500);
      }
    }

    launchCmd(state.speechLang || 'en-NG', false);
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

    syncPanelControls();
  }

  function setSetting(key, value) {
    state[key] = value;
    saveState();
    applyAllSettings();
    try {
      window.dispatchEvent(new CustomEvent('unilag-a11y-changed', { detail: { key: key, value: value, state: state } }));
    } catch (e) { }
  }

  function enableVisuallyImpairedPreset() {
    state.contrast = 'hc-yellow';
    state.fontScale = 130;
    state.highlightLinks = true;
    state.reduceMotion = true;
    state.largeTargets = true;
    state.screenReaderHover = true;
    state.autoReadAI = true;
    saveState();
    applyAllSettings();
    var msg = 'Visually Impaired Mode activated: high contrast yellow on black, 130 percent text, strong focus outlines, automatic page announcements, and automatic Ogbon AI voice replies enabled.';
    showHud('Visually Impaired Mode activated.', 4500);
    announce(msg, true);
    speak(msg);
  }

  function resetAllSettings() {
    for (var k in DEFAULTS) {
      if (Object.prototype.hasOwnProperty.call(DEFAULTS, k)) {
        state[k] = DEFAULTS[k];
      }
    }
    saveState();
    applyAllSettings();
    stopSpeaking(true);
    stopListening(true);
    showHud('All accessibility settings reset to default.', 3000);
    announce('All accessibility settings reset to default.');
  }

  /* ---------------- Screen Reader Hover / Focus Narration ---------------- */
  var hoverTimer = null;
  var lastSpokenNode = null;
  function describeElement(el) {
    if (!el || el.closest('#unilag-a11y-hud')) return '';
    var tag = el.tagName;
    var role = el.getAttribute('role') || '';
    var label = el.getAttribute('aria-label') || el.getAttribute('title') || '';
    if (!label && (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT')) {
      label = getFieldLabel(el);
    }
    if (!label) label = cleanTextForSpeech(el.innerText || el.textContent || '');
    label = label.slice(0, 140);
    if (!label) return '';
    if (tag === 'A') return 'Link: ' + label;
    if (tag === 'BUTTON' || role === 'button') return 'Button: ' + label;
    if (tag === 'INPUT' || tag === 'TEXTAREA') return 'Input field: ' + label + '. Press Alt+D to voice type.';
    if (tag === 'SELECT') return 'Dropdown menu: ' + label;
    if (/^H[1-4]$/.test(tag)) return 'Heading: ' + label;
    return label;
  }

  function handleHoverOrFocus(el) {
    if (!state.screenReaderHover || isReadingPage || recMode) return;
    if (!el || el === lastSpokenNode) return;
    var target = el.closest('a, button, input, textarea, select, h1, h2, h3, h4, [role="button"], .arch-card');
    if (!target || target === lastSpokenNode) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(function () {
      if (!state.screenReaderHover || isReadingPage || recMode) return;
      var desc = describeElement(target);
      if (desc) {
        lastSpokenNode = target;
        speak(desc);
      }
    }, 240);
  }

  /* ---------------- Floating Dictation Pill on ANY Focused Input ---------------- */
  var floatMicBtn = null;
  var floatMicField = null;
  function positionFloatMic(field) {
    if (!floatMicBtn || !field) return;
    var rect = field.getBoundingClientRect();
    if (rect.width < 40 || rect.height < 16 || rect.bottom < 0 || rect.top > window.innerHeight) {
      floatMicBtn.style.display = 'none';
      return;
    }
    floatMicBtn.style.display = 'inline-flex';
    var topPos = Math.max(8, rect.top - 36);
    var leftPos = Math.min(window.innerWidth - 138, Math.max(8, rect.right - 130));
    floatMicBtn.style.top = topPos + 'px';
    floatMicBtn.style.left = leftPos + 'px';
  }

  function setupUniversalDictationHelper() {
    if (!SpeechRec) return;
    floatMicBtn = document.createElement('button');
    floatMicBtn.type = 'button';
    floatMicBtn.id = 'ua-float-mic';
    floatMicBtn.setAttribute('aria-label', 'Voice type into active text field (Alt+D)');
    floatMicBtn.innerHTML =
      '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      '<rect x="9" y="2" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><line x1="12" y1="17" x2="12" y2="22"/><line x1="8" y1="22" x2="16" y2="22"/>' +
      '</svg><span>Voice Type</span>';
    floatMicBtn.addEventListener('mousedown', function (e) {
      e.preventDefault(); // Keep focus in the input field
    });
    floatMicBtn.addEventListener('click', function () {
      if (floatMicField) startDictation(floatMicField);
    });
    document.body.appendChild(floatMicBtn);

    document.addEventListener('focusin', function (e) {
      var el = e.target;
      if (!el || !/^(INPUT|TEXTAREA)$/i.test(el.tagName)) return;
      if (el.getAttribute('data-has-inline-mic') === '1') {
        floatMicBtn.style.display = 'none';
        floatMicField = null;
        return;
      }
      var t = (el.type || 'text').toLowerCase();
      if (t === 'password' || t === 'checkbox' || t === 'radio' || t === 'hidden' || t === 'file' || t === 'submit' || t === 'button' || t === 'date') {
        floatMicBtn.style.display = 'none';
        floatMicField = null;
        return;
      }
      floatMicField = el;
      positionFloatMic(el);
    });

    document.addEventListener('focusout', function () {
      setTimeout(function () {
        var ae = document.activeElement;
        if (!ae || (ae !== floatMicField && ae !== floatMicBtn)) {
          if (recMode !== 'dictate') {
            floatMicBtn.style.display = 'none';
          }
        }
      }, 180);
    });

    window.addEventListener('scroll', function () {
      if (floatMicField && floatMicBtn.style.display !== 'none') positionFloatMic(floatMicField);
    }, { passive: true });
    window.addEventListener('resize', function () {
      if (floatMicField && floatMicBtn.style.display !== 'none') positionFloatMic(floatMicField);
    }, { passive: true });
  }

  /* ---------------- UI Construction (CSS + Skip Link + Reading Guide + HUD + Launcher + Drawer Panel) ---------------- */
  var hudEl = null;
  var hudTextEl = null;
  var hudStopBtn = null;
  var hudTimer = null;
  var panelEl = null;
  var fabEl = null;
  var quickVoiceBtn = null;
  var guideEl = null;

  function showHud(text, durationMs, showStop) {
    if (!hudEl || !hudTextEl) return;
    clearTimeout(hudTimer);
    hudTextEl.textContent = text;
    if (hudStopBtn) hudStopBtn.style.display = showStop ? 'inline-flex' : 'none';
    hudEl.classList.add('open');
    if (durationMs && durationMs > 0) {
      hudTimer = setTimeout(function () { hideHud(); }, durationMs);
    }
  }
  function hideHud() {
    clearTimeout(hudTimer);
    if (hudEl) hudEl.classList.remove('open');
  }

  function updateVoiceButtonsUI() {
    var cmdActive = recMode === 'command';
    var dictActive = recMode === 'dictate';
    if (quickVoiceBtn) {
      quickVoiceBtn.classList.toggle('is-live', cmdActive);
      quickVoiceBtn.setAttribute('aria-pressed', cmdActive ? 'true' : 'false');
    }
    var panelVoiceBtn = document.getElementById('uaCmdBtn');
    if (panelVoiceBtn) {
      panelVoiceBtn.classList.toggle('is-live', cmdActive);
      panelVoiceBtn.textContent = cmdActive ? 'Stop Voice Commands' : 'Start Voice Commands (Alt+V)';
    }
    var panelDictBtn = document.getElementById('uaDictateBtn');
    if (panelDictBtn) {
      panelDictBtn.classList.toggle('is-live', dictActive);
      panelDictBtn.textContent = dictActive ? 'Stop Voice Typing' : 'Voice Type Active Field (Alt+D)';
    }
    if (floatMicBtn) {
      floatMicBtn.classList.toggle('is-live', dictActive);
      var sp = floatMicBtn.querySelector('span');
      if (sp) sp.textContent = dictActive ? 'Listening...' : 'Voice Type';
    }
  }

  function updateReadButtonsUI() {
    var readBtn = document.getElementById('uaReadBtn');
    if (readBtn) {
      readBtn.classList.toggle('is-live', isReadingPage);
      readBtn.textContent = isReadingPage ? 'Stop Reading Page' : 'Read Page Aloud (Alt+R)';
    }
  }

  function syncPanelControls() {
    if (!panelEl) return;
    var contrastBtns = panelEl.querySelectorAll('[data-ua-contrast]');
    for (var i = 0; i < contrastBtns.length; i++) {
      var val = contrastBtns[i].getAttribute('data-ua-contrast');
      var on = state.contrast === val;
      contrastBtns[i].classList.toggle('active', on);
      contrastBtns[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
    var fsBtns = panelEl.querySelectorAll('[data-ua-fs]');
    for (var j = 0; j < fsBtns.length; j++) {
      var fval = Number(fsBtns[j].getAttribute('data-ua-fs'));
      var fon = Number(state.fontScale) === fval;
      fsBtns[j].classList.toggle('active', fon);
      fsBtns[j].setAttribute('aria-pressed', fon ? 'true' : 'false');
    }
    var toggles = [
      ['uaTglScreenReader', 'screenReaderHover'],
      ['uaTglAutoReadAI', 'autoReadAI'],
      ['uaTglDyslexia', 'dyslexia'],
      ['uaTglLinks', 'highlightLinks'],
      ['uaTglGuide', 'readingGuide'],
      ['uaTglMotion', 'reduceMotion'],
      ['uaTglTargets', 'largeTargets']
    ];
    for (var t = 0; t < toggles.length; t++) {
      var chk = document.getElementById(toggles[t][0]);
      if (chk) chk.checked = !!state[toggles[t][1]];
    }
    var rateEl = document.getElementById('uaRateSelect');
    if (rateEl) rateEl.value = String(state.speechRate);
    var langEl = document.getElementById('uaLangSelect');
    if (langEl) langEl.value = String(state.speechLang);
  }

  function populateVoicesDropdown() {
    var sel = document.getElementById('uaVoiceSelect');
    if (!sel || !synthSupported) return;
    var voices = window.speechSynthesis.getVoices() || [];
    if (!voices.length) return;
    var english = voices.filter(function (v) { return /^en/i.test(v.lang || ''); });
    var list = english.length ? english : voices.slice(0, 20);
    sel.innerHTML = '<option value="">Auto (Best English Voice)</option>' + list.map(function (v) {
      var s = (v.name === state.voiceName) ? ' selected' : '';
      return '<option value="' + v.name.replace(/"/g, '&quot;') + '"' + s + '>' + v.name + ' (' + v.lang + ')</option>';
    }).join('');
  }

  function injectStyles() {
    var css = [
      '.ua-sr-only{position:absolute!important;width:1px!important;height:1px!important;padding:0!important;margin:-1px!important;overflow:hidden!important;clip:rect(0,0,0,0)!important;white-space:nowrap!important;border:0!important;}',
      '.ua-skip-link{position:fixed;top:-90px;left:16px;z-index:10050;background:#6C0000;color:#fff;padding:12px 18px;border-radius:10px;font-family:"Inter",system-ui,sans-serif;font-size:14px;font-weight:700;text-decoration:none;border:2px solid #C59B27;box-shadow:0 10px 28px rgba(0,0,0,0.35);transition:top .15s ease;}',
      '.ua-skip-link:focus{top:14px;outline:3px solid #FFD400;outline-offset:2px;}',

      /* Text Scaling */
      'html.ua-fs-115{font-size:115%!important;}',
      'html.ua-fs-130{font-size:130%!important;}',
      'html.ua-fs-150{font-size:148%!important;}',

      /* High Contrast Yellow on Black (WCAG AAA) */
      'html.ua-hc-yellow,html.ua-hc-yellow body,html.ua-hc-yellow main,html.ua-hc-yellow section,html.ua-hc-yellow header,html.ua-hc-yellow footer,html.ua-hc-yellow aside,html.ua-hc-yellow article,html.ua-hc-yellow .topbar,html.ua-hc-yellow .site-head,html.ua-hc-yellow .auth-card,html.ua-hc-yellow .auth-perk,html.ua-hc-yellow .og-sidebar,html.ua-hc-yellow .og-chat-card,html.ua-hc-yellow .og-msg,html.ua-hc-yellow .og-composer,html.ua-hc-yellow .og-source-card,html.ua-hc-yellow .og-prompt-chip,html.ua-hc-yellow .og-mode-btn,html.ua-hc-yellow .og-save-card,html.ua-hc-yellow .og-account-card,html.ua-hc-yellow .drawer,html.ua-hc-yellow .nav-dd{background:#000!important;background-color:#000!important;color:#FFE600!important;border-color:#FFE600!important;box-shadow:none!important;}',
      'html.ua-hc-yellow p,html.ua-hc-yellow span,html.ua-hc-yellow li,html.ua-hc-yellow td,html.ua-hc-yellow th,html.ua-hc-yellow h1,html.ua-hc-yellow h2,html.ua-hc-yellow h3,html.ua-hc-yellow h4,html.ua-hc-yellow h5,html.ua-hc-yellow label,html.ua-hc-yellow strong,html.ua-hc-yellow small,html.ua-hc-yellow em,html.ua-hc-yellow div{color:#FFE600!important;}',
      'html.ua-hc-yellow a{color:#00F0FF!important;text-decoration:underline!important;}',
      'html.ua-hc-yellow button,html.ua-hc-yellow .btn,html.ua-hc-yellow .af-btn,html.ua-hc-yellow .og-send-btn{background:#FFE600!important;color:#000!important;border:2px solid #FFE600!important;font-weight:700!important;}',
      'html.ua-hc-yellow button span,html.ua-hc-yellow .btn span{color:#000!important;}',
      'html.ua-hc-yellow input,html.ua-hc-yellow textarea,html.ua-hc-yellow select{background:#111!important;color:#FFE600!important;border:2px solid #FFE600!important;}',
      'html.ua-hc-yellow :focus-visible{outline:4px solid #00F0FF!important;outline-offset:3px!important;}',

      /* High Contrast White on Black */
      'html.ua-hc-white,html.ua-hc-white body,html.ua-hc-white main,html.ua-hc-white section,html.ua-hc-white header,html.ua-hc-white footer,html.ua-hc-white aside,html.ua-hc-white article,html.ua-hc-white .topbar,html.ua-hc-white .site-head,html.ua-hc-white .auth-card,html.ua-hc-white .auth-perk,html.ua-hc-white .og-sidebar,html.ua-hc-white .og-chat-card,html.ua-hc-white .og-msg,html.ua-hc-white .og-composer,html.ua-hc-white .og-source-card,html.ua-hc-white .og-prompt-chip,html.ua-hc-white .og-mode-btn,html.ua-hc-white .drawer,html.ua-hc-white .nav-dd{background:#0B0B0B!important;background-color:#0B0B0B!important;color:#FFFFFF!important;border-color:#FFFFFF!important;}',
      'html.ua-hc-white p,html.ua-hc-white span,html.ua-hc-white li,html.ua-hc-white td,html.ua-hc-white th,html.ua-hc-white h1,html.ua-hc-white h2,html.ua-hc-white h3,html.ua-hc-white h4,html.ua-hc-white h5,html.ua-hc-white label,html.ua-hc-white strong,html.ua-hc-white small,html.ua-hc-white div{color:#FFFFFF!important;}',
      'html.ua-hc-white a{color:#7DD3FC!important;text-decoration:underline!important;}',
      'html.ua-hc-white button,html.ua-hc-white .btn,html.ua-hc-white .af-btn,html.ua-hc-white .og-send-btn{background:#FFFFFF!important;color:#000!important;border:2px solid #FFFFFF!important;font-weight:700!important;}',
      'html.ua-hc-white button span,html.ua-hc-white .btn span{color:#000!important;}',
      'html.ua-hc-white input,html.ua-hc-white textarea,html.ua-hc-white select{background:#181818!important;color:#FFFFFF!important;border:2px solid #FFFFFF!important;}',

      /* Warm Low-Glare Sepia & Monochrome */
      'html.ua-sepia body{filter:sepia(0.28) contrast(0.96);background:#F4ECD8!important;}',
      'html.ua-mono body{filter:grayscale(1) contrast(1.08);}',

      /* Dyslexia Friendly Mode */
      'html.ua-dyslexia body,html.ua-dyslexia p,html.ua-dyslexia li,html.ua-dyslexia a,html.ua-dyslexia span,html.ua-dyslexia button,html.ua-dyslexia input,html.ua-dyslexia textarea{font-family:Verdana,Arial,Helvetica,sans-serif!important;letter-spacing:0.06em!important;word-spacing:0.14em!important;line-height:1.85!important;}',

      /* Highlight Links & Strong Keyboard Focus */
      'html.ua-highlight-links a{text-decoration:underline!important;text-underline-offset:3px!important;font-weight:600!important;}',
      'html.ua-highlight-links :focus,html.ua-highlight-links :focus-visible{outline:3px solid #FFD400!important;outline-offset:3px!important;box-shadow:0 0 0 5px rgba(108,0,0,0.45)!important;}',

      /* Pause Animations & Reduce Motion */
      'html.ua-reduce-motion *,html.ua-reduce-motion *::before,html.ua-reduce-motion *::after{animation-duration:0.001ms!important;animation-iteration-count:1!important;transition-duration:0.001ms!important;scroll-behavior:auto!important;}',
      'html.ua-reduce-motion .cur,html.ua-reduce-motion .cur-dot{display:none!important;}',

      /* Large Tap/Click Targets */
      'html.ua-large-targets a,html.ua-large-targets button,html.ua-large-targets input,html.ua-large-targets select{min-height:44px!important;}',

      /* Spoken Paragraph Highlight */
      '.ua-speaking-focus{outline:3px solid #C59B27!important;outline-offset:4px!important;background:rgba(197,155,39,0.16)!important;border-radius:6px!important;}',
      '.ua-dictating-field{outline:3px solid #DC2626!important;box-shadow:0 0 0 5px rgba(220,38,38,0.22)!important;}',

      /* Reading Guide Ruler */
      '#ua-reading-guide{position:fixed;left:0;right:0;height:46px;top:40vh;pointer-events:none;z-index:9980;display:none;border-top:2px solid #C59B27;border-bottom:2px solid #C59B27;background:rgba(197,155,39,0.12);box-shadow:0 0 0 9999px rgba(0,0,0,0.22);}',
      'html.ua-reading-guide-on #ua-reading-guide{display:block;}',

      /* Floating Dock (Bottom-Left) */
      '#unilag-a11y-root{position:fixed;left:18px;bottom:20px;z-index:9995;font-family:"Inter",system-ui,-apple-system,sans-serif;display:flex;align-items:center;gap:8px;}',
      '#ua-fab,#ua-voice-fab{display:inline-flex;align-items:center;gap:8px;padding:10px 14px;border-radius:999px;background:#1C1613;color:#fff;border:1.5px solid #C59B27;box-shadow:0 10px 28px rgba(0,0,0,0.28);cursor:pointer;font-size:12.5px;font-weight:600;letter-spacing:0.01em;transition:transform .16s ease,background .16s ease;}',
      '#ua-fab:hover,#ua-voice-fab:hover{background:#6C0000;transform:translateY(-2px);}',
      '#ua-voice-fab{background:#6C0000;padding:10px 13px;}',
      '#ua-voice-fab.is-live{background:#DC2626!important;border-color:#FCA5A5!important;animation:uaPulse 1.2s infinite;}',
      '@keyframes uaPulse{0%,100%{box-shadow:0 0 0 0 rgba(220,38,38,0.55);}50%{box-shadow:0 0 0 10px rgba(220,38,38,0);}}',

      /* Live Voice HUD */
      '#unilag-a11y-hud{position:fixed;left:50%;bottom:76px;transform:translateX(-50%);z-index:10020;background:#14100E;color:#fff;border:1.5px solid #C59B27;border-radius:999px;padding:10px 16px;display:none;align-items:center;gap:12px;max-width:min(92vw,620px);box-shadow:0 18px 42px rgba(0,0,0,0.4);font-family:"Inter",system-ui,sans-serif;font-size:13px;line-height:1.35;}',
      '#unilag-a11y-hud.open{display:flex;}',
      '#ua-hud-dot{width:9px;height:9px;border-radius:50%;background:#EF4444;flex-shrink:0;animation:uaPulse 1.1s infinite;}',
      '#ua-hud-stop{background:#DC2626;color:#fff;border:none;border-radius:999px;padding:5px 11px;font-size:11.5px;font-weight:600;cursor:pointer;flex-shrink:0;}',

      /* Floating Universal Dictation Mic Pill */
      '#ua-float-mic{position:fixed;z-index:10010;display:none;align-items:center;gap:6px;padding:6px 11px;border-radius:999px;background:#6C0000;color:#fff;border:1.5px solid #C59B27;box-shadow:0 6px 18px rgba(0,0,0,0.26);font-family:"Inter",system-ui,sans-serif;font-size:11.5px;font-weight:600;cursor:pointer;}',
      '#ua-float-mic.is-live{background:#DC2626!important;border-color:#FECACA!important;}',

      /* Accessibility Drawer Panel */
      '#unilag-a11y-panel{position:fixed;left:18px;bottom:74px;width:min(385px,calc(100vw - 28px));max-height:min(78vh,660px);background:#FCFBF8;color:#1C1613;border:1.5px solid rgba(108,0,0,0.28);border-radius:16px;box-shadow:0 24px 64px rgba(0,0,0,0.34);display:none;flex-direction:column;overflow:hidden;z-index:9996;font-family:"Inter",system-ui,sans-serif;}',
      '#unilag-a11y-panel.open{display:flex;}',
      '.ua-p-head{background:#6C0000;color:#fff;padding:14px 16px;display:flex;align-items:center;justify-content:space-between;gap:10px;border-bottom:2px solid #C59B27;}',
      '.ua-p-head h2{margin:0;font-family:"Instrument Serif",Georgia,serif;font-size:21px;font-weight:400;line-height:1.1;color:#fff!important;}',
      '.ua-p-head small{display:block;font-family:"IBM Plex Mono",monospace;font-size:10px;color:#F7E5AE!important;text-transform:uppercase;letter-spacing:0.06em;margin-top:2px;}',
      '.ua-p-close{background:rgba(255,255,255,0.14);color:#fff;border:1px solid rgba(255,255,255,0.3);border-radius:8px;width:30px;height:30px;font-size:18px;cursor:pointer;line-height:1;}',
      '.ua-p-body{padding:14px 16px;overflow-y:auto;display:flex;flex-direction:column;gap:14px;}',
      '.ua-sec{display:flex;flex-direction:column;gap:8px;padding-bottom:12px;border-bottom:1px solid rgba(28,22,19,0.1);}',
      '.ua-sec:last-child{border-bottom:none;padding-bottom:0;}',
      '.ua-sec-title{font-family:"IBM Plex Mono",monospace;font-size:10.5px;text-transform:uppercase;letter-spacing:0.08em;color:#6C0000;font-weight:600;margin:0;}',
      '.ua-preset-btn{width:100%;padding:11px 13px;border-radius:10px;background:#1C1613;color:#FFE600;border:2px solid #C59B27;font-size:13px;font-weight:700;cursor:pointer;text-align:left;display:flex;flex-direction:column;gap:2px;}',
      '.ua-preset-btn span{font-size:11px;font-weight:400;color:#F5EFE0;}',
      '.ua-act-grid{display:grid;grid-template-columns:1fr;gap:7px;}',
      '.ua-act-btn{width:100%;padding:9px 12px;border-radius:9px;background:#6C0000;color:#fff;border:1px solid #6C0000;font-size:12.5px;font-weight:600;cursor:pointer;text-align:left;}',
      '.ua-act-btn.alt{background:#F5EFE0;color:#1C1613;border-color:rgba(197,155,39,0.55);}',
      '.ua-act-btn.is-live{background:#DC2626!important;color:#fff!important;border-color:#DC2626!important;}',
      '.ua-btn-row{display:flex;flex-wrap:wrap;gap:6px;}',
      '.ua-chip{flex:1;min-width:70px;padding:7px 8px;border-radius:8px;background:#fff;color:#1C1613;border:1px solid rgba(28,22,19,0.22);font-size:11.5px;font-weight:600;cursor:pointer;text-align:center;}',
      '.ua-chip.active{background:#6C0000;color:#fff;border-color:#6C0000;}',
      '.ua-tgl-row{display:flex;align-items:center;justify-content:space-between;gap:10px;font-size:12.5px;cursor:pointer;}',
      '.ua-tgl-row input{width:18px;height:18px;accent-color:#6C0000;cursor:pointer;flex-shrink:0;}',
      '.ua-sel-row{display:grid;grid-template-columns:1fr 1fr;gap:8px;}',
      '.ua-sel-row label{display:flex;flex-direction:column;gap:4px;font-size:11px;color:#5a4f47;font-weight:600;}',
      '.ua-sel-row select{padding:7px 8px;border-radius:8px;border:1px solid rgba(28,22,19,0.24);background:#fff;color:#1C1613;font-size:12px;}',
      '.ua-shortcuts{font-family:"IBM Plex Mono",monospace;font-size:10.5px;color:#5a4f47;line-height:1.65;background:#F5EFE0;padding:8px 10px;border-radius:8px;}',
      '.ua-reset-btn{width:100%;padding:9px;border-radius:9px;background:#fff;color:#6C0000;border:1px solid rgba(108,0,0,0.35);font-size:12.5px;font-weight:600;cursor:pointer;}',

      /* Preserve panel readability even inside high-contrast modes */
      'html.ua-hc-yellow #unilag-a11y-panel,html.ua-hc-yellow #unilag-a11y-hud{background:#000!important;border:2px solid #FFE600!important;}',
      'html.ua-hc-yellow .ua-chip.active,html.ua-hc-yellow .ua-act-btn{background:#FFE600!important;color:#000!important;}',

      '@media(max-width:560px){#unilag-a11y-root{left:10px;bottom:14px;}#ua-fab span.ua-fab-txt{display:none;}#unilag-a11y-panel{left:10px;right:10px;width:auto;bottom:66px;}}'
    ].join('\n');

    var st = document.createElement('style');
    st.id = 'unilag-a11y-styles';
    st.textContent = css;
    document.head.appendChild(st);
  }

  function setPanelOpen(open) {
    if (!panelEl || !fabEl) return;
    panelEl.classList.toggle('open', open);
    fabEl.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) {
      populateVoicesDropdown();
      syncPanelControls();
      announce('Accessibility and voice controls opened.');
      var firstBtn = panelEl.querySelector('button');
      if (firstBtn) setTimeout(function () { firstBtn.focus(); }, 30);
    } else {
      announce('Accessibility controls closed.');
    }
  }

  function mountUI() {
    injectStyles();
    ensureLiveRegions();

    // 1. Skip-to-main link
    var mainEl = document.querySelector('main');
    if (mainEl && !mainEl.id) mainEl.id = 'main-content';
    if (mainEl && !document.querySelector('.ua-skip-link')) {
      var skip = document.createElement('a');
      skip.href = '#' + mainEl.id;
      skip.className = 'ua-skip-link';
      skip.textContent = 'Skip to main content';
      document.body.insertBefore(skip, document.body.firstChild);
    }

    // 2. Reading Guide Bar
    guideEl = document.createElement('div');
    guideEl.id = 'ua-reading-guide';
    guideEl.setAttribute('aria-hidden', 'true');
    document.body.appendChild(guideEl);
    window.addEventListener('mousemove', function (e) {
      if (state.readingGuide && guideEl) {
        guideEl.style.top = Math.max(0, e.clientY - 23) + 'px';
      }
    }, { passive: true });

    // 3. Live Voice Status HUD
    hudEl = document.createElement('div');
    hudEl.id = 'unilag-a11y-hud';
    hudEl.setAttribute('role', 'status');
    hudEl.innerHTML = '<span id="ua-hud-dot" aria-hidden="true"></span><span id="ua-hud-text"></span><button type="button" id="ua-hud-stop">Stop</button>';
    document.body.appendChild(hudEl);
    hudTextEl = document.getElementById('ua-hud-text');
    hudStopBtn = document.getElementById('ua-hud-stop');
    hudStopBtn.addEventListener('click', function () {
      stopListening(false);
      stopSpeaking(false);
    });

    // 4. Floating Launcher + Voice Quick-Button (Bottom-Left)
    var root = document.createElement('div');
    root.id = 'unilag-a11y-root';
    root.innerHTML = [
      '<button type="button" id="ua-fab" aria-expanded="false" aria-controls="unilag-a11y-panel" aria-label="Open Accessibility and Voice Controls (Alt+A)" title="Accessibility &amp; Voice Controls (Alt+A)">',
      '  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#C59B27" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="4.5" r="2"/><path d="M4 9.5h16"/><path d="M12 9.5v5"/><path d="M8.5 21l3.5-6.5L15.5 21"/></svg>',
      '  <span class="ua-fab-txt">Accessibility</span>',
      '</button>',
      '<button type="button" id="ua-voice-fab" aria-pressed="false" aria-label="Start Voice Commands (Alt+V)" title="Voice Commands: navigate, search, read page (Alt+V)">',
      '  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><line x1="12" y1="17" x2="12" y2="22"/><line x1="8" y1="22" x2="16" y2="22"/></svg>',
      '  <span>Voice</span>',
      '</button>'
    ].join('');
    document.body.appendChild(root);

    // 5. Accessibility & Voice Control Panel
    panelEl = document.createElement('div');
    panelEl.id = 'unilag-a11y-panel';
    panelEl.setAttribute('role', 'dialog');
    panelEl.setAttribute('aria-label', 'UNILAG Library Accessibility and Voice Controls');
    panelEl.innerHTML = [
      '<div class="ua-p-head">',
      '  <div><h2>Accessibility &amp; Voice</h2><small>Visually Impaired &amp; Inclusive Suite</small></div>',
      '  <button type="button" class="ua-p-close" id="uaClosePanel" aria-label="Close accessibility panel">&times;</button>',
      '</div>',
      '<div class="ua-p-body">',
      '  <div class="ua-sec">',
      '    <button type="button" class="ua-preset-btn" id="uaViPresetBtn">',
      '      Visually Impaired Quick Mode (1-Click)',
      '      <span>AAA Yellow-on-Black, 130% text, focus narration &amp; auto-spoken AI replies</span>',
      '    </button>',
      '  </div>',
      '  <div class="ua-sec">',
      '    <p class="ua-sec-title">Voice Recognition, Typing &amp; Screen Reader</p>',
      '    <div class="ua-act-grid">',
      '      <button type="button" class="ua-act-btn" id="uaCmdBtn">Start Voice Commands (Alt+V)</button>',
      '      <button type="button" class="ua-act-btn alt" id="uaDictateBtn">Voice Type Active Field (Alt+D)</button>',
      '      <button type="button" class="ua-act-btn alt" id="uaReadBtn">Read Page Aloud (Alt+R)</button>',
      '    </div>',
      '    <label class="ua-tgl-row"><span>Speak links, buttons &amp; headings on focus/hover</span><input type="checkbox" id="uaTglScreenReader"></label>',
      '    <label class="ua-tgl-row"><span>Auto-read Ogbon AI answers aloud</span><input type="checkbox" id="uaTglAutoReadAI"></label>',
      '    <div class="ua-sel-row">',
      '      <label>Speech Speed<select id="uaRateSelect"><option value="0.75">0.75x (Slower)</option><option value="1">1.0x (Normal)</option><option value="1.25">1.25x (Faster)</option><option value="1.5">1.5x (Fast)</option></select></label>',
      '      <label>Recognition Accent<select id="uaLangSelect"><option value="en-NG">English (Nigeria)</option><option value="en-GB">English (UK)</option><option value="en-US">English (US)</option></select></label>',
      '    </div>',
      '    <label style="display:flex;flex-direction:column;gap:4px;font-size:11px;color:#5a4f47;font-weight:600">Reader Voice<select id="uaVoiceSelect" style="padding:7px 8px;border-radius:8px;border:1px solid rgba(28,22,19,0.24);background:#fff;color:#1C1613;font-size:12px"><option value="">Auto (Best English Voice)</option></select></label>',
      '  </div>',
      '  <div class="ua-sec">',
      '    <p class="ua-sec-title">Visual Contrast &amp; Color Modes</p>',
      '    <div class="ua-btn-row">',
      '      <button type="button" class="ua-chip" data-ua-contrast="default">Default</button>',
      '      <button type="button" class="ua-chip" data-ua-contrast="hc-yellow">Yellow/Black</button>',
      '      <button type="button" class="ua-chip" data-ua-contrast="hc-white">White/Black</button>',
      '      <button type="button" class="ua-chip" data-ua-contrast="sepia">Low Glare</button>',
      '      <button type="button" class="ua-chip" data-ua-contrast="mono">Grayscale</button>',
      '    </div>',
      '  </div>',
      '  <div class="ua-sec">',
      '    <p class="ua-sec-title">Text Magnification</p>',
      '    <div class="ua-btn-row">',
      '      <button type="button" class="ua-chip" data-ua-fs="100">100%</button>',
      '      <button type="button" class="ua-chip" data-ua-fs="115">115%</button>',
      '      <button type="button" class="ua-chip" data-ua-fs="130">130%</button>',
      '      <button type="button" class="ua-chip" data-ua-fs="150">150%</button>',
      '    </div>',
      '  </div>',
      '  <div class="ua-sec">',
      '    <p class="ua-sec-title">Reading &amp; Motor Assistance</p>',
      '    <label class="ua-tgl-row"><span>Dyslexia-friendly font &amp; wide spacing</span><input type="checkbox" id="uaTglDyslexia"></label>',
      '    <label class="ua-tgl-row"><span>Highlight links &amp; strong focus rings</span><input type="checkbox" id="uaTglLinks"></label>',
      '    <label class="ua-tgl-row"><span>Horizontal reading guide ruler</span><input type="checkbox" id="uaTglGuide"></label>',
      '    <label class="ua-tgl-row"><span>Pause animations &amp; reduce motion</span><input type="checkbox" id="uaTglMotion"></label>',
      '    <label class="ua-tgl-row"><span>Larger click/tap targets (motor aid)</span><input type="checkbox" id="uaTglTargets"></label>',
      '  </div>',
      '  <div class="ua-sec">',
      '    <p class="ua-sec-title">Keyboard Shortcuts</p>',
      '    <div class="ua-shortcuts">Alt+A: Panel &bull; Alt+V: Voice Cmds &bull; Alt+D: Voice Type<br>Alt+R: Read Page &bull; Alt+S / Esc: Stop Speech</div>',
      '    <button type="button" class="ua-reset-btn" id="uaResetBtn">Reset All Accessibility Settings</button>',
      '  </div>',
      '</div>'
    ].join('\n');
    document.body.appendChild(panelEl);

    fabEl = document.getElementById('ua-fab');
    quickVoiceBtn = document.getElementById('ua-voice-fab');

    fabEl.addEventListener('click', function () { setPanelOpen(!panelEl.classList.contains('open')); });
    quickVoiceBtn.addEventListener('click', function () { toggleVoiceCommands(); });
    document.getElementById('uaClosePanel').addEventListener('click', function () { setPanelOpen(false); });
    document.getElementById('uaViPresetBtn').addEventListener('click', function () { enableVisuallyImpairedPreset(); });
    document.getElementById('uaCmdBtn').addEventListener('click', function () { toggleVoiceCommands(); });
    document.getElementById('uaDictateBtn').addEventListener('click', function () { startDictation(floatMicField); });
    document.getElementById('uaReadBtn').addEventListener('click', function () { readPageAloud(); });
    document.getElementById('uaResetBtn').addEventListener('click', function () { resetAllSettings(); });

    Array.prototype.forEach.call(panelEl.querySelectorAll('[data-ua-contrast]'), function (btn) {
      btn.addEventListener('click', function () {
        setSetting('contrast', btn.getAttribute('data-ua-contrast'));
      });
    });
    Array.prototype.forEach.call(panelEl.querySelectorAll('[data-ua-fs]'), function (btn) {
      btn.addEventListener('click', function () {
        setSetting('fontScale', Number(btn.getAttribute('data-ua-fs')));
      });
    });

    var toggleMap = [
      ['uaTglScreenReader', 'screenReaderHover'],
      ['uaTglAutoReadAI', 'autoReadAI'],
      ['uaTglDyslexia', 'dyslexia'],
      ['uaTglLinks', 'highlightLinks'],
      ['uaTglGuide', 'readingGuide'],
      ['uaTglMotion', 'reduceMotion'],
      ['uaTglTargets', 'largeTargets']
    ];
    toggleMap.forEach(function (pair) {
      var el = document.getElementById(pair[0]);
      if (el) el.addEventListener('change', function () { setSetting(pair[1], !!el.checked); });
    });

    document.getElementById('uaRateSelect').addEventListener('change', function (e) {
      setSetting('speechRate', parseFloat(e.target.value) || 1.0);
    });
    document.getElementById('uaLangSelect').addEventListener('change', function (e) {
      setSetting('speechLang', e.target.value || 'en-NG');
    });
    document.getElementById('uaVoiceSelect').addEventListener('change', function (e) {
      setSetting('voiceName', e.target.value || '');
    });

    if (synthSupported && typeof window.speechSynthesis.onvoiceschanged !== 'undefined') {
      window.speechSynthesis.onvoiceschanged = populateVoicesDropdown;
    }
    populateVoicesDropdown();
    setupUniversalDictationHelper();
    applyAllSettings();

    // Hover & Focus screen reader narration
    document.addEventListener('focusin', function (e) { handleHoverOrFocus(e.target); });
    document.addEventListener('mouseover', function (e) { handleHoverOrFocus(e.target); }, { passive: true });

    // Global Keyboard Shortcuts
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        if (recMode) stopListening(false);
        if (isReadingPage || (synthSupported && window.speechSynthesis.speaking)) stopSpeaking(false);
        if (panelEl.classList.contains('open')) setPanelOpen(false);
        return;
      }
      if (!e.altKey || e.ctrlKey || e.metaKey) return;
      var k = String(e.key || '').toLowerCase();
      if (k === 'a') {
        e.preventDefault();
        setPanelOpen(!panelEl.classList.contains('open'));
      } else if (k === 'v') {
        e.preventDefault();
        toggleVoiceCommands();
      } else if (k === 'd') {
        e.preventDefault();
        startDictation();
      } else if (k === 'r') {
        e.preventDefault();
        readPageAloud();
      } else if (k === 's') {
        e.preventDefault();
        stopSpeaking(false);
        stopListening(false);
      }
    });
  }

  // Expose Public API for Ogbon AI, Ogbon Widget, and accessibility.html
  window.UNILAG_A11Y = {
    openPanel: function () { setPanelOpen(true); },
    closePanel: function () { setPanelOpen(false); },
    togglePanel: function () { setPanelOpen(!panelEl || !panelEl.classList.contains('open')); },
    enableVisuallyImpairedPreset: enableVisuallyImpairedPreset,
    resetAll: resetAllSettings,
    speak: speak,
    stopSpeaking: stopSpeaking,
    readPageAloud: readPageAloud,
    toggleVoiceCommands: toggleVoiceCommands,
    startDictation: startDictation,
    stopListening: stopListening,
    setSetting: setSetting,
    getState: function () { return Object.assign({}, state); },
    isAutoReadAI: function () { return !!state.autoReadAI; },
    supportsVoiceRecognition: function () { return !!SpeechRec; },
    supportsSpeechSynthesis: function () { return !!synthSupported; }
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountUI);
  } else {
    mountUI();
  }
})();
