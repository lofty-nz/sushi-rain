/* Sushi Rain — screensaver bits (screensaver.py does the watching).
 *
 * As the screensaver (?screensaver=1): the time and date sit in the middle of
 * the rain, decoding in as they change; no hints, no mouse pointer, nothing
 * saved. Your notes keep raining (read from notes.txt). P locks it: from then
 * on only the password closes it (typed straight onto the rain, Enter).
 *
 * In the normal app (served by server.py): "Screensaver" settings (on/off,
 * minutes, fade in, always ask for the password), the password itself and a
 * "Try it now" button in the Esc menu, stored in screensaver.json through the
 * server (the password only as a salted hash).
 */
(() => {
'use strict';
const SR = window.SR;
if (!SR || !SR.on) return;
const params = new URLSearchParams(location.search);

/* The screensaver's start, in seconds (here and in the screensaver's own S strip). */
const secs = v => (+v ? +(+v).toFixed(1) + ' s' : 'at once');
if (params.has('screensaver') || (/^https?:$/.test(location.protocol) && !params.has('fresh'))) {   // (the screensaver needs server.py)
SR.addSetting('saverMinutes', 5, { label: 'Start after', type: 'range', group: 'Screensaver', min: 1, max: 60, step: 1, format: v => v + ' min' });
SR.addSetting('saverLetters', 0.8, { label: 'Letters appear over', type: 'range', group: 'Screensaver', min: 0, max: 5, step: 0.1, format: secs });
SR.addSetting('saverHold', 5, { label: 'Rain over the desktop', type: 'range', group: 'Screensaver', min: 0, max: 60, step: 0.5, format: v => (+v ? +v + ' s' : 'off') });
SR.addSetting('saverFade', 1, { label: 'Black gradient', type: 'range', group: 'Screensaver', min: 0, max: 20, step: 0.5, format: v => (+v ? 'trail + ' + +v + ' s' : 'trail only') });
}

if (params.has('screensaver')) {
  document.body.classList.add('screensaver');
  SR.hints = [];
  const ssid = params.get('ssid') || '0';
  document.title = 'Sushi Rain screensaver ' + ssid;   // screensaver.py finds the window by this to put it on its monitor
  const side = params.get('clock') === '0';            // a side screen: just the rain (no clock, no cursor)
  if (side) SR.hideCursor = true;
  if (params.has('debugfps')) {   // frames per second in the title (screensaver.py --snapshot reads it)
    let n = 0;
    SR.on('frame', () => { n++; });
    setInterval(() => { document.title = 'Sushi Rain screensaver ' + ssid + ' · fps ' + n; n = 0; }, 1000);
  }

  /* The time and date, decoding in as they change (on the main screen). */
  let shown = '', clockTimer = 0;
  const tick = () => {
    const d = new Date();
    let time;
    try { time = d.toLocaleTimeString('en-NZ', { hour: 'numeric', minute: '2-digit' }); } catch (e) { time = d.toTimeString().slice(0, 5); }
    time = time.replace(/\s*([ap])\.?\s*m\.?/i, (m, ap) => ' ' + ap.toLowerCase() + 'm');
    let date;
    try { date = d.toLocaleDateString('en-NZ', { weekday: 'long', day: 'numeric', month: 'long' }); } catch (e) { date = d.toDateString(); }
    const s = time + '\n' + date.replace(',', '') + (isLocked() ? '\n\nlocked' : '');
    if (s !== shown) { shown = s; SR.setText(s); }
  };
  const startClock = () => {
    if (side || clockTimer) return;
    tick();
    clockTimer = setInterval(tick, 1000);
  };
  const stopClock = () => { clearInterval(clockTimer); clockTimer = 0; shown = ''; };

  /* Starting over the desktop (?desk=…, from screensaver.py): a picture of this monitor is
     painted under the rain. The window stays invisible until the picture and the rain are
     painted and running smoothly: the page says "ready" in its title, screensaver.py switches
     every screen on at once and tells the server, and the start runs on all of them together:
       1. the letters come through the picture        (Letters appear over: saverLetters)
       2. the rain falls over your desktop             (Rain over the desktop: saverHold)
       3. the black is dragged down by the rain: a gradient along each trail, black
          behind it (saverFade, "Black gradient": how much longer than the trail)
     Uncapped frame rate while that happens, so it's smooth. S on the screensaver brings up
     these settings; R there plays the start again on every screen. */
  const desk = params.get('desk');
  let deskPic = null, deskImg = null, fadeFrom = -1, clockDue = false;
  const vignette = document.getElementById('vignette');
  const capFps = SR.settings.fps;
  const num = (v, d) => (Number.isFinite(parseFloat(v)) ? parseFloat(v) : d);
  // this start's timings come with the address; the settings (and S) can change them later
  if (params.has('fadein')) SR.settings.saverFade = num(params.get('fadein'), 3);
  if (params.has('hold')) SR.settings.saverHold = num(params.get('hold'), 5);
  if (params.has('letters')) SR.settings.saverLetters = num(params.get('letters'), 0.8);
  const timing = () => {
    const L = Math.max(0, +SR.settings.saverLetters || 0), H = Math.max(0, +SR.settings.saverHold || 0), F = Math.max(0, +SR.settings.saverFade || 0);
    return { L, blackAt: L + H, F };
  };
  const ease = t => t * t * (3 - 2 * t);
  const beginFade = () => {
    if (fadeFrom >= 0) return;
    fadeFrom = (SR.now || 0) + 0.05;
    clockDue = !side;
  };
  /** Play the start again (from the settings strip): the desktop picture is kept for this. */
  function replay() {
    if (!deskPic) return;
    deskImg = deskPic;
    fadeFrom = (SR.now || 0) + 0.05;
    resetWipe();
    SR.settings.fps = 0;
    if (!side) {
      stopClock();
      SR.setText('');
      SR.hideCursor = true;
      clockDue = true;
    }
  }
  if (desk) {
    const pageStart = Date.now();
    SR.settings.fps = 0;   // this visit only (not saved): every screen refresh during the start
    SR.hideCursor = true;  // no cursor glow over the desktop picture
    if (vignette) vignette.style.opacity = '0';
    const loadPic = new Promise((res, rej) => {
      const img = new Image();
      img.onload = () => res(img);
      img.onerror = rej;
      img.src = '/api/desktop?i=' + encodeURIComponent(ssid) + '&t=' + encodeURIComponent(desk);
    }).then(img => (img.decode ? img.decode().then(() => img, () => img) : img))
      .then(img => (window.createImageBitmap ? createImageBitmap(img).catch(() => img) : img));
    const fonts = document.fonts && document.fonts.ready ? document.fonts.ready : Promise.resolve();
    const frames = n => new Promise(res => { let k = 0; SR.on('frame', () => { if (++k === n) res(); }); });
    const wait = ms => new Promise(res => setTimeout(res, ms));
    Promise.all([loadPic, fonts]).then(([img]) => {
      deskPic = deskImg = img;
      return Promise.all([frames(24), wait(400)]);   // a few frames over the picture: glyphs cached, rain running
    }).then(() => {
      document.title += ' ready';
      // wait for screensaver.py to switch the windows on (checked often), or go anyway after a while
      const t = setInterval(() => {
        fetch('/api/screensaver', { cache: 'no-store' }).then(r => r.json()).then(c => {
          if ((+c.revealed || 0) >= pageStart) { clearInterval(t); beginFade(); }
        }).catch(() => {});
      }, 60);
      setTimeout(() => { clearInterval(t); beginFade(); }, 8000);
    }, () => {   // no picture: screensaver.py fades the window in instead
      document.title += ' nodesk';
      SR.settings.fps = capFps;
      SR.hideCursor = side;
      if (vignette) vignette.style.opacity = '';
      if (!side) setTimeout(startClock, 900);
      fadeFrom = -2;   // nothing to fade inside the page
    });
  } else if (!side) setTimeout(startClock, 900);   // after SR.start() has set the page up

  // Until the start runs, the picture also lies OVER the rain, so the moment the window is
  // switched on it looks exactly like the desktop; then the letters come through it.
  SR.on('drawOver', (ctx, G) => {
    if (!deskImg) return;
    const { L } = timing();
    const t = fadeFrom >= 0 ? (L > 0 ? Math.min(1, Math.max(0, (SR.now - fadeFrom) / L)) : (SR.now >= fadeFrom ? 1 : 0)) : 0;
    if (t >= 1) return;
    ctx.globalAlpha = 1 - ease(t);
    ctx.drawImage(deskImg, 0, 0, G.W, G.H);
    ctx.globalAlpha = 1;
  });
  /* The black is dragged down by the rain. Where the head of a falling line passes, the desktop
     starts to darken, and it gets darker along the trail: see-through at the head, black at the
     end of the trail (plus "Black gradient" seconds of fall), so every line pulls a vertical
     gradient down the screen and leaves black behind it. Each cell keeps how dark it is; each
     drop remembers the first row it hasn't finished. Anything the rain hasn't reached after
     CATCH_UP seconds darkens on its own, so the screen always ends up black. */
  const CATCH_UP = 10, CATCH_FADE = 1.5;
  let dark = new Float32Array(0), wipeCols = 0, wipeRows = 0, wipeOn = false, wipeFrom = 0;
  let wiper = new WeakMap();   // drop -> first rain row it hasn't turned fully black yet
  let blackPic = null, blackPix = null;
  function resetWipe() {
    wipeOn = false;
    wiper = new WeakMap();
    dark.fill(0);
  }
  function sizeWipe(G) {
    if (G.cols === wipeCols && G.rows === wipeRows) return;
    wipeCols = G.cols;
    wipeRows = G.rows;
    dark = new Float32Array(G.cols * G.rows);
    wiper = new WeakMap();
  }
  function wipeStep(G, F) {
    const drops = SR.rain.drops, rows = G.rows, cols = G.cols, sp = +SR.settings.speed || 1;
    for (let c = 0; c < cols && c < drops.length; c++) {
      for (const d of drops[c]) {
        const head = d.y, span = Math.max(1, d.full + d.speed * sp * F);
        let from = wiper.get(d);
        if (from == null) from = Math.max(0, Math.floor(head) + 1);   // only rows the head reaches from now on
        const last = Math.min(rows - 1, Math.floor(head));
        for (let r = from; r <= last; r++) {
          const prog = (head - r) / span, i = SR.rain.screenRow(r) * cols + c;
          if (prog >= 1) { dark[i] = 1; if (r === from) from++; } else if (prog > dark[i]) dark[i] = prog;
        }
        wiper.set(d, from);
      }
    }
  }
  SR.on('drawBack', (ctx, G) => {
    if (!deskImg) return;   // picture still loading: black, as before (the window isn't shown yet anyway)
    sizeWipe(G);
    const { blackAt, F } = timing();
    const now = SR.now, el = fadeFrom >= 0 ? now - fadeFrom : -1;
    ctx.globalAlpha = 1;
    ctx.drawImage(deskImg, 0, 0, G.W, G.H);
    if (el >= blackAt) {
      if (!wipeOn) { wipeOn = true; wipeFrom = now; }
      wipeStep(G, F);
    }
    const catchUp = wipeOn ? Math.min(1, Math.max(0, (now - wipeFrom - CATCH_UP) / CATCH_FADE)) : 0;
    // paint the black: one pixel per cell (three across, so columns keep fairly sharp sides) in a
    // small picture the graphics card stretches over the screen, smoothly, so the edge behind
    // each line is a soft gradient rather than steps
    const bg = SR.theme().bg, cols = G.cols, rows = G.rows;
    let done = 0;
    const creep = (SR.dt || 0) / 2.5;
    if (wipeOn) {
      const W3 = cols * 3;
      if (!blackPic || blackPic.width !== W3 || blackPic.height !== rows) {
        blackPic = document.createElement('canvas');
        blackPic.width = W3;
        blackPic.height = rows;
        blackPix = blackPic.getContext('2d').createImageData(W3, rows);
      }
      const px = blackPix.data;
      for (let r = 0; r < rows; r++) {
        for (let c = 0; c < cols; c++) {
          const i = r * cols + c;
          // once a spot has started to darken it always finishes (a line can run off the bottom first)
          if (dark[i] > 0 && dark[i] < 1) dark[i] = Math.min(1, dark[i] + creep);
          const a = Math.max(dark[i], catchUp);
          if (a >= 1) done++;
          const v = Math.round(ease(a) * 255);
          for (let k = 0, o = (r * W3 + c * 3) * 4; k < 3; k++, o += 4) { px[o] = bg[0]; px[o + 1] = bg[1]; px[o + 2] = bg[2]; px[o + 3] = v; }
        }
      }
      blackPic.getContext('2d').putImageData(blackPix, 0, 0);
      ctx.globalAlpha = 1;
      ctx.imageSmoothingEnabled = true;
      ctx.drawImage(blackPic, SR.cellX(0), SR.cellY(0), cols * G.cw, rows * G.ch);
      ctx.fillStyle = `rgb(${bg[0]},${bg[1]},${bg[2]})`;
      // the edges of the grid (part cells round the outside) go with the overall progress
      const p = done / (cols * rows);
      ctx.globalAlpha = ease(p);
      const x0 = SR.cellX(0), x1 = SR.cellX(cols), y0 = SR.cellY(0), y1 = SR.cellY(rows);
      if (x0 > 0) ctx.fillRect(0, 0, x0, G.H);
      if (x1 < G.W) ctx.fillRect(x1, 0, G.W - x1, G.H);
      if (y0 > 0) ctx.fillRect(x0, 0, x1 - x0, y0);
      if (y1 < G.H) ctx.fillRect(x0, y1, x1 - x0, G.H - y1);
      ctx.globalAlpha = 1;
      if (vignette) vignette.style.opacity = p.toFixed(3);
      if (clockDue && p > 0.5) {   // the time decodes in once most of the desktop has gone
        clockDue = false;
        SR.hideCursor = false;
        startClock();
      }
    }
    if (wipeOn && done >= cols * rows) {   // all black now: back to the gentler frame rate (the picture is kept for R)
      deskImg = null;
      SR.settings.fps = capFps;
      if (vignette) vignette.style.opacity = '';
      if (clockDue) { clockDue = false; SR.hideCursor = false; startClock(); }
    }
  });

  /* S on the screensaver: the start's settings in the quick strip (sliders), saved to the
     server for next time and shared with the other screens. While it's open the screensaver
     stays up (the same hold a note uses), mouse included. R plays the start again. */
  const SAVER_KEYS = ['saverLetters', 'saverHold', 'saverFade', 'saverMinutes'];
  const chan = typeof BroadcastChannel === 'function' ? new BroadcastChannel('sushi-rain-screensaver') : null;
  let stripOpen = false, lastLocal = 0, applying = false, sendTimer = 0;
  const SERVER_KEY = { saverLetters: 'letters', saverHold: 'hold', saverFade: 'fade', saverMinutes: 'minutes' };
  if (chan) chan.onmessage = e => {
    const m = e.data || {};
    if (m.set) { applying = true; for (const k of Object.keys(m.set)) if (SAVER_KEYS.includes(k)) SR.setSetting(k, m.set[k]); applying = false; lastLocal = Date.now(); }
    if (m.replay) replay();
  };
  SR.on('settings', (S, key) => {
    if (applying || !SAVER_KEYS.includes(key)) return;
    lastLocal = Date.now();
    if (chan) chan.postMessage({ set: { [key]: S[key] } });
    clearTimeout(sendTimer);
    sendTimer = setTimeout(() => {
      const body = {};
      for (const k of SAVER_KEYS) body[SERVER_KEY[k]] = SR.settings[k];
      put(body);
    }, 300);
  });
  const fromServer = c => {   // the server's values, unless they're being changed right here
    if (stripOpen || Date.now() - lastLocal < 4000) return;
    applying = true;
    if (c.letters != null) SR.settings.saverLetters = +c.letters;
    if (c.hold != null) SR.settings.saverHold = +c.hold;
    if (c.fade != null) SR.settings.saverFade = +c.fade;
    if (c.minutes != null) SR.settings.saverMinutes = +c.minutes;
    applying = false;
  };
  function openStrip() {
    if (!SR.quick) return;
    stripOpen = true;
    document.body.classList.add('saver-settings');
    hold(true);
    SR.quick.open({
      keys: SAVER_KEYS,
      title: 'Screensaver start',
      foot: '↑↓ choose · ←→ change (Shift = bigger) · R plays the start again · S or Esc closes',
    });
  }
  SR.on('frame', () => {
    if (stripOpen && !(SR.quick && SR.quick.isOpen())) {
      stripOpen = false;
      document.body.classList.remove('saver-settings');
      // a few seconds' grace, so the key that closed it doesn't also wake the desktop
      put({ compose: true, seconds: 3 });
    }
  });
  window.addEventListener('mousemove', () => { if (stripOpen) hold(false); });
  SR.hooks.key.unshift(e => {   // (the lock's hook goes in front of this one)
    if (e.isComposing || isLocked()) return false;
    const k = e.key, bare = !e.ctrlKey && !e.altKey && !e.metaKey;
    if (stripOpen) {
      hold(false);
      if ((k === 'r' || k === 'R') && bare) { if (!e.repeat) { replay(); if (chan) chan.postMessage({ replay: true }); } return true; }
      if (k.length === 1 && bare && k !== ' ' && k !== 's' && k !== 'S') return true;   // no typing into the clock
      return false;   // the strip does the rest
    }
    if ((k === 's' || k === 'S') && bare && !e.repeat && !composing && !SR.overlay) { openStrip(); return true; }
    return false;
  });

  /* The lock. P locks the screensaver (when a password has been set in the Esc
     menu), or it starts locked with "Always ask for the password". Locked,
     screensaver.py ignores the mouse and keyboard; the password is typed straight
     onto the rain (shown as stars) and checked by the server, which tells
     screensaver.py to close. Every screen checks the lock state every 1.5 s. */
  const started = Date.now();
  let st = { hasPassword: false, lockAlways: false, lockedAt: 0 };
  let localLock = false, pw = '', entering = false, checking = false, entryTimer = 0, noteTimer = 0;
  function isLocked() {
    return !!st.hasPassword && (localLock || !!st.lockAlways || (+st.lockedAt || 0) >= started);
  }
  const poll = () => fetch('/api/screensaver', { cache: 'no-store' }).then(r => r.json()).then(c => {
    st = c;
    fromServer(c);
    if (clockTimer) tick();   // "locked" under the clock
  }).catch(() => {});
  poll();
  setInterval(poll, 1500);

  function backToRest() {
    entering = false;
    pw = '';
    clearTimeout(entryTimer);
    SR.setText('');
    if (side) SR.hideCursor = true;
    else startClock();
  }
  function showEntry(msg) {
    entering = true;
    stopClock();
    SR.hideCursor = false;
    SR.setText('locked\n' + (msg || (pw ? '*'.repeat(pw.length) : 'type your password')));
    clearTimeout(entryTimer);
    entryTimer = setTimeout(backToRest, 15000);   // walked away: back to the clock
  }
  function say(text, secs) {   // a short message in the middle, then back to the clock
    stopClock();
    SR.hideCursor = false;
    SR.setText(text);
    clearTimeout(noteTimer);
    noteTimer = setTimeout(() => { if (!entering && !composing) backToRest(); }, secs * 1000);
  }
  function submit() {
    checking = true;
    const tried = pw;
    pw = '';
    showEntry('checking…');
    fetch('/api/screensaver', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ unlock: tried }) })
      .then(r => {
        checking = false;
        if (r.ok) { clearTimeout(entryTimer); SR.setText('unlocked'); }   // screensaver.py closes the rain
        else showEntry(r.status === 403 ? 'wrong password' : 'try again');
      })
      .catch(() => { checking = false; showEntry('can’t reach Sushi Rain, try again'); });
  }
  function lockedKey(e) {
    if (checking) return;
    const k = e.key;
    if (k === 'Enter') { if (pw) submit(); else showEntry(); return; }
    if (k === 'Escape') { pw = ''; showEntry(); return; }
    if (k === 'Backspace') { pw = pw.slice(0, -1); showEntry(); return; }
    if (k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) { if (pw.length < 200) pw += k; showEntry(); return; }
    showEntry();   // any other key just brings up the prompt
  }
  function lockNow() {
    if (!st.hasPassword) {   // nothing to unlock with: say so, and keep the rain up while it's read
      put({ compose: true, seconds: 6 });
      say('no password set yet\nSushi Rain › Esc › Screensaver', 5);
      return;
    }
    localLock = true;
    fetch('/api/screensaver', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lock: true }) })
      .then(r => r.json()).then(c => { if (c && c.lockedAt) st = c; else { localLock = false; poll(); } })
      .catch(() => {});
    say('locked', 2);
  }
  // first in line, so no other plugin sees a key while it's locked
  SR.hooks.key.unshift(e => {
    if (e.isComposing) return false;
    if (isLocked()) { lockedKey(e); return true; }
    if (composing) return false;
    if ((e.key === 'p' || e.key === 'P') && !e.ctrlKey && !e.altKey && !e.metaKey && !e.repeat) { lockNow(); return true; }
    return false;
  });
  window.addEventListener('mousemove', e => {   // a locked screen says why the mouse didn't wake it
    if ((e.movementX || e.movementY) && isLocked() && !entering && !checking) showEntry();
  });

  /* Pressing N lets you write a note without waking the desktop. The page tells
     screensaver.py (through screensaver.json) that a note is being written, so a
     key press doesn't close the rain; Enter saves the note and lets go, which
     wakes everything up. Any other key or a mouse move wakes it as before. */
  const HOLD = 90;   // seconds the screensaver waits after the last key
  let composing = false, lastHold = 0, noteCount = 0;

  const put = body => fetch('/api/screensaver', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }).catch(() => {});

  function hold(force) {
    const now = Date.now();
    if (!force && now - lastHold < 15000) return;
    lastHold = now;
    put({ compose: true, seconds: HOLD });
  }

  function begin() {
    if (composing) return;
    composing = true;
    SR.composing = true;   // keeps the S strip, N list and the menu out of the way
    SR.hideCursor = false;
    clearInterval(clockTimer);
    clockTimer = 0;
    shown = '';
    SR.setText('');
    SR.hints = ['type a note  ·  Enter saves it and wakes the desktop  ·  Esc cancels'];
    if (SR.showHints) SR.showHints(8);
    noteCount = SR.notes ? SR.notes.list().length : 0;
    hold(true);
    ghostsOn();
    if (SR.focusInput) SR.focusInput();
  }

  function end(wake) {
    if (!composing) return;
    composing = false;
    SR.composing = false;
    SR.hints = [];
    ghostsOff();
    put(wake ? { wake: true, compose: false } : { compose: false });
    if (side) SR.hideCursor = true;
    else setTimeout(startClock, 80);   // back to the clock if the rain stays (it won't if we woke the desktop)
  }

  if (SR.notes && SR.notes.onChange) {   // Enter: notes.js has added the note in memory
    SR.notes.onChange(() => {
      if (!composing || !SR.notes) return;
      const n = SR.notes.list().length;
      if (n <= noteCount) return;
      noteCount = n;
      // Save the note before waking the desktop (the server writes notes.txt before it answers),
      // with a time limit so a stuck request can't keep the rain up.
      const done = SR.notes.saveNow ? SR.notes.saveNow() : null;   // the screensaver only writes the notes you type here
      Promise.race([Promise.resolve(done), new Promise(res => setTimeout(res, 1500))]).then(() => end(true));
    });
  }

  /* While a note is being written, the other keys you can use drift through
     the rain: a few at a time, each one decoding in at a random spot (never
     over your note), glowing for a few seconds, then dissolving back into the
     rain while the next appears somewhere else. */
  const KEY_GHOSTS = [
    ['ENTER', 'saves the note'],
    ['ESC', 'never mind'],
    ['SHIFT+ENTER', 'new line'],
    ['BACKSPACE', 'rubs out'],
    ['CTRL+Z', 'undo'],
    ['← →', 'move along'],
    ['F8', 'notes in English / sushi'],
    ['F4', 'the sushi recipe'],
  ];
  const GH_IN = 0.9, GH_HOLD = 4.2, GH_OUT = 1.3, GH_EVERY = 1.9, GH_MAX = 3;
  let ghosts = [], ghNext = 0, ghDeck = [];
  const ghostsOn = () => { ghosts = []; ghDeck = []; ghNext = (SR.now || 0) + 1.2; };
  const ghostsOff = () => { ghosts = []; };

  function spawnGhost(now) {
    const G = SR.grid, L = SR.layout;
    if (!G.cols || !G.rows) return;
    if (!ghDeck.length) {   // shuffled, so every key gets its turn before any comes back
      ghDeck = KEY_GHOSTS.map((_, i) => i).filter(i => !ghosts.some(g => g.i === i));
      for (let i = ghDeck.length - 1; i > 0; i--) { const j = (Math.random() * (i + 1)) | 0; [ghDeck[i], ghDeck[j]] = [ghDeck[j], ghDeck[i]]; }
    }
    const i = ghDeck.pop();
    if (i == null) return;
    const [key, what] = KEY_GHOSTS[i];
    const msg = (key + '  ' + what).slice(0, Math.max(0, G.cols - 4));
    if (msg.length < key.length) return;
    // keep clear of the note (and the hint line under it) and of the other ghosts
    const top = L ? L.top : (G.rows >> 1), bottom = L ? L.top + L.lines.length : top + 1;
    const avoid = (r, c) => (r >= top - 4 && r <= bottom + 5) ||
      ghosts.some(g => Math.abs(g.row - r) < 2 && c < g.col + g.msg.length + 3 && g.col < c + msg.length + 3);
    for (let tries = 0; tries < 30; tries++) {
      const row = 1 + ((Math.random() * Math.max(1, G.rows - 2)) | 0);
      const col = 2 + ((Math.random() * Math.max(1, G.cols - msg.length - 4)) | 0);
      if (avoid(row, col)) continue;
      // each letter decodes in (and later dissolves) at its own moment
      const order = Array.from(msg, () => Math.random());
      ghosts.push({ i, msg, keyLen: key.length, row, col, born: now, order, seed: (Math.random() * 1e6) | 0 });
      return;
    }
    ghDeck.push(i);   // no room this time (a tiny screen): try it again later
  }

  SR.on('drawOver', ctx => {
    if (!composing) return;
    const now = SR.now || 0, G = SR.grid, T = SR.theme();
    const life = GH_IN + GH_HOLD + GH_OUT;
    ghosts = ghosts.filter(g => now - g.born < life);
    if (now >= ghNext && ghosts.length < GH_MAX) { spawnGhost(now); ghNext = now + GH_EVERY * (0.8 + Math.random() * 0.5); }
    const pad = Math.round(G.cw * 0.5);
    for (const g of ghosts) {
      const age = now - g.born, outAt = GH_IN + GH_HOLD;
      const fade = Math.min(1, age / 0.35, (life - age) / 0.5);
      // a faint dark backing, so the letters read over the rain
      ctx.globalAlpha = 1;
      ctx.fillStyle = `rgba(${T.bg[0]},${T.bg[1]},${T.bg[2]},${0.6 * Math.max(0, fade)})`;
      ctx.fillRect(SR.cellX(g.col) - pad, SR.cellY(g.row), g.msg.length * G.cw + pad * 2, G.ch);
      const pulse = 0.85 + 0.15 * Math.sin(now * 2.4 + g.seed);
      for (let k = 0; k < g.msg.length; k++) {
        const ch = g.msg[k];
        if (ch === ' ') continue;
        const inAt = g.order[k] * GH_IN * 0.8, goAt = outAt + g.order[k] * GH_OUT * 0.75;
        const isKey = k < g.keyLen, col = g.col + k;
        if (age < inAt) {   // not here yet: a flicker of rain where it will be
          if (age > inAt - 0.25) SR.drawGlyph(SR.noiseGlyph(g.seed + k, now, 22), 'glitch', col, g.row, 0.55);
        } else if (age < inAt + 0.12 || (age >= goAt && age < goAt + 0.2)) {   // the moment it locks in / breaks up
          SR.drawGlyph(SR.noiseGlyph(g.seed + k, now, 24), 'head', col, g.row, 0.9);
        } else if (age < goAt) {
          SR.drawGlyph(ch, isKey ? 'hot' : 'text', col, g.row, (isKey ? 1 : 0.82) * pulse * fade);
        } else {   // gone back to rain, fading
          SR.drawGlyph(SR.noiseGlyph(g.seed + k, now, 14), 'rain', col, g.row, 0.4 * Math.max(0, 1 - (age - goAt) / 0.6));
        }
      }
    }
    ctx.globalAlpha = 1;
  });

  SR.on('key', e => {
    if (e.isComposing) return false;
    if (!composing) {
      if ((e.key === 'n' || e.key === 'N') && !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey && !e.repeat) {
        begin();
        return true;
      }
      return false;
    }
    if (e.key === 'Escape') { end(true); return true; }   // never mind: wake the desktop
    hold(false);   // keep the desktop asleep while the note is being typed
    return false;
  });
  return;
}

if (!/^https?:$/.test(location.protocol) || params.has('fresh')) return;   // the screensaver needs server.py

SR.addSetting('saverOn', true, { label: 'Screensaver after idle', type: 'toggle', group: 'Screensaver' });
SR.addSetting('saverLock', false, { label: 'Always ask for the password', type: 'toggle', group: 'Screensaver' });

const req = (body, okCodes) => fetch('/api/screensaver', { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  .then(r => r.json().catch(() => ({})).then(j => ((r.ok || (okCodes || []).includes(r.status)) ? Object.assign(j, { status: r.status }) : Promise.reject(new Error('HTTP ' + r.status)))));
const put = body => req(body).then(c => { state = c; return c; });

let fromServer = false, state = {};
fetch('/api/screensaver', { cache: 'no-store' }).then(r => r.json()).then(c => {
  fromServer = true;
  state = c;
  SR.settings.saverOn = !!c.enabled;          // the server's copy wins over this browser's
  SR.settings.saverMinutes = +c.minutes || 5;
  SR.settings.saverFade = c.fade != null ? +c.fade : 3;
  SR.settings.saverHold = c.hold != null ? +c.hold : 5;
  SR.settings.saverLetters = c.letters != null ? +c.letters : 0.8;
  SR.settings.saverLock = !!c.lockAlways;
}).catch(() => {});

const KEYS = ['saverOn', 'saverMinutes', 'saverFade', 'saverHold', 'saverLetters', 'saverLock'];
let timer = 0;
SR.on('settings', (S, key) => {
  if (!KEYS.includes(key) && key != null) return;
  clearTimeout(timer);
  timer = setTimeout(() => {
    put({ enabled: !!S.saverOn, minutes: Math.round(+S.saverMinutes || 5), fade: +S.saverFade || 0, hold: +S.saverHold || 0,
      letters: +S.saverLetters || 0, lockAlways: !!S.saverLock })
      .catch(() => SR.toast('Couldn’t save the screensaver setting: is the Sushi Rain server running?', 3000));
  }, 300);
});

const css = document.createElement('style');
css.textContent = `
.srs-pw { display: grid; gap: 6px; margin-top: 12px; max-width: 28em; }
.srs-pw input {
  font: inherit; color: var(--sr-head); background: var(--srp-faint); border: 1px solid var(--srp-line);
  border-radius: 2px; padding: 6px 10px; outline: none;
}
.srs-pw input:focus { border-color: var(--sr-hl); box-shadow: 0 0 10px -4px var(--sr-hl); }
.srs-pw .srs-row { display: flex; gap: 8px; flex-wrap: wrap; }
.srs-pw .srp-btn { min-height: 0; padding: 5px 12px; }
.srs-msg { min-height: 1.3em; margin: 0; color: var(--sr-text); }
`;
document.head.appendChild(css);

const mk = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };

SR.panelSections = SR.panelSections || [];
SR.panelSections.push({
  id: 'saver',
  title: 'Screensaver',
  render(el, api) {
    const S = SR.settings, has = !!state.hasPassword;
    const p = mk('p', 'srn-sum');
    p.textContent = (S.saverOn
      ? `After ${S.saverMinutes} minute${S.saverMinutes == 1 ? '' : 's'} with no mouse or keyboard, the rain falls over your desktop on all your screens, then the black fades in with the time in the middle. Press S on it to change those timings (R there plays the start again). Touch anything to come back.`
      : 'Off. Turn it on under Settings › Screensaver.')
      + ' Your screen still locks on its usual timer.' + (fromServer ? '' : ' (Can’t reach the server right now.)');
    const p2 = mk('p', 'srn-sum', has
      ? (S.saverLock ? 'Password set: the screensaver always asks for it.' : 'Password set: press P on the screensaver to lock it, then only the password brings the desktop back.')
      : 'No password yet. Set one, then press P on the screensaver to lock it.' + (S.saverLock ? ' (“Always ask” does nothing until there is one.)' : ''));
    const b = mk('button', 'srp-btn');
    b.type = 'button';
    b.innerHTML = '<span>Try it now</span><small>move the mouse to come back</small>';
    b.addEventListener('click', () => {
      put({ preview: true })
        .then(() => { if (api && api.close) api.close(); SR.toast('Screensaver starting… move the mouse to come back', 2500); })
        .catch(() => SR.toast('Couldn’t reach the screensaver: is it running?', 3000));
    });

    // the password: changing or removing it needs the current one
    const form = mk('form', 'srs-pw');
    form.autocomplete = 'off';
    const field = (ph, id) => { const i = mk('input'); i.type = 'password'; i.placeholder = ph; i.id = id; i.autocomplete = 'new-password'; i.spellcheck = false; return i; };
    const cur = has ? field('current password', 'srs-cur') : null;
    const nw = field(has ? 'new password' : 'password', 'srs-new');
    const again = field('the same again', 'srs-again');
    const msg = mk('p', 'srs-msg');
    const row = mk('div', 'srs-row');
    const save = mk('button', 'srp-btn', has ? 'Change password' : 'Set password');
    save.type = 'submit';
    row.append(save);
    let remove = null;
    if (has) {
      remove = mk('button', 'srp-btn', 'Remove password');
      remove.type = 'button';
      row.append(remove);
    }
    const send = (newPw, done) => {
      msg.textContent = 'saving…';
      req({ setPassword: newPw, oldPassword: cur ? cur.value : '' }, [403])
        .then(c => {
          if (c.status === 403) { msg.textContent = 'The current password isn’t right.'; if (cur) { cur.value = ''; cur.focus(); } return; }
          state = c;
          SR.toast(done, 2500);
          if (api && api.refresh) api.refresh();
        })
        .catch(() => { msg.textContent = 'Couldn’t reach the Sushi Rain server.'; });
    };
    form.addEventListener('submit', e => {
      e.preventDefault();
      if (has && !cur.value) { msg.textContent = 'Type the current password first.'; cur.focus(); return; }
      if (!nw.value) { msg.textContent = 'Type a password.'; nw.focus(); return; }
      if (nw.value !== again.value) { msg.textContent = 'The two new passwords don’t match.'; again.value = ''; again.focus(); return; }
      send(nw.value, has ? 'Password changed' : 'Password set: press P on the screensaver to lock it');
    });
    if (remove) remove.addEventListener('click', () => {
      if (!cur.value) { msg.textContent = 'Type the current password to remove it.'; cur.focus(); return; }
      send('', 'Password removed');
    });
    form.append(...[cur, nw, again].filter(Boolean), row, msg);
    el.append(p, p2, b, form);
  },
});
})();
