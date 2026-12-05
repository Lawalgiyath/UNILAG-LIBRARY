/* University of Lagos Main Library - End-to-End Two-Way Voice Dialogue, Female Voice Narrator, Voice Typing & Visually Impaired Suite (WCAG 2.1 AA+/AAA) */
(function () {
  'use strict';

  if (typeof window === 'undefined' || typeof document === 'undefined') return;
  if (window.UNILAG_A11Y) return;

  var STORAGE_KEY = 'unilag_a11y_v2';
  var GREET_SESSION_KEY = 'unilag_a11y_greeted_v2';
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
    dialogueMode: false,       // Full continuous two-way listening loop across turns & pages
    autoGreet: true,           // Automatically speak welcome prompt on load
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
      } else if (kind === 'stop') {
        osc.frequency.setValueAtTime(620, now);
        osc.frequency.exponentialRampToValueAtTime(380, now + 0.11);
      } else {
        osc.frequency.setValueAtTime(520, now);
      }
      gain.gain.setValueAtTime(0.001, now);
      gain.gain.exponentialRampToValueAtTime(0.075, now + 0.02);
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
    'female', 'woman', 'girl', 'allison', 'joanna', 'kendra', 'kimberly', 'salli'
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
      if (sc > bestScore) {
        bestScore = sc;
        best = voices[j];
      }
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
    // Always pause microphone while assistant speaks to prevent self-hearing echo loop
    if (recMode && !opts.keepListening) {
      stopListening(true);
    }
    stopSpeaking(true);
    var gen = speechGeneration;
    activeChunkQueue = splitIntoChunks(clean, 200);
    if (!activeChunkQueue.length) return false;

    isSpeakingNow = true;
    var startedAny = false;
    var idx = 0;
    var chosenVoice = pickFemaleVoice();

    if (opts.logToDialogue !== false) {
      appendDialogueLog('Assistant', clean);
    }
    updateDialogueUI('Speaking...');

    // Detect autoplay block if browser refuses speech without prior user gesture
    var autoplayGuard = setTimeout(function () {
      if (gen === speechGeneration && !startedAny && !window.speechSynthesis.speaking) {
        isSpeakingNow = false;
        updateDialogueUI();
        if (typeof opts.onBlocked === 'function') opts.onBlocked();
      }
    }, 550);

    function finishAll() {
      clearTimeout(autoplayGuard);
      if (gen !== speechGeneration) return;
      isSpeakingNow = false;
      updateReadButtonsUI();
      updateDialogueUI();
      if (typeof opts.onEnd === 'function') {
        opts.onEnd();
      } else if (opts.listenAfter && !isNavigatingAway) {
        scheduleListenBack(340);
      }
    }

    function speakNext() {
      if (gen !== speechGeneration) return;
      if (idx >= activeChunkQueue.length) {
        finishAll();
        return;
      }
      var u = new SpeechSynthesisUtterance(activeChunkQueue[idx++]);
      u.rate = Math.min(1.8, Math.max(0.65, parseFloat(state.speechRate) || 0.98));
      u.pitch = 1.04;
      u.lang = (chosenVoice && chosenVoice.lang) ? chosenVoice.lang : (state.speechLang || 'en-GB');
      if (chosenVoice) u.voice = chosenVoice;
      u.onstart = function () {
        startedAny = true;
        clearTimeout(autoplayGuard);
      };
      u.onend = function () { speakNext(); };
      u.onerror = function (ev) {
        clearTimeout(autoplayGuard);
        if (gen !== speechGeneration) return;
        if (ev && (ev.error === 'not-allowed' || ev.error === 'interrupted') && !startedAny) {
          isSpeakingNow = false;
          updateDialogueUI();
          if (typeof opts.onBlocked === 'function') opts.onBlocked();
          return;
        }
        speakNext();
      };
      try {
        window.speechSynthesis.speak(u);
      } catch (e) {
        finishAll();
      }
    }
    updateReadButtonsUI();
    speakNext();
    return true;
  }

  /* ---------------- Page Narration & Page Summary ---------------- */
  function collectReadableBlocks() {
    var root = document.querySelector('main') || document.body;
    var nodes = root.querySelectorAll('h1, h2, h3, h4, p, li, td, th, blockquote, .auth-perk');
    var blocks = [];
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (el.closest('#unilag-a11y-root, #unilag-a11y-panel, #unilag-a11y-dialogue, #ua-top-banner, #ogbon-widget-root, .drawer, .sov, script, style, [aria-hidden="true"]')) continue;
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
    var msg = 'You are currently on ' + title + '. ';
    if (h1Txt && h1Txt.toLowerCase() !== title.toLowerCase()) msg += 'Main heading: ' + h1Txt + '. ';
    if (headings.length) msg += 'Sections on this page include: ' + headings.join(', ') + '. ';
    msg += 'Say read page to hear everything, or say read out commands to hear all voice commands.';
    speak(msg, { listenAfter: state.dialogueMode });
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
    if (recMode) stopListening(true);
    var blocks = collectReadableBlocks();
    if (!blocks.length) {
      speak(document.title || 'University of Lagos Library.', { listenAfter: state.dialogueMode });
      return;
    }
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
        if (state.dialogueMode) {
          speak('I have finished reading this page. What would you like to do next?', { listenAfter: true });
        } else {
          showHud('Finished reading page.', 2600);
        }
        return;
      }
      var item = pageReadQueue[pageReadIdx++];
      currentHighlightedEl = item.el;
      item.el.classList.add('ua-speaking-focus');
      try {
        item.el.scrollIntoView({ behavior: state.reduceMotion ? 'auto' : 'smooth', block: 'center' });
      } catch (e) { }

      var chunks = splitIntoChunks(item.text, 200);
      var cIdx = 0;
      var chosenVoice = pickFemaleVoice();
      function nextChunk() {
        if (gen !== speechGeneration || !isReadingPage) return;
        if (cIdx >= chunks.length) {
          nextBlock();
          return;
        }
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

  /* ---------------- Full Spoken Command Guide ("Read Out Commands") ---------------- */
  var COMMAND_GUIDE_ITEMS = [
    { cmd: 'Listen', desc: 'Starts or wakes up the full two-way voice conversation assistant.' },
    { cmd: 'Read out commands', desc: 'Reads out every available voice command and explains what it does.' },
    { cmd: 'Go home / Open catalogue / Open databases / Open Ogbon AI / Where to publish / Open services / Open OER / Open news / Open contact / Sign in / Go back', desc: 'Navigates directly to any page on the UNILAG Library portal.' },
    { cmd: 'Search for [topic]', desc: 'Searches the University of Lagos OPAC book catalogue immediately. Example: Search for constitutional law.' },
    { cmd: 'Ask Ogbon [question]', desc: 'Sends your spoken study or library question straight to Ogbon AI and reads the full answer aloud.' },
    { cmd: 'Read page / Summarize page / Where am I', desc: 'Reads the entire current page aloud sentence by sentence, or gives a quick spoken summary of where you are.' },
    { cmd: 'Voice type', desc: 'Dictates your speech into any focused search bar, form field, or chat box.' },
    { cmd: 'Scroll down / Scroll up / Top of page / Bottom of page', desc: 'Moves smoothly through the current page hands-free.' },
    { cmd: 'Visually impaired mode / High contrast / Bigger text / Smaller text / Dyslexia font / Reset settings', desc: 'Switches high-contrast yellow-on-black AAA display, enlarges text up to 150 percent, or resets visual settings.' },
    { cmd: 'Pause / Resume / Stop reading / Stop listening', desc: 'Controls narration or ends the two-way voice listening dialogue.' }
  ];

  function readOutAllCommands() {
    openDialogueCard(true);
    var speechParts = [
      'Here are all the voice commands you can use on the University of Lagos Library portal, and what each one does.',
      'First, for navigation: say go home, open catalogue, open databases, open Ogbon AI, where to publish, open services, open OER, open news, open contact, sign in, or go back.',
      'Second, to search for books: say search for followed by your topic, for example, search for constitutional law.',
      'Third, to talk to Ogbon AI: say ask Ogbon followed by any study question or library question, and I will read the full answer back to you.',
      'Fourth, to hear the page: say read page to listen to the entire page, or say where am I or summarize page for a quick overview. Say scroll down, scroll up, pause, resume, or stop reading at any time.',
      'Fifth, for voice typing: focus any input or search box and say voice type, or press Alt plus D, to speak instead of typing.',
      'Sixth, for visual settings: say visually impaired mode for yellow-on-black large text and automatic narration, or say bigger text, smaller text, high contrast, dyslexia font, or reset settings.',
      'Finally, say stop listening or goodbye whenever you want to end our voice conversation.',
      'I am listening now. What would you like to do?'
    ];
    speak(speechParts.join(' '), { listenAfter: true });
  }

  /* ---------------- Speech Recognition (Two-Way Dialogue + Wake Word + Voice Typing) ---------------- */
  var SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  var activeRec = null;
  var recMode = null; // 'dialogue' | 'standby' | 'dictate'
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
    updateDialogueUI();
  }

  function scheduleListenBack(delayMs) {
    clearTimeout(listenBackTimer);
    if (!SpeechRec || isNavigatingAway) return;
    listenBackTimer = setTimeout(function () {
      if (isSpeakingNow || isReadingPage || isNavigatingAway) return;
      if (state.dialogueMode) {
        startVoiceListening('dialogue');
      }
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
    if (el.placeholder) return el.placeholder.slice(0, 48);
    return 'text field';
  }

  function startDictation(targetEl, opts) {
    opts = opts || {};
    if (!SpeechRec) {
      var msg = 'Voice typing requires Chrome, Edge, or Safari over HTTPS.';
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
      var noField = 'Please focus any text or search box first, then say voice type or press Alt plus D.';
      showHud(noField, 3500);
      speak(noField, { listenAfter: state.dialogueMode });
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
      var rec = createRecognizer(langToUse);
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
          if (event.results[i].isFinal) finalAccum += t + ' ';
          else interim += t;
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
          errMsg = 'Microphone permission was denied. Please click the lock icon in your browser address bar and allow Microphone access.';
        } else if (ev && ev.error === 'no-speech') {
          errMsg = 'No speech detected. Tap the microphone again and speak clearly.';
        }
        stopListening(true);
        showHud(errMsg, 4500);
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
          } else if (state.dialogueMode && savedTarget && savedTarget.id === 'ogInput') {
            var form = document.getElementById('ogComposer');
            if (form) form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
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

  /* ---------------- Hands-Free Voice Command & Dialogue Engine ---------------- */
  var NAV_ROUTES = [
    { keys: ['home', 'main page', 'homepage', 'start page'], url: 'index.html', label: 'Library Home' },
    { keys: ['catalogue', 'catalog', 'search books', 'opac', 'find books', 'library search'], url: 'search.html', label: 'Catalogue and Search' },
    { keys: ['database', 'databases', 'e-database', 'e-databases', 'subscribed', 'sciencedirect', 'jstor'], url: 'databases.html', label: 'Subscribed E-Databases' },
    { keys: ['ogbon', 'ai assistant', 'ask ai', 'study coach', 'open ai', 'chatbot'], url: 'ogbon.html', label: 'Ogbon AI Assistant' },
    { keys: ['publish', 'journal', 'journals', 'accredited', 'scopus', 'ajol'], url: 'journals-accredited.html', label: 'Where to Publish Accredited Journals' },
    { keys: ['open educational', 'oer', 'free textbooks', 'textbooks'], url: 'oer.html', label: 'Open Educational Resources' },
    { keys: ['service', 'services', 'multimedia', 'studio', 'learning commons', 'makerspace'], url: 'services.html', label: 'Services and Spaces' },
    { keys: ['accessibility', 'disability', 'inclusion'], url: 'accessibility.html', label: 'Accessibility and Inclusion' },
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

  function activateFullDialogue(announceWelcome) {
    state.dialogueMode = true;
    state.autoReadAI = true;
    saveState();
    applyAllSettings();
    openDialogueCard(true);
    if (announceWelcome) {
      speak(
        'I am listening. I am your University of Lagos Library voice assistant. ' +
        'You can say read out commands to hear every voice command and what it does, ' +
        'or tell me directly what you need, such as search for a book, ask Ogbon AI, open databases, or read this page.',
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
    if (sayBye) {
      speak('Voice dialogue turned off. Whenever you need me again, press Alt plus V or click the Voice button.', { listenAfter: false });
    }
    updateDialogueUI();
  }

  function executeVoiceCommand(rawTranscript) {
    var raw = String(rawTranscript || '').trim();
    var cmd = raw.toLowerCase().replace(/[.,!?]+/g, '').replace(/\s+/g, ' ').trim();
    if (!cmd) return;

    appendDialogueLog('You', raw);
    idleSilenceRetries = 0;

    // 1. Wake word: "Listen" / "Hey Library" / "Start listening"
    if (/^(listen|listening|hey library|hello library|start|start listening|wake up|i have a disability|i am visually impaired|i am blind|help me)$/.test(cmd)) {
      activateFullDialogue(true);
      return;
    }

    // 2. End dialogue: "Stop listening" / "Goodbye"
    if (/^(stop listening|exit voice|turn off voice|goodbye|bye|cancel dialogue|close dialogue)$/.test(cmd)) {
      deactivateDialogue(true);
      return;
    }

    // 3. Read out ALL commands and what they do
    if (/read out command|read command|list command|all command|voice command|what are the command|what can i say|voice help/.test(cmd)) {
      readOutAllCommands();
      return;
    }

    // 4. Direct "Ask Ogbon <question>"
    var askMatch = cmd.match(/^(?:ask ogbon|ask ai|ask the ai|hey ogbon|ogbon)\s+(.+)$/i);
    if (askMatch && askMatch[1]) {
      var q = askMatch[1].trim();
      var ogInput = document.getElementById('ogInput');
      var ogForm = document.getElementById('ogComposer');
      if (ogInput && ogForm) {
        ogInput.value = q;
        ogInput.dispatchEvent(new Event('input', { bubbles: true }));
        showHud('Asking Ogbon: "' + q + '"', 3000);
        speak('Sending your question to Ogbon AI. Please hold on while I prepare the answer.', { listenAfter: false });
        ogForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      } else {
        isNavigatingAway = true;
        speak('Opening Ogbon AI to answer your question.', {
          onEnd: function () { window.location.href = 'ogbon.html?q=' + encodeURIComponent(q); }
        });
      }
      return;
    }

    // 5. Direct "Search for <topic>"
    var searchMatch = cmd.match(/^(?:search for|search|find books on|find books about|find|look up)\s+(.+)$/i);
    if (searchMatch && searchMatch[1]) {
      var term = searchMatch[1].trim();
      isNavigatingAway = true;
      speak('Searching the UNILAG library catalogue for ' + term + '.', {
        onEnd: function () { window.location.href = 'search.html?q=' + encodeURIComponent(term); }
      });
      return;
    }

    // 6. Page overview / where am I
    if (/^(where am i|what page is this|summarize page|summarise page|page summary|describe page)/.test(cmd)) {
      summarizeCurrentPage();
      return;
    }

    // 7. Reading / speech controls
    if (/^(read page|read this page|read aloud|start reading|narrate)/.test(cmd)) {
      readPageAloud();
      return;
    }
    if (/^(stop reading|stop speaking|be quiet|silence|mute|stop)$/.test(cmd)) {
      stopSpeaking(false);
      showHud('Stopped speaking.', 2000);
      if (state.dialogueMode) scheduleListenBack(500);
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

    // 8. Scrolling & history
    if (/^(scroll down|page down|move down|go down)/.test(cmd)) {
      window.scrollBy({ top: Math.round(window.innerHeight * 0.72), behavior: state.reduceMotion ? 'auto' : 'smooth' });
      speak('Scrolled down.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/^(scroll up|page up|move up|go up)/.test(cmd)) {
      window.scrollBy({ top: -Math.round(window.innerHeight * 0.72), behavior: state.reduceMotion ? 'auto' : 'smooth' });
      speak('Scrolled up.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/^(top of page|go to top|scroll to top|back to top)/.test(cmd)) {
      window.scrollTo({ top: 0, behavior: state.reduceMotion ? 'auto' : 'smooth' });
      speak('Returned to the top of the page.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/^(bottom of page|go to bottom|scroll to bottom)/.test(cmd)) {
      window.scrollTo({ top: document.body.scrollHeight, behavior: state.reduceMotion ? 'auto' : 'smooth' });
      speak('Moved to the bottom of the page.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/^(go back|previous page|back)$/.test(cmd)) {
      isNavigatingAway = true;
      speak('Going back to the previous page.', {
        onEnd: function () { window.history.back(); }
      });
      return;
    }

    // 9. Visual & Accessibility toggles
    if (/visually impaired mode|blind mode|low vision mode/.test(cmd)) {
      enableVisuallyImpairedPreset();
      return;
    }
    if (/high contrast|yellow contrast|yellow on black/.test(cmd)) {
      setSetting('contrast', 'hc-yellow');
      speak('High contrast yellow on black is now enabled.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/dark mode|white on black|dark contrast/.test(cmd)) {
      setSetting('contrast', 'hc-white');
      speak('High contrast white on black is now enabled.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/normal contrast|default colors|normal colors/.test(cmd)) {
      setSetting('contrast', 'default');
      speak('Default contrast restored.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/bigger text|larger text|increase text|zoom in/.test(cmd)) {
      var scales = [100, 115, 130, 150];
      var curI = scales.indexOf(Number(state.fontScale));
      var nextScale = scales[Math.min(scales.length - 1, (curI < 0 ? 0 : curI) + 1)];
      setSetting('fontScale', nextScale);
      speak('Text size increased to ' + nextScale + ' percent.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/smaller text|decrease text|zoom out/.test(cmd)) {
      var scales2 = [100, 115, 130, 150];
      var curI2 = scales2.indexOf(Number(state.fontScale));
      var prevScale = scales2[Math.max(0, (curI2 < 0 ? 1 : curI2) - 1)];
      setSetting('fontScale', prevScale);
      speak('Text size reduced to ' + prevScale + ' percent.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/normal text/.test(cmd)) {
      setSetting('fontScale', 100);
      speak('Text size reset to 100 percent.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/dyslexia/.test(cmd)) {
      setSetting('dyslexia', !state.dyslexia);
      speak('Dyslexia friendly reading mode is now ' + (state.dyslexia ? 'on.' : 'off.'), { listenAfter: state.dialogueMode });
      return;
    }
    if (/screen reader on|turn on screen reader|enable screen reader/.test(cmd)) {
      setSetting('screenReaderHover', true);
      speak('Screen reader hover and focus announcements are now enabled.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/screen reader off|turn off screen reader|disable screen reader/.test(cmd)) {
      setSetting('screenReaderHover', false);
      speak('Screen reader hover announcements disabled.', { listenAfter: state.dialogueMode });
      return;
    }
    if (/reset settings|reset accessibility|clear settings/.test(cmd)) {
      resetAllSettings();
      return;
    }

    // 10. Dictate command
    if (/^(voice type|dictate|start typing)/.test(cmd)) {
      startDictation();
      return;
    }

    // 11. Page Navigation
    for (var i = 0; i < NAV_ROUTES.length; i++) {
      var route = NAV_ROUTES[i];
      for (var k = 0; k < route.keys.length; k++) {
        if (cmd.indexOf(route.keys[k]) !== -1) {
          isNavigatingAway = true;
          speak('Opening ' + route.label + '.', {
            onEnd: function () { window.location.href = route.url; }
          });
          return;
        }
      }
    }

    // 12. If we are already on Ogbon AI in Dialogue Mode, treat any natural spoken sentence as a question for Ogbon AI!
    var onOgbonInput = document.getElementById('ogInput');
    var onOgbonForm = document.getElementById('ogComposer');
    if (onOgbonInput && onOgbonForm && raw.split(/\s+/).length >= 3) {
      onOgbonInput.value = raw;
      onOgbonInput.dispatchEvent(new Event('input', { bubbles: true }));
      speak('Asking Ogbon AI. One moment please.', { listenAfter: false });
      onOgbonForm.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
      return;
    }

    speak('I heard ' + raw + ', which is not a recognized command. Say read out commands to hear all available commands, or tell me what you would like to open.', {
      listenAfter: state.dialogueMode
    });
  }

  function startVoiceListening(mode) {
    mode = mode || 'dialogue';
    if (!SpeechRec) {
      var msg = 'Voice recognition requires Google Chrome, Microsoft Edge, or Safari over HTTPS.';
      showHud(msg, 4500);
      speak(msg);
      return false;
    }
    if (isSpeakingNow || isReadingPage) {
      stopSpeaking(true);
    }
    if (recMode === mode && activeRec) {
      return true;
    }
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
        updateDialogueUI('Listening for your voice...');
        showHud('Listening... Say "Listen", "Read out commands", "Read page", or "Ask Ogbon ...".', 0, true);
        announce('Microphone is listening.', true);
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
        if (!retried && ev && ev.error === 'language-not-supported' && langToUse !== 'en-US') {
          launchCmd('en-US', true);
          return;
        }
        if (ev && ev.error === 'not-allowed') {
          stopListening(true);
          state.dialogueMode = false;
          saveState();
          var blockedMsg = 'Microphone permission was blocked. Please click the lock icon next to library.unilag.edu.ng and allow Microphone access, then click Start Voice Dialogue again.';
          showHud(blockedMsg, 6000);
          speak(blockedMsg, { listenAfter: false });
          return;
        }
        if (ev && ev.error === 'no-speech') {
          stopListening(true);
          if (state.dialogueMode && idleSilenceRetries < 3) {
            idleSilenceRetries++;
            updateDialogueUI('Waiting for your voice...');
            scheduleListenBack(450);
          } else if (state.dialogueMode) {
            idleSilenceRetries = 0;
            updateDialogueUI('Standing by (click Speak Now or press Alt+V)');
            speak('I am standing by whenever you are ready. Press Alt plus V or tap Speak Now to continue.', { listenAfter: false });
          } else {
            showHud('No speech heard. Press Alt+V or click Voice to try again.', 3500);
          }
          return;
        }
        stopListening(true);
        showHud('Voice recognition paused (' + (ev && ev.error ? ev.error : 'retry') + '). Press Alt+V to retry.', 3800);
      };
      rec.onend = function () {
        var finalCmd = heardFinal.trim();
        var wasStandby = (recMode === 'standby');
        stopListening(false);
        if (finalCmd) {
          if (wasStandby && !state.dialogueMode) {
            // In initial standby after page greeting, if they say "listen" or any valid command, process it!
            executeVoiceCommand(finalCmd);
          } else {
            executeVoiceCommand(finalCmd);
          }
        } else if (!hadError && state.dialogueMode && idleSilenceRetries < 3) {
          idleSilenceRetries++;
          scheduleListenBack(450);
        }
      };
      try {
        rec.start();
      } catch (e) {
        stopListening(true);
        showHud('Could not start microphone: ' + e.message, 3500);
      }
    }

    launchCmd(state.speechLang || 'en-NG', false);
    return true;
  }

  function toggleVoiceCommands() {
    if (recMode === 'dialogue' || recMode === 'standby') {
      deactivateDialogue(false);
      showHud('Voice listening stopped.', 2200);
      return false;
    }
    activateFullDialogue(!state.dialogueMode);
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
    updateDialogueUI();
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
    state.dialogueMode = true;
    saveState();
    applyAllSettings();
    openDialogueCard(true);
    speak(
      'Visually Impaired Mode is now active. Yellow on black high contrast, 130 percent text, focus narration, and two-way voice dialogue are all turned on. ' +
      'Say read out commands to hear all voice commands, or tell me what you would like to do.',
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
    showHud('All accessibility settings reset to default.', 3000);
    announce('All accessibility settings reset to default.');
  }

  /* ---------------- Screen Reader Hover / Focus Narration ---------------- */
  var hoverTimer = null;
  var lastSpokenNode = null;
  function describeElement(el) {
    if (!el || el.closest('#unilag-a11y-hud, #unilag-a11y-dialogue')) return '';
    var tag = el.tagName;
    var role = el.getAttribute('role') || '';
    var label = el.getAttribute('aria-label') || el.getAttribute('title') || '';
    if (!label && (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT')) label = getFieldLabel(el);
    if (!label) label = cleanTextForSpeech(el.innerText || el.textContent || '');
    label = label.slice(0, 140);
    if (!label) return '';
    if (tag === 'A') return 'Link: ' + label;
    if (tag === 'BUTTON' || role === 'button') return 'Button: ' + label;
    if (tag === 'INPUT' || tag === 'TEXTAREA') return 'Input field: ' + label + '. Press Alt plus D to voice type.';
    if (tag === 'SELECT') return 'Dropdown menu: ' + label;
    if (/^H[1-4]$/.test(tag)) return 'Heading: ' + label;
    return label;
  }

  function handleHoverOrFocus(el) {
    if (!state.screenReaderHover || isReadingPage || isSpeakingNow || recMode) return;
    if (!el || el === lastSpokenNode) return;
    var target = el.closest('a, button, input, textarea, select, h1, h2, h3, h4, [role="button"], .arch-card');
    if (!target || target === lastSpokenNode) return;
    clearTimeout(hoverTimer);
    hoverTimer = setTimeout(function () {
      if (!state.screenReaderHover || isReadingPage || isSpeakingNow || recMode) return;
      var desc = describeElement(target);
      if (desc) {
        lastSpokenNode = target;
        speak(desc, { logToDialogue: false, listenAfter: false });
      }
    }, 260);
  }

  /* ---------------- Floating Universal Dictation Mic Pill ---------------- */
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
    floatMicBtn.style.top = Math.max(8, rect.top - 36) + 'px';
    floatMicBtn.style.left = Math.min(window.innerWidth - 138, Math.max(8, rect.right - 130)) + 'px';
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
    floatMicBtn.addEventListener('mousedown', function (e) { e.preventDefault(); });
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
          if (recMode !== 'dictate') floatMicBtn.style.display = 'none';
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

  /* ---------------- UI Construction (Top Welcome Ribbon + Two-Way Dialogue Card + Controls Drawer) ---------------- */
  var hudEl = null;
  var hudTextEl = null;
  var hudStopBtn = null;
  var hudTimer = null;
  var panelEl = null;
  var dialogueEl = null;
  var dialogueStatusEl = null;
  var dialogueLogEl = null;
  var fabEl = null;
  var quickVoiceBtn = null;
  var guideEl = null;
  var topBannerEl = null;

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

  function appendDialogueLog(speaker, text) {
    if (!dialogueLogEl || !text) return;
    var row = document.createElement('div');
    row.className = 'ua-dlg-msg ' + (speaker === 'You' ? 'user' : 'bot');
    row.innerHTML = '<strong>' + speaker + ':</strong> ' + String(text).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    dialogueLogEl.appendChild(row);
    while (dialogueLogEl.children.length > 16) dialogueLogEl.removeChild(dialogueLogEl.firstChild);
    dialogueLogEl.scrollTop = dialogueLogEl.scrollHeight;
  }

  function openDialogueCard(open) {
    if (!dialogueEl) return;
    dialogueEl.classList.toggle('open', !!open);
    updateDialogueUI();
  }

  function updateDialogueUI(customStatus) {
    if (!dialogueStatusEl) return;
    if (customStatus) {
      dialogueStatusEl.textContent = customStatus;
    } else if (recMode === 'dialogue' || recMode === 'standby') {
      dialogueStatusEl.textContent = 'Listening for your voice...';
    } else if (isSpeakingNow) {
      dialogueStatusEl.textContent = 'Assistant speaking...';
    } else if (state.dialogueMode) {
      dialogueStatusEl.textContent = 'Voice dialogue ready (press Alt+V or Speak Now)';
    } else {
      dialogueStatusEl.textContent = 'Voice dialogue paused';
    }
    var speakNowBtn = document.getElementById('uaDlgSpeakBtn');
    if (speakNowBtn) {
      var live = (recMode === 'dialogue' || recMode === 'standby');
      speakNowBtn.classList.toggle('is-live', live);
      speakNowBtn.textContent = live ? 'Listening...' : 'Speak Now';
    }
  }

  function updateVoiceButtonsUI() {
    var cmdActive = (recMode === 'dialogue' || recMode === 'standby');
    var dictActive = recMode === 'dictate';
    if (quickVoiceBtn) {
      quickVoiceBtn.classList.toggle('is-live', cmdActive || state.dialogueMode);
      quickVoiceBtn.setAttribute('aria-pressed', (cmdActive || state.dialogueMode) ? 'true' : 'false');
      var qSp = quickVoiceBtn.querySelector('span');
      if (qSp) qSp.textContent = cmdActive ? 'Listening...' : (state.dialogueMode ? 'Voice On' : 'Voice');
    }
    var panelVoiceBtn = document.getElementById('uaCmdBtn');
    if (panelVoiceBtn) {
      panelVoiceBtn.classList.toggle('is-live', cmdActive || state.dialogueMode);
      panelVoiceBtn.textContent = (cmdActive || state.dialogueMode) ? 'Stop Voice Dialogue (Alt+V)' : 'Start Two-Way Voice Dialogue (Alt+V)';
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
      ['uaTglAutoGreet', 'autoGreet'],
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
    english.sort(function (a, b) { return scoreFemaleVoice(b) - scoreFemaleVoice(a); });
    var list = english.length ? english : voices.slice(0, 20);
    var bestAuto = pickFemaleVoice();
    sel.innerHTML = '<option value="">Auto Female (' + (bestAuto ? bestAuto.name.slice(0, 28) : 'Default') + ')</option>' + list.map(function (v) {
      var s = (v.name === state.voiceName) ? ' selected' : '';
      return '<option value="' + v.name.replace(/"/g, '&quot;') + '"' + s + '>' + v.name + ' (' + v.lang + ')</option>';
    }).join('');
  }

  /* ---------------- Automatic Page-Load Female Voice Greeting ---------------- */
  function runPageLoadGreeting() {
    if (!state.autoGreet && !state.dialogueMode) return;

    var alreadyGreeted = false;
    try { alreadyGreeted = sessionStorage.getItem(GREET_SESSION_KEY) === '1'; } catch (e) { }

    // If full Dialogue Mode is already ON across page navigation, announce the new page and resume listening!
    if (state.dialogueMode) {
      openDialogueCard(true);
      var pageTitle = document.title ? document.title.split('|')[0].trim() : 'University of Lagos Library';
      var arrivalMsg = 'You are now on ' + pageTitle + '. Say read page, read out commands, or tell me what you need.';
      speak(arrivalMsg, {
        listenAfter: true,
        onBlocked: function () {
          updateDialogueUI('Tap Speak Now or press Spacebar to resume voice dialogue.');
        }
      });
      return;
    }

    // First arrival in this browser session: greet warmly in female voice and invite user to say "Listen"
    if (!alreadyGreeted) {
      var welcomePrompt =
        'Welcome to the University of Lagos Main Library. ' +
        'If you are a person with a disability or visually impaired, say Listen, or tap the Voice Assistant bar at the top of the screen to begin a hands-free voice conversation.';

      function tryGreet(fromUserGesture) {
        if (alreadyGreeted) return;
        speak(welcomePrompt, {
          logToDialogue: false,
          onEnd: function () {
            alreadyGreeted = true;
            try { sessionStorage.setItem(GREET_SESSION_KEY, '1'); } catch (e) { }
            if (fromUserGesture && SpeechRec) {
              startVoiceListening('standby');
            }
          },
          onBlocked: function () {
            // Browser autoplay policy blocked audio before first user gesture:
            // Show prominent accessible top bar & replay automatically on first tap/click on that bar
            if (topBannerEl) topBannerEl.classList.add('ua-banner-highlight');
          }
        });
      }

      // Wait briefly for browser TTS voices (especially female voices) to finish loading
      var greetedTriggered = false;
      function triggerOnce() {
        if (greetedTriggered) return;
        greetedTriggered = true;
        tryGreet(false);
      }
      if (synthSupported && (window.speechSynthesis.getVoices() || []).length > 0) {
        setTimeout(triggerOnce, 350);
      } else {
        setTimeout(triggerOnce, 900);
      }
    }
  }

  function injectStyles() {
    var css = [
      '.ua-sr-only{position:absolute!important;width:1px!important;height:1px!important;padding:0!important;margin:-1px!important;overflow:hidden!important;clip:rect(0,0,0,0)!important;white-space:nowrap!important;border:0!important;}',
      '.ua-skip-link{position:fixed;top:-90px;left:16px;z-index:10050;background:#6C0000;color:#fff;padding:12px 18px;border-radius:10px;font-family:"Inter",system-ui,sans-serif;font-size:14px;font-weight:700;text-decoration:none;border:2px solid #C59B27;box-shadow:0 10px 28px rgba(0,0,0,0.35);transition:top .15s ease;}',
      '.ua-skip-link:focus{top:14px;outline:3px solid #FFD400;outline-offset:2px;}',

      /* Top Accessible Voice Assistance Ribbon */
      '#ua-top-banner{background:#181210;color:#FAF4E4;border-bottom:1.5px solid #C59B27;padding:7px 16px;font-family:"Inter",system-ui,sans-serif;font-size:12.5px;display:flex;align-items:center;justify-content:center;gap:12px;flex-wrap:wrap;z-index:9900;position:relative;}',
      '#ua-top-banner.ua-banner-hidden{display:none;}',
      '#ua-top-banner strong{color:#F7E5AE;font-weight:600;}',
      '.ua-tb-btn{background:#6C0000;color:#fff;border:1px solid #C59B27;border-radius:999px;padding:4px 12px;font-size:11.5px;font-weight:600;cursor:pointer;display:inline-flex;align-items:center;gap:6px;}',
      '.ua-tb-btn:hover{background:#8A0000;}',
      '.ua-tb-btn.alt{background:transparent;color:#F7E5AE;border-color:rgba(247,229,174,0.45);}',
      '.ua-tb-dismiss{background:none;border:none;color:rgba(255,255,255,0.65);font-size:16px;cursor:pointer;padding:0 6px;line-height:1;}',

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

      /* Sepia & Monochrome */
      'html.ua-sepia body{filter:sepia(0.28) contrast(0.96);background:#F4ECD8!important;}',
      'html.ua-mono body{filter:grayscale(1) contrast(1.08);}',

      /* Dyslexia Friendly Mode */
      'html.ua-dyslexia body,html.ua-dyslexia p,html.ua-dyslexia li,html.ua-dyslexia a,html.ua-dyslexia span,html.ua-dyslexia button,html.ua-dyslexia input,html.ua-dyslexia textarea{font-family:Verdana,Arial,Helvetica,sans-serif!important;letter-spacing:0.06em!important;word-spacing:0.14em!important;line-height:1.85!important;}',

      /* Highlight Links & Strong Keyboard Focus */
      'html.ua-highlight-links a{text-decoration:underline!important;text-underline-offset:3px!important;font-weight:600!important;}',
      'html.ua-highlight-links :focus,html.ua-highlight-links :focus-visible{outline:3px solid #FFD400!important;outline-offset:3px!important;box-shadow:0 0 0 5px rgba(108,0,0,0.45)!important;}',

      /* Pause Animations & Large Tap Targets */
      'html.ua-reduce-motion *,html.ua-reduce-motion *::before,html.ua-reduce-motion *::after{animation-duration:0.001ms!important;animation-iteration-count:1!important;transition-duration:0.001ms!important;scroll-behavior:auto!important;}',
      'html.ua-reduce-motion .cur,html.ua-reduce-motion .cur-dot{display:none!important;}',
      'html.ua-large-targets a,html.ua-large-targets button,html.ua-large-targets input,html.ua-large-targets select{min-height:44px!important;}',

      '.ua-speaking-focus{outline:3px solid #C59B27!important;outline-offset:4px!important;background:rgba(197,155,39,0.16)!important;border-radius:6px!important;}',
      '.ua-dictating-field{outline:3px solid #DC2626!important;box-shadow:0 0 0 5px rgba(220,38,38,0.22)!important;}',

      /* Reading Guide Ruler */
      '#ua-reading-guide{position:fixed;left:0;right:0;height:46px;top:40vh;pointer-events:none;z-index:9980;display:none;border-top:2px solid #C59B27;border-bottom:2px solid #C59B27;background:rgba(197,155,39,0.12);box-shadow:0 0 0 9999px rgba(0,0,0,0.22);}',
      'html.ua-reading-guide-on #ua-reading-guide{display:block;}',

      /* Floating Launcher (Bottom-Left) */
      '#unilag-a11y-root{position:fixed;left:18px;bottom:20px;z-index:9995;font-family:"Inter",system-ui,-apple-system,sans-serif;display:flex;align-items:center;gap:8px;}',
      '#ua-fab,#ua-voice-fab{display:inline-flex;align-items:center;gap:8px;padding:10px 14px;border-radius:999px;background:#1C1613;color:#fff;border:1.5px solid #C59B27;box-shadow:0 10px 28px rgba(0,0,0,0.28);cursor:pointer;font-size:12.5px;font-weight:600;letter-spacing:0.01em;transition:transform .16s ease,background .16s ease;}',
      '#ua-fab:hover,#ua-voice-fab:hover{background:#6C0000;transform:translateY(-2px);}',
      '#ua-voice-fab{background:#6C0000;padding:10px 14px;}',
      '#ua-voice-fab.is-live{background:#DC2626!important;border-color:#FCA5A5!important;animation:uaPulse 1.2s infinite;}',
      '@keyframes uaPulse{0%,100%{box-shadow:0 0 0 0 rgba(220,38,38,0.55);}50%{box-shadow:0 0 0 10px rgba(220,38,38,0);}}',

      /* Two-Way Voice Dialogue Card */
      '#unilag-a11y-dialogue{position:fixed;left:18px;bottom:74px;width:min(390px,calc(100vw - 28px));max-height:min(70vh,520px);background:#14100E;color:#FAF4E4;border:2px solid #C59B27;border-radius:16px;box-shadow:0 24px 64px rgba(0,0,0,0.45);display:none;flex-direction:column;overflow:hidden;z-index:9997;font-family:"Inter",system-ui,sans-serif;}',
      '#unilag-a11y-dialogue.open{display:flex;}',
      '.ua-dlg-head{background:#6C0000;padding:12px 15px;display:flex;align-items:center;justify-content:space-between;gap:8px;border-bottom:1.5px solid #C59B27;}',
      '.ua-dlg-head strong{font-family:"Instrument Serif",Georgia,serif;font-size:19px;font-weight:400;color:#fff;display:block;line-height:1.1;}',
      '.ua-dlg-status{font-family:"IBM Plex Mono",monospace;font-size:10.5px;color:#F7E5AE;display:block;margin-top:2px;}',
      '.ua-dlg-log{padding:12px 14px;overflow-y:auto;display:flex;flex-direction:column;gap:8px;max-height:230px;background:#1C1613;}',
      '.ua-dlg-msg{font-size:12.5px;line-height:1.5;padding:8px 10px;border-radius:10px;}',
      '.ua-dlg-msg.user{background:#6C0000;color:#fff;align-self:flex-end;max-width:88%;}',
      '.ua-dlg-msg.bot{background:#2A211C;color:#FAF4E4;border:1px solid rgba(197,155,39,0.35);align-self:flex-start;max-width:94%;}',
      '.ua-dlg-actions{padding:10px 14px;display:grid;grid-template-columns:1fr 1fr;gap:7px;background:#14100E;border-top:1px solid rgba(197,155,39,0.3);}',
      '.ua-dlg-btn{padding:8px 10px;border-radius:9px;border:1px solid #C59B27;background:#261E1A;color:#F7E5AE;font-size:11.5px;font-weight:600;cursor:pointer;}',
      '.ua-dlg-btn.primary{background:#6C0000;color:#fff;grid-column:span 2;}',
      '.ua-dlg-btn.is-live{background:#DC2626!important;color:#fff!important;border-color:#FECACA!important;}',

      /* Live Voice HUD */
      '#unilag-a11y-hud{position:fixed;left:50%;bottom:76px;transform:translateX(-50%);z-index:10020;background:#14100E;color:#fff;border:1.5px solid #C59B27;border-radius:999px;padding:10px 16px;display:none;align-items:center;gap:12px;max-width:min(92vw,620px);box-shadow:0 18px 42px rgba(0,0,0,0.4);font-family:"Inter",system-ui,sans-serif;font-size:13px;line-height:1.35;}',
      '#unilag-a11y-hud.open{display:flex;}',
      '#ua-hud-dot{width:9px;height:9px;border-radius:50%;background:#EF4444;flex-shrink:0;animation:uaPulse 1.1s infinite;}',
      '#ua-hud-stop{background:#DC2626;color:#fff;border:none;border-radius:999px;padding:5px 11px;font-size:11.5px;font-weight:600;cursor:pointer;flex-shrink:0;}',

      /* Floating Universal Dictation Mic Pill */
      '#ua-float-mic{position:fixed;z-index:10010;display:none;align-items:center;gap:6px;padding:6px 11px;border-radius:999px;background:#6C0000;color:#fff;border:1.5px solid #C59B27;box-shadow:0 6px 18px rgba(0,0,0,0.26);font-family:"Inter",system-ui,sans-serif;font-size:11.5px;font-weight:600;cursor:pointer;}',
      '#ua-float-mic.is-live{background:#DC2626!important;border-color:#FECACA!important;}',

      /* Accessibility Drawer Panel */
      '#unilag-a11y-panel{position:fixed;left:18px;bottom:74px;width:min(385px,calc(100vw - 28px));max-height:min(78vh,660px);background:#FCFBF8;color:#1C1613;border:1.5px solid rgba(108,0,0,0.28);border-radius:16px;box-shadow:0 24px 64px rgba(0,0,0,0.34);display:none;flex-direction:column;overflow:hidden;z-index:9998;font-family:"Inter",system-ui,sans-serif;}',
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

      '@media(max-width:560px){#unilag-a11y-root{left:10px;bottom:14px;}#ua-fab span.ua-fab-txt{display:none;}#unilag-a11y-panel,#unilag-a11y-dialogue{left:10px;right:10px;width:auto;bottom:66px;}}'
    ].join('\n');

    var st = document.createElement('style');
    st.id = 'unilag-a11y-styles';
    st.textContent = css;
    document.head.appendChild(st);
  }

  function setPanelOpen(open) {
    if (!panelEl || !fabEl) return;
    if (open && dialogueEl) dialogueEl.classList.remove('open');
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

    // 2. Top Accessible Voice Assistant Bar (instant 1-click entry for visually impaired visitors)
    topBannerEl = document.createElement('div');
    topBannerEl.id = 'ua-top-banner';
    topBannerEl.setAttribute('role', 'region');
    topBannerEl.setAttribute('aria-label', 'Voice and Disability Accessibility Bar');
    topBannerEl.innerHTML = [
      '<span><strong>Accessibility &amp; Voice Assistant:</strong> Visually impaired or need hands-free access? Tap Start Voice Dialogue and say <strong>&ldquo;Listen&rdquo;</strong> or <strong>&ldquo;Read out commands&rdquo;</strong>.</span>',
      '<button type="button" class="ua-tb-btn" id="uaTopStartVoice">Start Voice Dialogue (Alt+V)</button>',
      '<button type="button" class="ua-tb-btn alt" id="uaTopReadCmds">Read Out Commands</button>',
      '<button type="button" class="ua-tb-dismiss" id="uaTopDismiss" aria-label="Hide accessibility bar">&times;</button>'
    ].join('');
    if (document.body.firstChild) {
      document.body.insertBefore(topBannerEl, document.body.firstChild.nextSibling);
    } else {
      document.body.appendChild(topBannerEl);
    }
    try {
      if (sessionStorage.getItem('ua_top_bar_closed') === '1' && !state.dialogueMode) {
        topBannerEl.classList.add('ua-banner-hidden');
      }
    } catch (e) { }
    document.getElementById('uaTopStartVoice').addEventListener('click', function () {
      activateFullDialogue(true);
    });
    document.getElementById('uaTopReadCmds').addEventListener('click', function () {
      state.dialogueMode = true;
      state.autoReadAI = true;
      saveState();
      applyAllSettings();
      readOutAllCommands();
    });
    document.getElementById('uaTopDismiss').addEventListener('click', function () {
      topBannerEl.classList.add('ua-banner-hidden');
      try { sessionStorage.setItem('ua_top_bar_closed', '1'); } catch (e) { }
    });

    // 3. Reading Guide Ruler
    guideEl = document.createElement('div');
    guideEl.id = 'ua-reading-guide';
    guideEl.setAttribute('aria-hidden', 'true');
    document.body.appendChild(guideEl);
    window.addEventListener('mousemove', function (e) {
      if (state.readingGuide && guideEl) guideEl.style.top = Math.max(0, e.clientY - 23) + 'px';
    }, { passive: true });

    // 4. Live Voice Status HUD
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

    // 5. Two-Way Voice Dialogue Card
    dialogueEl = document.createElement('div');
    dialogueEl.id = 'unilag-a11y-dialogue';
    dialogueEl.setAttribute('role', 'dialog');
    dialogueEl.setAttribute('aria-label', 'UNILAG Library Voice Dialogue Assistant');
    dialogueEl.innerHTML = [
      '<div class="ua-dlg-head">',
      '  <div><strong>UNILAG Voice Assistant</strong><span class="ua-dlg-status" id="uaDlgStatus">Ready</span></div>',
      '  <button type="button" class="ua-p-close" id="uaDlgClose" aria-label="Minimize voice dialogue">&times;</button>',
      '</div>',
      '<div class="ua-dlg-log" id="uaDlgLog" aria-live="polite">',
      '  <div class="ua-dlg-msg bot"><strong>Assistant:</strong> Say <strong>&ldquo;Listen&rdquo;</strong> or <strong>&ldquo;Read out commands&rdquo;</strong> to hear every command and what it does.</div>',
      '</div>',
      '<div class="ua-dlg-actions">',
      '  <button type="button" class="ua-dlg-btn primary" id="uaDlgSpeakBtn">Speak Now</button>',
      '  <button type="button" class="ua-dlg-btn" id="uaDlgCmdsBtn">Read Out Commands</button>',
      '  <button type="button" class="ua-dlg-btn" id="uaDlgReadPageBtn">Read This Page</button>',
      '  <button type="button" class="ua-dlg-btn" id="uaDlgViBtn">Visually Impaired Mode</button>',
      '  <button type="button" class="ua-dlg-btn" id="uaDlgEndBtn">End Dialogue</button>',
      '</div>'
    ].join('\n');
    document.body.appendChild(dialogueEl);
    dialogueStatusEl = document.getElementById('uaDlgStatus');
    dialogueLogEl = document.getElementById('uaDlgLog');

    document.getElementById('uaDlgClose').addEventListener('click', function () { openDialogueCard(false); });
    document.getElementById('uaDlgSpeakBtn').addEventListener('click', function () {
      if (recMode === 'dialogue' || recMode === 'standby') stopListening(false);
      else startVoiceListening('dialogue');
    });
    document.getElementById('uaDlgCmdsBtn').addEventListener('click', function () { readOutAllCommands(); });
    document.getElementById('uaDlgReadPageBtn').addEventListener('click', function () { readPageAloud(); });
    document.getElementById('uaDlgViBtn').addEventListener('click', function () { enableVisuallyImpairedPreset(); });
    document.getElementById('uaDlgEndBtn').addEventListener('click', function () {
      deactivateDialogue(true);
      openDialogueCard(false);
    });

    // 6. Floating Launcher + Voice Quick-Button (Bottom-Left)
    var root = document.createElement('div');
    root.id = 'unilag-a11y-root';
    root.innerHTML = [
      '<button type="button" id="ua-fab" aria-expanded="false" aria-controls="unilag-a11y-panel" aria-label="Open Accessibility and Voice Controls (Alt+A)" title="Accessibility &amp; Voice Controls (Alt+A)">',
      '  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#C59B27" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="4.5" r="2"/><path d="M4 9.5h16"/><path d="M12 9.5v5"/><path d="M8.5 21l3.5-6.5L15.5 21"/></svg>',
      '  <span class="ua-fab-txt">Accessibility</span>',
      '</button>',
      '<button type="button" id="ua-voice-fab" aria-pressed="false" aria-label="Start Two-Way Voice Dialogue (Alt+V)" title="Two-Way Voice Dialogue Assistant (Alt+V)">',
      '  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="2" width="6" height="11" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><line x1="12" y1="17" x2="12" y2="22"/><line x1="8" y1="22" x2="16" y2="22"/></svg>',
      '  <span>Voice</span>',
      '</button>'
    ].join('');
    document.body.appendChild(root);

    // 7. Accessibility & Voice Control Panel
    panelEl = document.createElement('div');
    panelEl.id = 'unilag-a11y-panel';
    panelEl.setAttribute('role', 'dialog');
    panelEl.setAttribute('aria-label', 'UNILAG Library Accessibility and Voice Controls');
    panelEl.innerHTML = [
      '<div class="ua-p-head">',
      '  <div><h2>Accessibility &amp; Voice</h2><small>Female Voice Dialogue &amp; Inclusive Suite</small></div>',
      '  <button type="button" class="ua-p-close" id="uaClosePanel" aria-label="Close accessibility panel">&times;</button>',
      '</div>',
      '<div class="ua-p-body">',
      '  <div class="ua-sec">',
      '    <button type="button" class="ua-preset-btn" id="uaViPresetBtn">',
      '      Visually Impaired Quick Mode (1-Click)',
      '      <span>AAA Yellow-on-Black, 130% text, focus narration &amp; two-way voice dialogue</span>',
      '    </button>',
      '  </div>',
      '  <div class="ua-sec">',
      '    <p class="ua-sec-title">Voice Dialogue, Typing &amp; Screen Reader</p>',
      '    <div class="ua-act-grid">',
      '      <button type="button" class="ua-act-btn" id="uaCmdBtn">Start Two-Way Voice Dialogue (Alt+V)</button>',
      '      <button type="button" class="ua-act-btn alt" id="uaListCmdsBtn">Read Out All Voice Commands</button>',
      '      <button type="button" class="ua-act-btn alt" id="uaDictateBtn">Voice Type Active Field (Alt+D)</button>',
      '      <button type="button" class="ua-act-btn alt" id="uaReadBtn">Read Page Aloud (Alt+R)</button>',
      '    </div>',
      '    <label class="ua-tgl-row"><span>Spoken welcome greeting on page load</span><input type="checkbox" id="uaTglAutoGreet"></label>',
      '    <label class="ua-tgl-row"><span>Speak links, buttons &amp; headings on focus/hover</span><input type="checkbox" id="uaTglScreenReader"></label>',
      '    <label class="ua-tgl-row"><span>Auto-read Ogbon AI answers &amp; listen back</span><input type="checkbox" id="uaTglAutoReadAI"></label>',
      '    <div class="ua-sel-row">',
      '      <label>Speech Speed<select id="uaRateSelect"><option value="0.75">0.75x (Slower)</option><option value="0.98">1.0x (Natural)</option><option value="1.2">1.2x (Faster)</option><option value="1.45">1.45x (Fast)</option></select></label>',
      '      <label>Recognition Accent<select id="uaLangSelect"><option value="en-NG">English (Nigeria)</option><option value="en-GB">English (UK)</option><option value="en-US">English (US)</option></select></label>',
      '    </div>',
      '    <label style="display:flex;flex-direction:column;gap:4px;font-size:11px;color:#5a4f47;font-weight:600">Reader Voice (Female Priority)<select id="uaVoiceSelect" style="padding:7px 8px;border-radius:8px;border:1px solid rgba(28,22,19,0.24);background:#fff;color:#1C1613;font-size:12px"><option value="">Auto Female Voice</option></select></label>',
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
      '    <div class="ua-shortcuts">Alt+A: Panel &bull; Alt+V: Voice Dialogue &bull; Alt+D: Voice Type<br>Alt+R: Read Page &bull; Alt+S / Esc: Stop Speech</div>',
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
    document.getElementById('uaListCmdsBtn').addEventListener('click', function () {
      setPanelOpen(false);
      state.dialogueMode = true;
      saveState();
      readOutAllCommands();
    });
    document.getElementById('uaDictateBtn').addEventListener('click', function () { startDictation(floatMicField); });
    document.getElementById('uaReadBtn').addEventListener('click', function () { readPageAloud(); });
    document.getElementById('uaResetBtn').addEventListener('click', function () { resetAllSettings(); });

    Array.prototype.forEach.call(panelEl.querySelectorAll('[data-ua-contrast]'), function (btn) {
      btn.addEventListener('click', function () { setSetting('contrast', btn.getAttribute('data-ua-contrast')); });
    });
    Array.prototype.forEach.call(panelEl.querySelectorAll('[data-ua-fs]'), function (btn) {
      btn.addEventListener('click', function () { setSetting('fontScale', Number(btn.getAttribute('data-ua-fs'))); });
    });

    var toggleMap = [
      ['uaTglAutoGreet', 'autoGreet'],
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
      setSetting('speechRate', parseFloat(e.target.value) || 0.98);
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
    updateVoiceButtonsUI();

    // Hover & Focus screen reader narration
    document.addEventListener('focusin', function (e) { handleHoverOrFocus(e.target); });
    document.addEventListener('mouseover', function (e) { handleHoverOrFocus(e.target); }, { passive: true });

    // Global Keyboard Shortcuts
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        if (recMode) stopListening(false);
        if (isReadingPage || isSpeakingNow) stopSpeaking(false);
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

    // Launch female-voice page-load greeting / continuous dialogue resume
    runPageLoadGreeting();
  }

  // Expose Public API for Ogbon AI, Ogbon Widget, and accessibility.html
  window.UNILAG_A11Y = {
    openPanel: function () { setPanelOpen(true); },
    closePanel: function () { setPanelOpen(false); },
    togglePanel: function () { setPanelOpen(!panelEl || !panelEl.classList.contains('open')); },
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
    isDialogueMode: function () { return !!state.dialogueMode; },
    supportsVoiceRecognition: function () { return !!SpeechRec; },
    supportsSpeechSynthesis: function () { return !!synthSupported; }
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', mountUI);
  } else {
    mountUI();
  }
})();
