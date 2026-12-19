/* E-P7 Live Twin. The Camera School drawing is cloned without its simulator events.
   The engine applies the camera profile's controls. The mode dial only shows the camera's mode. */
'use strict';

// ---- CameraSVG's collaborators in Camera School; the twin replaces all of their behaviour ----------
window.Sim = { getState: () => ({ mode: 'P', lens: 'lens25', filter: 'none', hood: false, leverOn: false, flashUp: false, fishLever: 'pan' }),
               setState() {}, getResolved: () => ({}) };
window.HUD = { toast() {}, tickSound() {}, dialTurn() {}, shutterPress() {}, armProfilePick() {} };
Object.defineProperty(window, 'Screen', { configurable: true, writable: true, value: {
  mount() {}, sync() {}, menu() {}, info() {}, playback() {}, ok() {}, shortcut() {},
  padISO() {}, padFlash() {}, padDrive() {}, padAF() {} } });
window.Lessons = { onDialMode() {} };
window.Rules = { ownership: () => ({ flash: { who: 'yours' }, profile: { who: 'yours' } }) };

const $ = s => document.querySelector(s);
const ALL_CAPS = ['status', 'connect', 'shoot', 'handback', 'get-photos', 'session', 'photos', 'recover', 'stop',
                  'key', 'down', 'up', 'dial', 'get', 'set', 'mode', 'snap', 'screen_id', 'wait_change', 'frame', 'stream'];
const HOLD_MS = 280;
const S = { info: null, caps: new Set(), status: null, controls: { keys: {}, refused: {}, modes: [] },
            refusalTime: 0, inflight: 0, run: null, scripts: [], settings: {}, shotStage: 'idle',
            newPhotos: 0, saving: false, savingText: '', copyProgress: null };
let shotStageTimer = null, liveSince = 0;

function renderShotStage(stage) {
  // "Live" shows for 1.4 s after a shot. The server repeats it with every update, so count from the first one.
  if (stage === 'live') {
    liveSince = liveSince || Date.now();
    if (Date.now() - liveSince >= 1400) stage = 'idle';
  } else if (stage === 'shooting' || stage === 'saving') liveSince = 0;
  S.shotStage = stage || 'idle';
  clearTimeout(shotStageTimer);
  const btn = $('#btnShot');
  if (!btn) return;
  btn.classList.remove('stage-shooting', 'stage-saving', 'stage-live');
  const blockedByScreen = !!(S.lastSnap && S.lastSnap.connected && S.lastSnap.screen != null && S.lastSnap.screen !== 0x0108);
  if (S.saving || S.shotStage === 'saving') {
    btn.textContent = 'Saving\u2026';
    btn.classList.add('stage-saving');
    btn.disabled = true;
  } else if (S.shotStage === 'shooting') {
    btn.textContent = 'Shooting\u2026';
    btn.classList.add('stage-shooting');
    btn.disabled = true;
  } else if (S.shotStage === 'live') {
    btn.textContent = 'Live';
    btn.classList.add('stage-live');
    btn.disabled = !!(S.lastSnap && S.lastSnap.busy) || blockedByScreen;
    shotStageTimer = setTimeout(() => { if (S.shotStage === 'live') renderShotStage('idle'); }, Math.max(50, 1400 - (Date.now() - liveSince)));
  } else {
    btn.textContent = 'Take photo';
    btn.disabled = !(S.lastSnap && S.lastSnap.status && S.lastSnap.status.held) || !!(S.lastSnap && S.lastSnap.busy) || blockedByScreen;
  }
}

// ---------------------------------------------------------------- mount the drawn camera
CameraSVG.mount($('#frontHost'), $('#topHost'), $('#backHost'));
for (const host of [$('#backHost'), $('#topHost')]) {
  const svg = host.querySelector('svg');
  svg.replaceWith(svg.cloneNode(true));                       // drops Camera School's listeners
}
$('#frontHost').innerHTML = '';
const BACK = $('#backHost svg'), TOP = $('#topHost svg');
for (const t of [...BACK.querySelectorAll('text'), ...TOP.querySelectorAll('text')]) {
  if (t.textContent.startsWith('back')) t.remove();          // calm page: no captions on the drawing
  if (t.textContent.startsWith('top plate')) t.remove();
}
TOP.setAttribute('viewBox', '30 28 940 318');                  // crop the top view to the body and lens
for (const id of ['svgFlashDoor', 'svgHotShoe', 'svgScreen']) {
  const el = BACK.querySelector('#' + id) || TOP.querySelector('#' + id);
  if (el) el.classList.add('tw-inert');
}

// ---------------------------------------------------------------- talking to the engine
async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Twin': '1' },
                                           body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  return r.json();
}

async function send(cmd, args = [], el = null) {
  S.inflight++; busy();
  pipeOut();
  if (el) el.classList.add('tw-sending');
  let res;
  try {
    res = await api('/api/cmd', { cmd, args });
  } catch (e) {
    res = { reply: { ok: false, cmd, reason: 'The engine is not answering (is ep7twin serve running?)', lost: true } };
  }
  S.inflight--; busy();
  const r = res.reply || {};
  if (el) {
    el.classList.remove('tw-sending');
    flash(el, r.ok);
  } else {
    const k = keyEl(cmd === 'key' || cmd === 'down' || cmd === 'up' ? String(args[0]) : null);
    if (k) flash(k, r.ok);
  }
  pipeBack(r);
  if (res.state) renderSnapshot(res.state);
  if (!r.ok) {
    const where = r.sent === false ? 'Nothing was sent.' : '';
    toast(`<b>${r.refused ? 'Refused' : r.lost ? 'No answer' : 'Failed'}</b> · ${esc(r.reason || cmd)} ${r.reason && r.reason.includes('Nothing was sent') ? '' : where}`);
  }
  return r;
}

function busy() { $('#busyDot').classList.toggle('on', S.inflight > 0); }
function esc(s) { return String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
function flash(el, ok) {
  el.classList.remove('tw-ok', 'tw-bad');
  void el.getBBox;                                              // restart the animation
  requestAnimationFrame(() => el.classList.add(ok ? 'tw-ok' : 'tw-bad'));
  setTimeout(() => el.classList.remove('tw-ok', 'tw-bad'), 800);
}

// ---------------------------------------------------------------- the path picture
const wires = [...document.querySelectorAll('.pipe .wire .pulse')];
const nodes = [...document.querySelectorAll('.pipe .node')];
function pulse(i, cls, delay) {
  setTimeout(() => {
    const p = wires[i]; if (!p) return;
    p.className = 'pulse'; void p.offsetWidth; p.className = 'pulse ' + cls;
    nodes[cls.startsWith('go') ? i + 1 : i].classList.add('hot');
    setTimeout(() => nodes.forEach(n => n.classList.remove('hot')), 380);
  }, delay);
}
function pipeOut() { pulse(0, 'go', 0); pulse(1, 'go', 120); pulse(2, 'go', 240); }
function pipeBack(r) {
  const bad = r.ok ? '' : ' bad';
  const from = r.sent === false ? 1 : 3;
  if (from === 3) { pulse(2, 'back' + bad, 0); pulse(1, 'back' + bad, 120); pulse(0, 'back' + bad, 240); }
  else pulse(0, 'back' + bad, 0);
  if (r.ms !== undefined) $('#latency').textContent = `${Math.round(r.ms)} ms`;
}

// ---------------------------------------------------------------- controls
const KEY_IDS = { svgMenuBtn: 'MENU', svgInfoBtn: 'INFO', svgPlayBtn: 'PLAY', svgAelBtn: 'AEL', svgPad_up: 'UP',
  svgPad_down: 'DOWN', svgPad_left: 'LEFT', svgPad_right: 'RIGHT', svgPad_ok: 'OK', svgEraseBtn: 'ERASE',
  svgFlashBtn: 'FLASH', svgShortcutBtn: 'FN', svgMovieBtn: 'MOVIE', svgOnOff: 'POWER' };
const KEY_LABEL = { MENU: 'MENU', INFO: 'INFO', PLAY: 'Playback', AEL: 'AEL / AFL', UP: 'Arrow up', DOWN: 'Arrow down',
  LEFT: 'Arrow left', RIGHT: 'Arrow right', OK: 'OK', ERASE: 'Erase', FLASH: 'Flash pop-up', FN: 'Top shortcut (Fn)',
  MOVIE: 'Movie / REC', POWER: 'ON / OFF' };
const ctlEls = {};
for (const [id, name] of Object.entries(KEY_IDS)) {
  const el = BACK.querySelector('#' + id) || TOP.querySelector('#' + id);
  if (el) { ctlEls[name] = el; wireKey(el, name); }
}
function keyEl(name) { return name ? ctlEls[name] : null; }

function keyAllowed(name) {
  return S.caps.has('key') && name in S.controls.keys && !(S.controls.now && S.controls.now[name] === false);
}
function keyWhy(name) {
  if (name in S.controls.refused) return S.controls.refused[name];
  if (!S.caps.has('key')) return `Buttons are unavailable in this session. This build offers: ${[...S.caps].join(', ')}.`;
  return (S.controls.why && S.controls.why[name]) || '';
}

function wireKey(el, name) {
  let pressing = false, held = false, timer = null;
  el.addEventListener('pointerdown', ev => {
    ev.preventDefault();
    if (!keyAllowed(name)) { send('key', [name], el); return; }     // the engine refuses and logs it
    el.setPointerCapture(ev.pointerId);
    pressing = true; held = false;
    el.style.transform = 'translateY(1.5px)';
    timer = setTimeout(() => {
      timer = null; held = true;
      el.classList.add('tw-held');
      send('down', [name], el);
    }, HOLD_MS);
  });
  const end = () => {
    if (!pressing) return;
    pressing = false;
    el.style.transform = '';
    if (timer) { clearTimeout(timer); timer = null; send('key', [name], el); }
    else if (held) { held = false; el.classList.remove('tw-held'); send('up', [name], el); }
  };
  el.addEventListener('pointerup', end);
  el.addEventListener('pointercancel', end);
}

// Like the real button: a quick click shoots, holding it is a half press. A cancelled gesture does neither.
const shutter = TOP.querySelector('#svgShutterBtn');
ctlEls.S1 = shutter;
(() => {
  let pointer = null, start = 0, timer = null, half = false;
  shutter.addEventListener('pointerdown', ev => {
    if (pointer !== null || ev.button !== 0 || !ev.isPrimary) return;
    ev.preventDefault(); ev.stopPropagation();
    shutter.setPointerCapture(ev.pointerId);
    pointer = ev.pointerId;
    start = ev.timeStamp; half = false;
    timer = setTimeout(() => { half = keyAllowed('S1'); if (half) halfDown(); }, HOLD_MS);
    shutter.style.transform = 'translateY(1.5px)';
  });
  const end = ev => {
    if (ev.pointerId !== pointer) return;
    pointer = null;
    clearTimeout(timer);
    shutter.style.transform = '';
    if (half) { half = false; halfUp(); return; }
    if (ev.type === 'pointerup' && ev.timeStamp - start < 220) shoot(shutter);
  };
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) shutter.addEventListener(type, end);
})();

// Half press: down while the button is held, up when it's let go. The PC lets go by itself after 10 s.
let halfOn = false;
const onArrows = () => !!(S.lastSnap && S.lastSnap.screen != null && S.screens && (S.screens[S.lastSnap.screen.toString(16).toUpperCase().padStart(4, '0')] || {}).kind === 'arrows');
function halfDown() {
  if (halfOn) return;
  if (keyAllowed('S1') && onArrows()) { send('key', ['S1'], $('#btnHalf')); return; }      // a tap closes ISO, focus points...
  if (!keyAllowed('S1') || S.lastSnap.screen !== 0x0108) return;
  halfOn = true;
  $('#btnHalf').classList.add('down');
  send('down', ['S1'], $('#btnHalf')).then(r => { if (!r.ok) { halfOn = false; $('#btnHalf').classList.remove('down'); } });
}
function halfUp() {
  if (!halfOn) return;
  halfOn = false;
  $('#btnHalf').classList.remove('down');
  send('up', ['S1'], $('#btnHalf'));
}
(() => {
  const b = $('#btnHalf');
  b.addEventListener('pointerdown', ev => {
    if (ev.button !== 0 || !ev.isPrimary) return;
    ev.preventDefault();
    b.setPointerCapture(ev.pointerId);
    halfDown();
  });
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) b.addEventListener(type, halfUp);
  window.addEventListener('blur', halfUp);
})();

// The control panel: the same commands as the drawn camera, with names
for (const b of document.querySelectorAll('#pad [data-key]')) wireKey(b, b.dataset.key);
for (const b of document.querySelectorAll('#pad [data-dial]')) b.addEventListener('click', () => dials[b.dataset.dial].step(+b.dataset.step));
function renderPad() {
  const snap = S.lastSnap || {}, held = !!(snap.status && snap.status.held);
  for (const b of document.querySelectorAll('#pad [data-key]')) {
    b.disabled = !keyAllowed(b.dataset.key);
    b.title = b.disabled ? keyWhy(b.dataset.key) : '';
  }
  const noHalf = !keyAllowed('S1') ? keyWhy('S1') : snap.screen !== 0x0108 && !onArrows() ? 'Half press works on the shooting screen.' : '';
  $('#btnHalf').disabled = !halfOn && !!noHalf;
  $('#btnHalf').title = noHalf;
  for (const b of document.querySelectorAll('#pad [data-dial]')) b.disabled = !(S.caps.has('dial') && S.controls.dials);
  $('#padHint').textContent = !held ? 'Press Connect to use these.'
    : snap.saving ? 'Saving a photo. The buttons come back when it\'s done.'
    : snap.screen === 0x0108 ? 'Hold Half press to focus. Arrows: up is ISO, right is flash, down is drive, left is the focus points.'
    : onArrows() ? 'The arrows choose. OK keeps it. Half press goes back to shooting.'
    : snap.screen === 0x1102 ? 'Up and down move. Right goes in, left comes back out. Menu closes it.' : '';
}

async function shoot(el) {
  renderShotStage('shooting');
  const r = await send('shot', [], el);
  if (r.extra && r.extra.shot) renderShot(r.extra.shot);
  if (!r.ok && S.shotStage !== 'live') renderShotStage('idle');
}

// Shoot's result: a big banner with the file, a thumbnail of the helper's copied JPEG, and the hand-back
function renderShot(s) {
  if (!s) return;
  const key = `${s.time}|${s.name}|${!!s.verifying}|${!!s.ok}`;
  if (S.shotKey === key) return;
  S.shotKey = key;
  const g = s.grade || {};
  const b = $('#shotBanner');
  b.hidden = false;
  b.classList.toggle('badgrade', !s.verifying && !s.ok);
  $('#shotMark').textContent = s.verifying ? 'Saving \u00b7 verifying\u2026' : s.ok ? 'Photo taken \u2713' : 'Photo taken \u2715 check failed';
  $('#shotName').textContent = s.names && s.names.length > 1 ? `${s.name} (+${s.names.length - 1} more)` : s.name;
  const src = s.thumb + '&t=' + Math.round(s.time);
  const f = (g.files || [])[0] || {};
  if (s.verifying) {
    $('#shotThumb').hidden = true;
    $('#shotGrade').textContent = `${g.observed} of ${g.expected} file${g.expected === 1 ? '' : 's'}` +
      (f.bytes ? ` \u00b7 ${Number(f.bytes).toLocaleString()} B` : '') + ' \u00b7 copied over USB, verifying SHA-256 and JPEG decode\u2026';
  } else {
    $('#shotThumb').hidden = !s.ok;
    if (s.ok) { $('#shotThumb').src = src; $('#shotLink').href = src; }
    $('#shotGrade').textContent = `${g.observed} of ${g.expected} file${g.expected === 1 ? '' : 's'}` +
      (f.bytes ? ` \u00b7 ${Number(f.bytes).toLocaleString()} B` : '') + (f.dims ? ` \u00b7 ${f.dims.join('\u00d7')}` : '') +
      (s.ok ? ' \u00b7 size and SHA-256 match the copy read over USB' : ` \u00b7 ${g.reason || 'check failed'}`);
    const t = $('#photoThumb');
    if (s.ok) { t.src = src; t.hidden = false; }
  }
  $('#shotBack').textContent = s.handed_back;
  $('#shotFolder').hidden = !s.photos_folder;
  $('#shotFolderPath').textContent = s.photos_folder || '';
  $('#shotFolder').title = s.photos_note || '';
}
$('#shotClose').addEventListener('click', () => { $('#shotBanner').hidden = true; });
$('#shotFolderOpen').addEventListener('click', () => api('/api/open-photos', {}));

function renderCopyProgress(p) {
  S.copyProgress = p && p.active ? p : null;
  const box = $('#copyBanner');
  if (!box) return;
  box.hidden = !S.copyProgress;
  if (S.copyProgress) {
    const done = Number(S.copyProgress.done || 0);
    const total = Math.max(1, Number(S.copyProgress.total || 1));
    const pct = Math.min(100, Math.round((done / total) * 100));
    $('#copyTitle').textContent = 'Copying photos\u2026';
    $('#copyCount').textContent = `${done} / ${total}`;
    $('#copyBarFill').style.width = `${Math.max(8, pct)}%`;
    $('#copySub').textContent = S.copyProgress.name
      ? `${S.copyProgress.name}${S.copyProgress.bytes ? ' \u00b7 ' + Number(S.copyProgress.bytes).toLocaleString() + ' B' : ''} \u00b7 verifying size & JPEG decode`
      : 'Preparing card listing over USB\u2026';
  }
  if (S.lastSnap) renderPhotoQueue(S.lastSnap);
}

function renderPhotoQueue(snap) {
  const n = Number((snap && snap.new_photos) || 0);
  S.newPhotos = n;
  const copying = !!(S.copyProgress && S.copyProgress.active);
  const busy = !!(snap && snap.busy);
  const saving = !!(snap && snap.saving);
  const btn = $('#btnGetPhotos'), badge = $('#photoBadge'), cardBtn = $('#cardGetPhotos'), queue = $('#photoQueue');
  if (btn && badge) {
    if (copying) {
      btn.disabled = true;
      btn.classList.add('copying');
      btn.classList.remove('has-photos');
      if (btn.childNodes[0]) btn.childNodes[0].nodeValue = 'Copying ';
      badge.hidden = false;
      badge.textContent = `${S.copyProgress.done || 0}/${S.copyProgress.total || n || 1}`;
    } else {
      btn.classList.remove('copying');
      if (btn.childNodes[0]) btn.childNodes[0].nodeValue = 'Get photos ';
      btn.disabled = busy || saving || n <= 0;
      btn.classList.toggle('has-photos', n > 0 && !saving);
      badge.hidden = n <= 0;
      badge.textContent = n > 0 ? `${n} new` : '';
    }
  }
  if (cardBtn) {
    cardBtn.hidden = copying || n <= 0;
    cardBtn.disabled = busy || saving;
    cardBtn.textContent = n > 0 ? `Get ${n} photo${n === 1 ? '' : 's'}` : 'Get photos';
  }
  if (queue) {
    queue.hidden = n <= 0;
    if (n > 0) queue.textContent = `${n} new photo${n === 1 ? '' : 's'} on the camera \u2014 press Get photos to copy.`;
  }
}

// dials: drag around the centre or scroll; steps are sent in small batches
function wireDial(groupId, rotorId, cx, cy, which) {
  const g = TOP.querySelector('#' + groupId), rotor = TOP.querySelector('#' + rotorId);
  let vis = 0, drag = false, lastA = 0, acc = 0, pending = 0, flushT = null;
  const spin = d => { vis += d * 18; rotor.setAttribute('transform', `rotate(${vis} ${cx} ${cy})`); };
  const flush = () => { flushT = null; if (!pending) return; const n = pending; pending = 0; send('dial', [which, n], g); };
  const step = d => {
    if (!S.caps.has('dial')) { if (!flushT) { send('dial', [which, d], g); flushT = setTimeout(() => (flushT = null), 1200); } return; }
    spin(d); pending += d; if (!flushT) flushT = setTimeout(flush, 140);
  };
  const angle = ev => {
    const r = TOP.getBoundingClientRect(), vb = TOP.viewBox.baseVal;
    return Math.atan2(vb.y + (ev.clientY - r.top) / r.height * vb.height - cy,
                      vb.x + (ev.clientX - r.left) / r.width * vb.width - cx) * 180 / Math.PI;
  };
  g.addEventListener('pointerdown', ev => {
    if (ev.target.closest('#svgShutterBtn')) return;
    ev.preventDefault(); g.setPointerCapture(ev.pointerId); drag = true; acc = 0; lastA = angle(ev);
  });
  g.addEventListener('pointermove', ev => {
    if (!drag) return;
    const a = angle(ev); let d = ((a - lastA) % 360 + 540) % 360 - 180; lastA = a; acc += d;
    while (acc > 22) { acc -= 22; step(1); }
    while (acc < -22) { acc += 22; step(-1); }
  });
  const up = () => { drag = false; };
  g.addEventListener('pointerup', up); g.addEventListener('pointercancel', up);
  g.addEventListener('wheel', ev => { ev.preventDefault(); step(ev.deltaY > 0 ? 1 : -1); }, { passive: false });
  return { el: g, step };
}
const dials = { front: wireDial('svgFrontDial', 'frontDialRotor', 720, 185, 'front'),
                rear: wireDial('svgRearDial', 'rearDialRotor', 845, 302, 'rear') };

// mode dial: shows the camera's mode (setting 24). Where a camera allows mode changes, click a letter (or scroll) to set it;
// the other positions are greyed with the reason. older profiles refuse remote mode changes, so it only shows there.
const modeDial = TOP.querySelector('#svgModeDial'), modeRotor = TOP.querySelector('#dialRotor');
let modeAngle = 0, modeAnim = null;
function showMode(m) {
  const i = CameraSVG.MODES.indexOf(m);
  if (i < 0) return;
  const from = modeAngle, delta = ((-i * 36 - from) % 360 + 540) % 360 - 180, t0 = performance.now();
  cancelAnimationFrame(modeAnim);
  const tick = now => {
    const p = Math.min(1, (now - t0) / 320), e = 1 - Math.pow(1 - p, 3);
    modeAngle = from + delta * e + (p < 1 ? Math.sin(p * Math.PI * 2.5) * (1 - p) * 2 : 0);
    modeRotor.setAttribute('transform', `rotate(${modeAngle} 505 240)`);
    if (p < 1) modeAnim = requestAnimationFrame(tick);
  };
  modeAnim = requestAnimationFrame(tick);
}
function nearestMode(ev) {                           // the letter nearest the pointer, wherever the rotor is
  let best = null, bd = 1e9;
  for (const t of modeDial.querySelectorAll('[data-mode]')) {
    const r = t.getBoundingClientRect(), d = Math.hypot(r.x + r.width / 2 - ev.clientX, r.y + r.height / 2 - ev.clientY);
    if (d < bd) { bd = d; best = t.dataset.mode; }
  }
  return bd < 40 ? best : null;
}
function askMode(m) {
  const ok = (S.controls.modes || []).includes(m);
  if (!ok) {
    toast(`<b>Mode ${esc(m)} · refused</b> · ${esc((S.controls.why_mode || {})[m] || 'Hand back before turning the mode dial.')}`, 'info', 5000);
    return;
  }
  if (!S.controls.mode_ok) {
    toast('<b>Mode</b> · the PC can set the mode only on the shooting screen while it holds the camera.', 'info', 4000);
    return;
  }
  send('mode', [m], modeDial);
}
modeDial.addEventListener('pointerdown', ev => {
  ev.preventDefault();
  if (!(S.controls.modes || []).length) {
    toast(S.controls.mode_off ? `<b>Mode dial shows only</b> · ${esc(S.controls.mode_off)}`
      : '<b>Mode dial shows only</b> · hand back before turning the mode dial.', 'info', 4500);
    return;
  }
  const m = nearestMode(ev);
  if (m) askMode(m);
  else toast('<b>Mode dial</b> · click a letter: P, A, S or M.', 'info', 2500);
});
modeDial.addEventListener('wheel', ev => {           // scroll steps through P/A/S/M from the camera's mode
  const modes = S.controls.modes || [];
  if (!modes.length) return;
  ev.preventDefault();
  const cur = modes.indexOf(S.shownMode), next = modes[Math.max(0, Math.min(modes.length - 1, (cur < 0 ? 0 : cur) + (ev.deltaY > 0 ? 1 : -1)))];
  if (next && next !== S.shownMode && !S.inflight) askMode(next);
}, { passive: false });

// ---------------------------------------------------------------- tooltips
const tip = $('#tip');
function setTips() {
  for (const [name, el] of Object.entries(ctlEls)) {
    if (name === 'S1') continue;
    const ok = keyAllowed(name);
    el.classList.toggle('tw-ctl', ok);
    el.classList.toggle('tw-off', !ok);
    el.dataset.tipTitle = ok ? KEY_LABEL[name] : `${KEY_LABEL[name]} · refused`;
    el.dataset.tip = ok ? 'Click to tap. Hold to keep it pressed (the PC lets go after 10 s).' : keyWhy(name);
  }
  shutter.classList.add('tw-ctl');
  shutter.dataset.tipTitle = 'Shutter';
  shutter.dataset.tip = 'Quick click to take a photo. Hold for a half press.';
  renderPad();

  for (const [which, d] of Object.entries(dials)) {
    const ok = S.caps.has('dial') && S.controls.dials !== false;
    for (const child of d.el.children) if (child.id !== 'svgShutterBtn') child.classList.toggle('tw-off', !ok);
    d.el.classList.toggle('tw-ctl', ok);
    d.el.dataset.tipTitle = `${which} dial` + (ok ? '' : ' · refused');
    d.el.dataset.tip = ok ? 'Drag around it or scroll. Steps go to the camera in small batches (5 at most per call).'
                          : !S.caps.has('dial') ? 'This camera has no dial command.'
                          : 'Dials work only on the shooting screen (0108) or the Super Control Panel (0403), while the PC holds the camera.';
  }
  const pcModes = (S.controls.modes || []).length > 0, modeOk = pcModes && !!S.controls.mode_ok;
  modeDial.classList.toggle('tw-ctl', modeOk);
  modeDial.classList.toggle('tw-off', !modeOk);
  modeDial.dataset.tipTitle = pcModes ? `Mode dial · ${modeOk ? 'click P, A, S or M' : 'not now'}` : 'Mode dial · shows only';
  modeDial.dataset.tip = pcModes
    ? (modeOk ? 'Click a letter (or scroll) to set P, A, S or M over USB. AP and the other positions stay on the camera\'s own dial. '
              + 'The camera keeps the original mode and exposure and restores them on hand-back. Turning the physical dial meanwhile blocks the hand-back (gate 126) until it is back.'
              : 'The PC can set the mode only on the shooting screen (0108) while it holds the camera.')
    : S.controls.mode_off ? `Shows the camera's mode (setting 24) only. ${S.controls.mode_off}`
    : S.caps.has('mode')
      ? 'Shows the camera\'s mode (setting 24, read with Read all). Hand back before turning the mode dial.'
      : 'The mode dial only shows the mode.';
  for (const t of modeDial.querySelectorAll('[data-mode]'))
    t.style.opacity = !pcModes || (S.controls.modes || []).includes(t.dataset.mode) ? '' : '.35';
  $('#legendAelFn').classList.toggle('off', !('AEL' in (S.controls.keys || {})));
}
document.addEventListener('pointermove', ev => {
  const t = ev.target.closest && ev.target.closest('[data-tip]');
  if (!t) { tip.classList.remove('show'); return; }
  tip.innerHTML = `<b>${esc(t.dataset.tipTitle || '')}</b>${esc(t.dataset.tip)}`;
  tip.classList.toggle('off', t.classList.contains('tw-off'));
  tip.style.left = Math.min(window.innerWidth - 320, ev.clientX + 16) + 'px';
  tip.style.top = (ev.clientY + 18) + 'px';
  tip.classList.add('show');
});

// ---------------------------------------------------------------- screen toast
let toastT = null;
function toast(html, kind = 'bad', ms = 3200) {
  const t = $('#screenToast');
  t.innerHTML = html; t.className = 'screen-toast show' + (kind === 'info' ? ' info' : '');
  clearTimeout(toastT); toastT = setTimeout(() => (t.className = 'screen-toast'), ms);
}

// ---------------------------------------------------------------- rendering state
function renderInfo(info) {
  S.info = info;
  S.caps = new Set(info.caps);
  const mock = info.kind === 'mock';
  const buildName = info.build;
  $('#linkLabel').textContent = mock ? `Mock camera · ${buildName}` : `USB · ${buildName}`;
  $('h1').textContent = `${info.camera} · ${info.build}`; document.title = `om-usb · ${info.camera}`;
  $('#linkLabel').title = [info.label, info.manifest].filter(Boolean).join('\n');
  $('#watchToggle').title = "Continuous live view stream. " + (info.stream_cancel
    ? 'A PC button ends the current stream at once, then Watch carries on. '
    : 'A PC button waits for the current stream to end. ') + 'Camera buttons and PC work together.';
  document.body.classList.toggle('is-mock', mock);
  $('#pipeHelper').textContent = 'ep7live1.py';
  $('#pipeHelperSub').textContent = `helper ${info.build}` + (info.hand_off === 'fast' ? ' · fast hand-off' : '')
    + (mock ? ' · in-process' : '');
  $('#pipeCam').classList.toggle('mock', mock); $('#pipeCam').classList.toggle('live', !mock);
  $('#pipeCam').querySelector('b').textContent = mock ? 'mockcam.py' : info.camera;
  $('#pipeCamSub').textContent = mock ? 'receipts, simulated' : 'USB';
  $('#caps').innerHTML = `<span class="chip ${mock ? 'mock' : 'cam'}">${mock ? 'MOCK' : 'CAMERA'}</span>` +
    ALL_CAPS.map(c => `<span class="chip ${S.caps.has(c) ? 'on' : ''}" title="${S.caps.has(c) ? 'this build has it' : 'unavailable'}">${c}</span>`).join('');
  setTips();
}

const plain = s => String(s ?? '').replace(/\s*\(est\.[^)]*\)/, '');      // an estimated aperture shows as just its number
function modeName(v) { return (S.controls.mode_names || {})[String(v)] || (v != null ? `raw ${v}` : null); }
function expoValue(sid, raw) {                       // the camera's get value -> the table's property value, or null
  const t = ((S.controls.exposure || {})[sid] || {}).choices || [];
  const lbl = (S.lastSnap && S.lastSnap.exposure || {})[sid];
  const hit = t.find(([v, l]) => l === lbl);
  return hit ? String(hit[0]) : null;
}
function renderExposureControls(snap) {
  const box = $('#expoPick'), expo = S.controls.exposure || {}, modes = S.controls.modes || [];
  const has = Object.keys(expo).length > 0;
  box.classList.toggle('hidden', !has);
  if (!has) return;
  const vals = snap.settings || {};
  const cur = vals['24'] != null ? modeName(vals['24']) : null;
  const all = ['P', 'A', 'S', 'M', 'AP'];
  const seg = $('#modeSeg');
  if (!modes.length) seg.textContent = 'Turn the dial on the camera';
  else {
  if (seg.dataset.built !== all.join()) {
    seg.innerHTML = all.map(m => `<button class="mini" data-mode="${m}">${m}</button>`).join('');
    seg.querySelectorAll('button').forEach(b => b.addEventListener('click', () => askMode(b.dataset.mode)));
    seg.dataset.built = all.join();
  }
  seg.querySelectorAll('button').forEach(b => {
    const m = b.dataset.mode, ok = modes.includes(m);
    b.classList.toggle('cur', m === cur);
    b.classList.toggle('na', !ok);
    b.disabled = ok && !S.controls.mode_ok;
    b.title = ok ? `Set ${m} over USB (the helper checks the camera's readback)` : ((S.controls.why_mode || {})[m] || '');
  });
  }
  for (const sid of ['3', '4', '6']) {
    const sel = $('#sel' + sid), t = (expo[sid] || {}).choices || [];
    if (sel.dataset.built !== String(t.length)) {
      sel.innerHTML = '<option value="" disabled>—</option>' + t.map(([v, l]) => `<option value="${v}">${esc(plain(l))}</option>`).join('');
      sel.dataset.built = String(t.length);
      sel.addEventListener('change', () => {
        if (!sel.value) return;
        const label = sel.options[sel.selectedIndex].text;
        toast(`<b>${esc(((expo[sid] || {}).name) || 'SID ' + sid)}</b> · setting ${esc(label)}; the camera reads it back.`, 'info', 2500);
        send('set', [sid, sel.value], sel);
      });
    }
    const raw = vals[sid];
    const v = raw != null ? expoValue(sid, raw) : null;
    if (document.activeElement !== sel) {
      const extra = sel.querySelector('option[data-raw]');
      if (extra) extra.remove();
      if (v) sel.value = v;
      else if (raw != null) {                        // a camera value outside the table (e.g. the original F8.0)
        const o = document.createElement('option');
        const lbl = ((S.lastSnap && S.lastSnap.exposure) || {})[sid];
        o.value = ''; o.disabled = true; o.dataset.raw = '1';
        o.textContent = lbl && !/^raw /.test(lbl) ? plain(lbl) : `raw ${raw} (not in the table)`;
        sel.prepend(o); sel.value = '';
      } else sel.value = '';
    }
    sel.disabled = !S.controls.exposure_ok;
  }
  const pc = snap.pc_changes;
  // calm page: the explanation is hover text; only the live warning (PC changes active) stays on the page
  const expoWhy = !S.controls.exposure_ok
    ? 'Mode and exposure can be set only on the shooting screen (0108) while the PC holds the camera.'
    : pc ? `PC changes active · original mode ${pc.original || '?'} · hand-back restores the original mode and exposure exactly. Don't turn the physical dial meanwhile (gate 126).`
         : 'Exact values from the camera profile only. The camera keeps the originals and restores them on hand-back.';
  $('#expoPickNote').textContent = pc && S.controls.exposure_ok ? expoWhy : '';
  $('#expoPick').title = expoWhy;
}
function renderSettings(snap) {
  const vals = snap.settings || {}, sids = S.controls.sids || {};
  S.lastSnap = snap;
  const changed = k => S.settings[k] !== undefined && S.settings[k] !== vals[k];
  const exp = snap.exposure || {};
  $('#expoGrid').innerHTML = Object.entries(sids).map(([k, d]) => {
    const v = vals[k], shown = k === '24' && v != null ? `${modeName(v)}` : exp[k] && v != null ? plain(exp[k]) : v;
    return `<div title="Setting ${k}${v != null ? ', camera value ' + esc(v) : ''}"><span>${esc(d.name)}</span><b class="${changed(k) ? 'flash' : ''}">${esc(shown ?? '—')}</b></div>`;
  }).join('');
  S.settings = Object.assign({}, vals);
  renderExposureControls(snap);
  $('#btnReadSettings').disabled = !(S.caps.has('get') && S.controls.settings_ok);
  $('#expoNote').textContent = '';
  $('#expoGrid').title = !S.caps.has('get') ? 'This build has no settings read.'
    : S.controls.settings_ok ? 'Raw values from the camera (get).' : 'Readable only on the shooting screen while held.';
  const m = vals['24'] != null ? modeName(vals['24']) : null;
  if (m && m !== S.shownMode) { S.shownMode = m; showMode(m); }
}
function renderPhoto(g) {
  if (!g || (S.lastGrade && JSON.stringify(g) === JSON.stringify(S.lastGrade))) return;
  S.lastGrade = g;
  const card = $('#cardPhoto');
  card.classList.toggle('good', g.ok); card.classList.toggle('badgrade', !g.ok);
  $('#photoText').className = 'reason';
  $('#photoText').textContent = `${g.observed} of ${g.expected} file${g.expected === 1 ? '' : 's'} · ${g.ok ? 'size and SHA-256 match the copy read over USB' : g.reason} · card comparison pending`;
  $('#photoFiles').innerHTML = g.files.map(f => `<li class="${f.ok ? '' : 'bad'}">${f.ok ? '✓' : '✕'} ${esc(f.path)} · ${f.bytes} B${f.dims ? ' · ' + esc(f.dims.join('×')) : ''}</li>`).join('');
}

function renderSnapshot(snap) {
  if (!snap) return;
  if (snap.info && (!S.info || JSON.stringify(snap.info.caps) !== JSON.stringify(S.info.caps) || snap.info.label !== S.info.label)) renderInfo(snap.info);
  if (snap.controls) { S.controls = snap.controls; setTips(); }
  const st = snap.status;
  S.status = st;
  // the instruction bar
  const al = snap.alert, bar = $('#alertBar');
  // the kind as 'alert-KIND': a bare 'mirror' class also matched the camera screen's .mirror rule (position: absolute),
  // which drew the STOP banner under the camera panel, out of reach
  // calm page: the text is clipped to two lines; a click on it opens the rest (kept open while the same alert shows)
  if (!al || al.text !== S.alertOpenText) S.alertOpenText = null;
  bar.className = 'alert-bar' + (al ? ' show alert-' + al.kind : '') + (al && S.alertOpenText === al.text ? ' open' : '');
  $('#alertTitle').textContent = al ? ({ menu: 'Menu open', dial: 'Mode dial moved', stall: 'Hand-back stalled', live: 'Live mode not on',
                                           mirror: 'The helper stopped this hold', cursor: 'Menu cursor unknown',
                                           session: 'The helper session for this hold has ended',
                                           recover96: 'The camera saved a photo: press Recover',
                                           body: 'Camera shutter activity: press Recover after saving finishes',
                                           entry: 'Entry did not complete: press Recover',
                                           verify: 'Photo verification failed',
                                           auto: 'Watch stopped: recovering' }[al.kind] || 'Note') : '';
  $('#alertText').textContent = al ? al.text : '';
  $('#alertAct').hidden = !(al && al.action === 'status-release');
  // session / connection
  const held = st && st.held, fault = st && (st.fault || st.stopped);
  S.saving = !!snap.saving;
  S.savingFor = Number(snap.saving_elapsed) || 0;
  setRecording(!!(snap.session && snap.session.recording && snap.status && snap.status.held));
  S.savingText = snap.saving_text || '';
  if (snap.copy_progress !== undefined) renderCopyProgress(snap.copy_progress);
  else renderPhotoQueue(snap);
  const copying = !!(S.copyProgress && S.copyProgress.active);
  $('#cardHold').classList.toggle('held', !!held);
  document.body.classList.toggle('is-held', !!held);
  $('#cardHold').classList.toggle('fault', !!fault);
  $('#holdIcon').textContent = fault ? '!' : copying ? '\u21e9' : held ? '\u{1F512}' : '\u25cb';
  $('#holdText').textContent = !st ? 'Not checked' : fault ? 'Stopped'
    : copying ? 'Copying photos'
    : held && S.saving ? 'Connected \u00b7 saving'
    : held ? 'Connected' : 'Handed back';
  $('#holdSub').innerHTML = !st ? 'Click <b>Status</b> or <b>Connect</b>.' :
    copying ? `${S.copyProgress.done || 0} of ${S.copyProgress.total || 1} copied over USB`
    : !held ? 'Unplug it to use it as normal'
    : [S.saving ? esc(S.savingText || 'Saving\u2026') : 'Camera buttons & PC active',
       S.newPhotos > 0 ? `${S.newPhotos} new photo${S.newPhotos === 1 ? '' : 's'}` : null,
       st.keys_held ? `keys held ${st.keys_held}` : null,
       fault && `<span style="color:var(--red)">${esc(st.fault || 'session stopped')}</span>`].filter(Boolean).join(' \u00b7 ');
  // screen
  const hex = snap.screen != null ? snap.screen.toString(16).toUpperCase().padStart(4, '0') : (st && st.screen_hex) || '----';
  const scr = st || {};
  const label = snap.screen_label || '';
  const kind = (snap.screen != null && S.screens && S.screens[hex]) ? S.screens[hex].kind : (scr.screen_kind || 'unknown');
  $('#screenId').textContent = hex;
  $('#screenKind').textContent = kind; $('#screenKind').className = 'kind ' + kind;
  $('#screenName').textContent = label.slice(5) || scr.screen_name || '';
  // the local menu map (read only): the row under the cursor by name, and its danger note
  if (snap.menu_label) {
    $('#screenName').textContent = snap.menu_label;
    $('#screenName').title = `Status word 32 = ${(snap.cursor >>> 0).toString(16).toUpperCase().padStart(8, '0')} (page, level, row ID or option), named from the local menu map. ${snap.menu_map || ''}`
      + (snap.menu_danger ? `\nDanger row: ${snap.menu_danger.reason} The PC never presses OK or RIGHT here.` : '');
  } else {
    $('#screenName').title = snap.menu_map || '';
  }
  $('#screenName').classList.toggle('danger', !!snap.menu_danger);
  $('#mirror').classList.toggle('blocked', kind === 'blocked');
  $('#mirror').classList.toggle('camera-screen', (kind === 'unknown' || kind === 'picker') && !!held);
  // settings and the last photo
  renderSettings(snap);
  renderPhoto(snap.jpeg);
  // refusal
  const ref = snap.last_refusal;
  if (ref && ref.time !== S.refusalTime) {
    S.refusalTime = ref.time;
    $('#refusalText').className = 'reason'; $('#refusalText').textContent = ref.reason;
    $('#refusalMeta').textContent = `${ref.cmd} ${(ref.args || []).join(' ')} · ${ref.screen_label || 'screen not read'} · ${ref.sent ? 'refused by the camera' : 'refused on the PC, nothing sent'} · ${new Date(ref.time * 1000).toLocaleTimeString()}`;
    const card = $('#cardRefusal'); card.classList.remove('new'); void card.offsetWidth; card.classList.add('new');
  }
  if (st && st.last_refusal && !ref) {
    $('#refusalText').className = 'reason'; $('#refusalText').textContent = st.last_refusal;
    $('#refusalMeta').textContent = 'from the camera status';
  }
  // actions and the screen call-to-action
  const running = !!snap.busy || copying;
  $('#btnHold').disabled = running || !!held;
  $('#btnHold').classList.toggle('primary', !held);
  $('#btnShot').classList.toggle('primary', !!held && !S.saving && S.newPhotos === 0 && (snap.screen == null || snap.screen === 0x0108));
  $('#btnLeave').disabled = running || !held || S.saving;
  const hb = (S.controls && S.controls.handback) || '';
  $('#btnLeave').classList.toggle('soft-off', !!hb);
  $('#btnLeave').title = hb;
  $('#btnRecover').disabled = running || !held || S.saving;
  $('#btnRecover').title = '';
  const keep = !!(S.controls && S.controls.recover96);
  $('#btnRecover').classList.toggle('primary', keep);
  if (keep) { $('#btnRecover').title = S.controls.recover96_text; $('#btnLeave').disabled = true; $('#btnLeave').title = S.controls.recover96_text; }
  if (!held || S.saving) $('#handbackPrompt').hidden = true;
  renderShotStage(S.saving ? 'saving' : (S.shotStage === 'saving' ? 'idle' : S.shotStage));
  if (S.mirror) renderLiveNotice(S.mirror.lv || {}, (S.mirror.lv && S.mirror.lv.mode) || {});
  const showCta = st && !held && !fault && kind !== 'blocked' && !running;
  $('#screenCta').classList.toggle('show', !!showCta);
  $('#ctaHold').textContent = 'Connect';
  $('#ctaText').textContent = 'The camera shows its USB (MTP) screen while the cable is in. Unplug it to use it as normal.';
  $('#ctaHold').title = 'Connect to start a session (camera buttons and PC work together).';
  renderPad();
}

// ---------------------------------------------------------------- the mirror
let frameUrl = null, loadingFrame = false, nextFrame = null;
async function loadFrame(seq) {
  if (loadingFrame) { nextFrame = seq; return; }
  loadingFrame = true;
  try {
    const r = await fetch('/api/frame.jpg?' + seq);
    if (r.ok) {
      const url = URL.createObjectURL(await r.blob());
      const im = new Image(); im.src = url; await im.decode();
      $('#frame').src = url;
      if (frameUrl) URL.revokeObjectURL(frameUrl);
      frameUrl = url;
    }
  } catch (e) { /* the next frame will try again */ }
  loadingFrame = false;
  if (nextFrame !== null) { const s = nextFrame; nextFrame = null; loadFrame(s); }
}
// the live mirror's own figures (mirror.py): frames shown per second over 5 s, and the median snap time
// a short save behind a moving live view needs no banner; one that stops the picture or drags on does
const saveStops = lv => lv.issue === 'saving' || (S.saving && (S.savingFor >= 4 || !(lv.watch && lv.watch.streaming)));
function setRecording(on) {
  if (on === !!S.recSince) return;
  S.recSince = on ? Date.now() : 0;
  clearInterval(S.recTimer);
  const badge = $('#recBadge'), tick = () => {
    const s = Math.floor((Date.now() - S.recSince) / 1000);
    badge.textContent = `\u25cf REC ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
  };
  badge.hidden = !on;
  if (on) { tick(); S.recTimer = setInterval(tick, 500); }
}
function renderLiveNotice(lv, mode) {
  const box = $('#liveNotice');
  if (!box) return;
  if (box.parentElement === $('#mirror')) $('#backWrap').before(box);
  let kind = '', text = '';
  if (saveStops(lv)) {
    kind = 'saving';
    text = S.savingText || lv.note || 'Saving\u2026';
  } else if (lv.issue === 'blocked') {
    kind = 'blocked';
    text = lv.note || 'Blocked screen open on the camera; PC keys wait until it closes.';
  } else if (lv.issue === 'menu' || (S.lastSnap && S.lastSnap.connected && S.lastSnap.screen === 0x1102)) {
    kind = 'menu';
    text = lv.note || 'Menu open on the camera. Live view returns when it closes.';
  } else if (lv.issue) {
    kind = lv.issue;
    text = lv.note || '';
  }
  if (box.textContent !== text) box.textContent = text;
  box.dataset.kind = kind || 'rate';
  box.hidden = !text;
  if (kind) {
    $('#mirrorState').textContent = '';
    $('#liveDot').classList.remove('live', 'lv');
  }
}

function renderMirror(m) {
  if (!m) return;
  S.mirror = m;
  const el = $('#mirrorFps');
  const cost = m.snap_ms ? ` · snap ${m.snap_ms} ms` : '';
  el.textContent = !m.on ? 'Overlay off' : m.paused ? 'Paused'
    : m.rate > 0 ? `Overlay ${m.rate.toFixed(1)}/s` : (m.state ? m.state.charAt(0).toUpperCase() + m.state.slice(1) : '–');
  el.classList.toggle('live', !!m.on && !m.paused && m.rate > 0);
  const c = m.counts || {};
  el.title = [`State: ${m.state}`, m.max_rate ? `At most about ${m.max_rate}/s (one snap ≈ ${m.snap_ms} ms end to end` +
    (m.usb_ms ? `, of which the camera's own read ${m.usb_ms} ms)` : ')') : '',
    `Frames ${c.frames || 0} · unchanged ticks ${c.unchanged || 0} · skipped ${(c.skipped || 0) + (c.refused || 0)} · helper stops ${c.stops || 0}`,
    m.last_log ? `Last: ${m.last_log.text}` : ''].filter(Boolean).join('\n');
  const t = $('#mirrorToggle');
  t.textContent = 'Overlay';
  t.classList.toggle('off', !m.on);
  t.setAttribute('aria-pressed', String(!!m.on));
  const nt = $('#notesToggle');
  nt.classList.toggle('off', !m.notes);
  nt.setAttribute('aria-pressed', String(!!m.notes));
  // live view
  const lv = m.lv || {}, b = $('#lvToggle');
  b.hidden = !lv.available;
  b.textContent = 'Live view';
  b.classList.toggle('off', !lv.on);
  b.setAttribute('aria-pressed', String(!!lv.on));
  // watch mode: the helper's timed stream in chunks
  const w = lv.watch || {}, wb = $('#watchToggle');
  wb.hidden = !w.available;
  wb.textContent = 'Watch';
  wb.classList.toggle('off', !w.on);
  wb.setAttribute('aria-pressed', String(!!w.on));
  // Display (Both screens / PC only) and target fps
  const md = lv.mode || {}, rb = $('#lvMode');
  renderLiveNotice(lv, md);
  rb.hidden = !md.available;
  if (md.available) {
    const ds = $('#lvDisplay'), ts = $('#lvTarget');
    if (document.activeElement !== ds) ds.value = md.display;
    for (const o of ts.options) {
      const t = (md.targets || []).find(x => String(x.fps == null ? '' : x.fps) === o.value) || {};
      o.hidden = !t.label;                                   // a target this profile doesn't offer
      o.disabled = !t.available;
      o.textContent = t.label ? (t.fps == null ? 'Auto' : String(t.fps)) + (t.experimental ? ' (test)' : '') : o.textContent;
      o.title = t.experimental ? 'Both screens may fall back to Auto.' : '';
    }
    if (document.activeElement !== ts) ts.value = md.target == null ? '' : String(md.target);
    rb.classList.toggle('pending', !!md.pending);
    ts.title = md.targets_hidden || '';
    if (md.picker) rb.dataset.state = `Target ${md.target_label}. Camera: ${md.active_text || 'decision pending'}.`
      + ' A change applies at the next live frame.';
    else rb.dataset.state = (md.pending ? `This session: ${md.hold_text}, ${md.hold_target}. ${md.choice} next.`
                       : md.hold_text ? `This session: ${md.hold_text}, ${md.hold_target}.`
                       : `${md.choice} on connect.`)
                     + (md.target_note ? ` ${md.target_note}` : '');
  }
  // measured fps, then the target asked for, then what the camera adopted (its own X15 word, never inferred)
  const modeTag = !md.available ? '' : md.picker ? ` · camera ${md.active_text || 'decision pending'}`
    : md.hold ? (md.hold === 'pc-fast' ? ' · PC only' : ' · both screens') : '';
  const targetTag = !md.available ? '' : md.picker ? ` · target ${md.target_label}`
    : ` (target ${md.hold_target || md.target_text || 'Auto'})`;
  const fellBack = md.available && md.fallback ? (md.picker ? ' · FELL BACK TO AUTO' : ` · ${md.fallback}`) : '';
  el.classList.toggle('fallback', !!(md.available && md.picker && md.fallback));
  const osdTag = !m.on ? ' · no overlay (mirror off)' : lv.osd_note ? ' · no overlay (OSD read refused)' : '';
  const camFps = (lv.camera_rate || 0).toFixed(1);
  // One short line: the fps shown here (the camera's own rate if it is higher), the display and target, any fallback.
  // The full figures (camera decision, stream length, gaps, misses, fetch and overlay times) are on hover.
  const pair = md.available ? (md.picker ? (md.target_label || '') : (md.hold ? (md.hold === 'pc-fast' ? 'PC only' : 'Both screens') : md.choice || '')) : '';
  const shortTail = (pair ? ` · ${pair}` : '') + (md.available && md.fallback ? ' · fell back to Auto' : '')
                    + (!m.on ? ' · no overlay' : lv.osd_note ? ' · no overlay' : '');
  if (w.on && lv.on && lv.state === 'live view' && (lv.rate > 0 || w.chunks)) {
    const shown = lv.rate || 0, cam = w.camera_rate || lv.camera_rate || 0;
    el.textContent = `${shown.toFixed(1)} fps` + (cam - shown >= 1 ? ` (camera ${cam.toFixed(1)})` : '') + shortTail;
    el.dataset.detail = `watch ${(lv.rate || 0).toFixed(1)} fps · camera ${camFps} fps${targetTag}${modeTag}${fellBack}`
                     + osdTag + ` · ${w.seconds} s streams` + (w.gap_ms != null ? ` · gap ${w.gap_ms} ms` : '')
                     + (lv.overlay_ms != null ? ` · overlay ${lv.overlay_ms} ms` : '') + ` · ${w.misses || 0} missed`;
    el.classList.add('live');
  } else if (lv.on && lv.state === 'live view' && (lv.rate > 0 || lv.misses)) {
    const shown = lv.rate || 0, cam = lv.camera_rate || 0;
    el.textContent = `${cam.toFixed(1)} fps` + (cam - shown >= 1 ? ` (shown ${shown.toFixed(1)})` : '') + shortTail;
    el.dataset.detail = `live view ${camFps} fps${targetTag}${modeTag}${fellBack}${osdTag}` + (cam - shown >= 1 ? ` · shown ${shown.toFixed(1)}` : '')
                     + (lv.fetch_ms != null ? ` · fetch ${lv.fetch_ms} ms` : '')
                     + (lv.overlay_ms != null ? ` · overlay ${lv.overlay_ms} ms` : '') + ` · ${lv.misses || 0} missed`;
    el.classList.add('live');
  } else {
    el.dataset.detail = '';
  }
  if (el.dataset.detail) el.title = el.dataset.detail + '\n' + el.title;
  el.title += lv.available ? `\nLive view: ${lv.on ? lv.state : 'off'}${lv.note ? ' · ' + lv.note : ''} · frames ${lv.frames || 0}`
    + ` · missed ${lv.misses || 0}${lv.miss_ms ? ' (' + lv.miss_ms + ' ms each, pulled again at once)' : ''}`
    + `\nfps = distinct camera frames per second: each frame the helper decoded, counted once by its own hash of the`
    + ` picture (${lv.distinct || 0} distinct, ${lv.repeats || 0} repeats not counted); shown here ${(lv.rate || 0).toFixed(1)}/s,`
    + ` fetched ${(lv.fetch_rate || 0).toFixed(1)}/s` + (md.available ? `\nLive view mode: ${rb.dataset.state}` : '')
    + `\nfetch = one helper 'frame' request,`
    + ` mean of the last 20${lv.fetch_ms != null ? ' (' + lv.fetch_ms + ' ms)' : ''}; overlay = one OSD snap for the layer on top`
    + `${lv.overlay_ms != null ? ' (' + lv.overlay_ms + ' ms)' : ''}, taken at once after a PC key, dial, set or mode, else every`
    + ` ${lv.osd_every || '?'} s (2 s, doubling to 8 s while it comes back the same)`
    + (lv.render_ms != null ? `\ndrawing ${lv.render_ms} ms per picture${lv.pipeline ? ' on its own thread, so the fetches never wait for it' : ''}`
       + ` · ${lv.dropped || 0} dropped (a newer frame arrived before it was drawn)` : '')
    + (lv.context ? `\nlast frame ${lv.last_id >>> 8}, context ${lv.context}` : '')
    + (lv.osd_note ? `\nOSD overlay: the camera refused the screen read (${lv.osd_note}); frames go on without it, one more try in about ${lv.osd_next} s.` : '')
    + (!m.on ? '\nLive mirror off: live view runs without the OSD overlay and reads no OSD.' : '') : '';
  if (w.available) {
    const last = w.last || {};
    el.title += `\nWatch: ${w.on ? w.state : 'off'}${w.streaming ? ` (this stream ends in about ${w.left} s)` : ''}`
      + ` · ${w.seconds} s streams · ${w.chunks || 0} streams, ${w.frames || 0} pictures shown, ${w.skipped || 0} skipped`
      + ` (a newer frame was already written), ${w.misses || 0} missed in ${w.pulls || 0} pulls`
      + `\nwatch fps = pictures shown here per second; camera fps = distinct pictures the helper decoded per second (the last stream:`
      + ` ${last.fps != null ? last.fps.toFixed(1) : '–'} fps, ${last.unique != null ? last.unique : '–'} distinct, longest gap`
      + ` ${last.max_gap != null ? Math.round(last.max_gap * 1000) + ' ms' : '–'}); gap = the pause between two streams`
      + ` (the helper's command polls, plus an overlay snap when one is due). The overlay is read between streams,`
      + ` not inside them: inside a stream a torn OSD read would stop the helper session.`;
  }
  if (saveStops(lv)) {
    el.textContent = S.savingText || lv.note || 'Saving\u2026';
    el.classList.remove('live', 'fallback');
    el.title = S.savingText || lv.note || '';
  } else if (lv.issue === 'menu') {
    el.textContent = 'Menu open';
    el.classList.remove('live', 'fallback');
    el.title = lv.note || '';
  } else if (lv.issue === 'blocked') {
    el.textContent = 'Blocked screen';
    el.classList.remove('live', 'fallback');
    el.title = lv.note || '';
  } else if (lv.issue) {
    el.textContent = 'Live view paused';
    el.classList.remove('live', 'fallback');
    el.title = lv.note || '';
  }
  S.lvFallback = null;
  if (!lv.issue && lv.on && m.on && lv.osd_note && !S.osdNote) {
    toast(`<b>Live view without the OSD overlay</b> · the camera refused the screen read (${esc(lv.osd_note)}). Frames go on; one more overlay try in about ${lv.osd_next} s.`, 'info', 9000);
  }
  S.osdNote = lv.on && m.on ? lv.osd_note : null;
  if (!lv.issue && lv.on && lv.note && lv.note !== S.lvNote) {
    toast(`<b>Live view refused</b> · ${esc(lv.note)} · the OSD mirror shows the screen; one more try in 5 s or after your next click.`, 'info', 7000);
  }
  S.lvNote = lv.on ? lv.note : null;
}
$('#alertText').addEventListener('click', () => {         // open or clip the banner's full text
  S.alertOpenText = $('#alertBar').classList.toggle('open') ? $('#alertText').textContent : null;
});
$('#alertAct').addEventListener('click', async () => {   // after a helper STOP: a fresh status, then Release
  const s = await send('status');                         // a fresh status opens a new helper session
  if (!s || !s.ok) return;                                // the banner then says why (live mode not on: lever OFF/ON)
  if (!(S.status && S.status.held)) {
    toast('<b>Not held</b> · the camera is already handed back. Press Connect to start again.', 'info', 6000);
    return;
  }
  const r = await send('release');                        // the hand-back from any helper session
  if (r && r.ok) toast('<b>Released</b> · the camera is back in MTP. Press Hold for a new hold; live view starts again.', 'info', 8000);
});
$('#lvToggle').addEventListener('click', async () => {
  const on = !(S.mirror && S.mirror.lv && S.mirror.lv.on);
  try { const r = await api('/api/liveview', { on }); renderMirror(r.mirror); } catch (e) { toast('<b>Live view</b> · could not switch it.'); }
});
async function setLiveMode(body, what) {
  try {
    const r = await api('/api/livemode', body); renderMirror(r.mirror);
    const m = r.mirror.lv.mode || {};
    if (r.note) { toast(`<b>${what}</b> · ${esc(r.note)}`, 'info', 8000); return; }
    if (body.retry) return; // Persistent feedback comes from the helper receipt.
    if (m.picker) {
      toast(`<b>${esc(m.target_label)}</b> · applies from the next live request.`
        + (m.pc_only ? ' The camera\'s rear screen may pause.' : '')
        + (m.experimental ? ' Above 15 fps on both screens is experimental: the camera may fall back to Auto.' : ''), 'info', 8000);
      return;
    }
    toast(`<b>${esc(m.choice)} · target ${esc(m.target_text)}</b> · ` + (m.pending
      ? `this hold stays ${esc(m.hold_text)}; the change applies at the next Hold (Hand back, then Hold, or the next Shoot).`
      : `applies from the first live picture of the next hold.`)
      + (m.pc_only ? ' The camera\'s rear screen may pause.' : '')
      + (m.experimental ? ' Above 15 fps on both screens is experimental.' : ''), 'info', 8000);
  } catch (e) { toast(`<b>${what}</b> · could not change it.`); }
}
$('#lvDisplay').addEventListener('change', e => setLiveMode({ pc_only: e.target.value === 'pc' }, 'Display'));
$('#lvTarget').addEventListener('change', e => setLiveMode({ target: e.target.value || null }, 'Target fps'));
$('#watchToggle').addEventListener('click', async () => {
  const w = (S.mirror && S.mirror.lv && S.mirror.lv.watch) || {};
  const on = !w.on;
  try {
    const r = await api('/api/watch', { on }); renderMirror(r.mirror);
    const wait = S.info && S.info.stream_cancel ? 'A PC button ends the current stream at once, then Watch carries on.' : 'A PC button waits for the current stream to end.';
    if (on) toast(`<b>Watch on</b> · ${r.mirror.lv.watch.seconds} s streams on the shooting screen. ${wait} Camera buttons and PC work together.`, 'info', 7000);
  } catch (e) { toast('<b>Watch</b> · could not switch it.'); }
});
$('#notesToggle').addEventListener('click', async () => {
  const on = !(S.mirror && S.mirror.notes);
  try {
    const r = await api('/api/notes', { on }); renderMirror(r.mirror);
    toast(on ? '<b>Detailed notes on</b> · everything is saved, over 100 MB a minute. Pictures go to %LOCALAPPDATA%\\CameraUSB\\ep7-11\\U5\\twin\\mirror-osd' : '<b>Detailed notes off</b> · only commands, status and errors are saved.', 'info', 4000);
  } catch (e) { toast('<b>Detailed notes</b> · could not switch it.'); }
});
$('#mirrorToggle').addEventListener('click', async () => {
  const on = !(S.mirror ? S.mirror.on : true);
  try { const r = await api('/api/mirror', { on }); renderMirror(r.mirror); } catch (e) { toast('<b>Mirror</b> · could not switch it.'); }
});
function renderFrameMeta(ev, counted = true) {
  if (ev.mirror) renderMirror(ev.mirror);
  $('#mirrorLabel').textContent = ev.label || '';
  $('#mirrorLabel').classList.toggle('show', !!ev.label && !ev.synthetic);
  $('#mirrorNote').textContent = ev.note || '';
  $('#mirrorNote').classList.toggle('show', !!ev.note && !ev.synthetic);
  $('#mirrorSeq').textContent = '#' + ev.seq;
  $('#liveDot').classList.toggle('live', !ev.synthetic && !ev.no_picture);
  $('#liveDot').classList.toggle('lv', !!ev.live);
  const backAfterShot = ev.synthetic && S.status && !S.status.held && S.status.screen === 0x0105 && S.shotKey && !$('#shotBanner').hidden;
  const lv = (S.mirror && S.mirror.lv) || {};
  $('#mirrorState').textContent = lv.issue ? '' : backAfterShot ? 'Handed back after the photo · Hold to continue'
                                 : ev.live && ev.watch ? 'Watch'
                                 : ev.live ? 'Live view'
                                 : lv.on && lv.note ? 'Live view refused'
                                 : lv.watch && lv.watch.on && ev.screen != null && ev.screen !== 0x0108 && !ev.synthetic ? "Camera's own screen · Watch resumes on the shooting screen"
                                 : lv.on && ev.screen != null && ev.screen !== 0x0108 && !ev.synthetic ? 'Screen only (live view runs on the shooting screen)'
                                 : ev.synthetic ? 'Not held'
                                 : ev.no_picture ? 'Screen ID only'
                                                 : 'Screen overlay';
  $('#mirrorState').title = lv.on && lv.note ? lv.note : '';
}

// ---------------------------------------------------------------- the log
let logN = 0;
function logLine(kind, cmd, detail, ms, time) {
  const li = document.createElement('li');
  li.className = kind;
  li.innerHTML = `<span class="t">${(time ? new Date(time * 1000) : new Date()).toLocaleTimeString()}</span><span class="s">${kind === 'ok' ? '✓' : kind === 'bad' ? '✕' : '•'}</span>` +
    `<span class="c">${esc(cmd)}${detail ? `<small>${esc(detail)}</small>` : ''}</span><span class="ms">${ms != null ? Math.round(ms) + ' ms' : ''}</span>`;
  const ul = $('#log');
  ul.prepend(li);
  while (ul.children.length > 160) ul.lastChild.remove();
  $('#logCount').textContent = `${++logN} this session`;
}

// ---------------------------------------------------------------- scripts
function renderScripts() {
  const sel = $('#scriptSel');
  sel.innerHTML = S.scripts.map(s => `<option value="${esc(s.name)}">${esc(s.name)}</option>`).join('');
  pickScript();
}
function pickScript() {
  const s = S.scripts.find(x => x.name === $('#scriptSel').value);
  if (!s) return;
  $('#steps').innerHTML = s.steps.map((line, i) => `<li data-i="${i + 1}"><span class="n">${i + 1}</span><span>${esc(line)}</span><span class="r"></span></li>`).join('');
  const missing = (s.missing || []);
  $('#scriptNote').textContent = s.error ? s.error : missing.length ? `this build lacks: ${missing.join(', ')}` : `${s.steps.length} steps`;
  $('#btnRun').disabled = !!s.error || missing.length > 0;
}
$('#scriptSel').addEventListener('change', pickScript);
$('#btnRun').addEventListener('click', async () => {
  const r = await api('/api/run', { script: $('#scriptSel').value, repeat: +$('#repeat').value || 1 });
  if (!r.ok) toast(`<b>Not started</b> · ${esc(r.reason)}`);
});
function onRun(ev) {
  const steps = [...$('#steps').children];
  if (ev.state === 'start') {
    S.run = { repeat: ev.repeat, n: ev.steps.length };
    if ($('#scriptSel').value !== ev.script) { $('#scriptSel').value = ev.script; pickScript(); }
    $('#tally').innerHTML = Array.from({ length: ev.repeat }, (_, i) => `<span data-i="${i + 1}">${i + 1}</span>`).join('');
    $('#runResult').innerHTML = `Running… <code>${esc(ev.folder)}</code>`;
    $('#runProg').style.width = '0%';
    $('#btnRun').disabled = true;
  } else if (ev.state === 'step') {
    if (ev.index === 1) steps.forEach(li => { li.className = ''; li.querySelector('.r').textContent = ''; });
    steps.forEach(li => li.classList.toggle('now', +li.dataset.i === ev.index));
    document.querySelectorAll('#tally span').forEach(t => t.classList.toggle('now', +t.dataset.i === ev.iteration));
    const li = steps[ev.index - 1], box = $('#steps');
    if (li) {                                      // scroll the step list only, never the page (the camera stays in view)
      const br = box.getBoundingClientRect(), lr = li.getBoundingClientRect();
      if (lr.top < br.top) box.scrollTop -= br.top - lr.top;
      else if (lr.bottom > br.bottom) box.scrollTop += lr.bottom - br.bottom;
    }
  } else if (ev.state === 'stepdone') {
    const li = steps[ev.index - 1];
    if (li) { li.classList.remove('now'); li.classList.add(ev.ok ? 'ok' : 'bad'); li.querySelector('.r').textContent = ev.result + (ev.ok ? '' : ' · ' + (ev.detail || '')); }
    if (S.run) $('#runProg').style.width = `${(((ev.iteration - 1) * S.run.n + ev.index) / (S.run.repeat * S.run.n)) * 100}%`;
  } else if (ev.state === 'iteration') {
    const t = document.querySelector(`#tally span[data-i="${ev.iteration}"]`);
    if (t) t.className = ev.ok ? 'pass' : 'fail';
  } else if (ev.state === 'end') {
    const ok = !ev.stopped && ev.passed === ev.ran;
    $('#runProg').style.width = '100%';
    $('#runResult').innerHTML = `<b class="${ok ? 'pass' : 'fail'}">${ev.stopped ? 'STOPPED · ' + esc(ev.stopped) : `${ev.passed}/${ev.ran} passed`}</b>` +
      `${ev.notes && ev.notes.length ? ` · ${ev.notes.length} notes` : ''}<br><code>${esc(ev.folder || '')}\\report.html</code>`;
    document.querySelectorAll('#tally span').forEach(t => t.classList.remove('now'));
    pickScript();
    api('/api/state').then(renderSnapshot);
  }
}

// ---------------------------------------------------------------- buttons and keyboard
async function hold() {                              // connect, then read mode, aperture, shutter and ISO
  const r = await send('connect');
  if (r.ok && Object.keys(S.controls.exposure || {}).length)
    for (const sid of ['24', '3', '4', '6']) { const g = await send('get', [sid]); if (!g.ok) break; }
}
async function getPhotos() {
  const r = await send('get_photos');
  if (r.extra && r.extra.shot) renderShot(r.extra.shot);
}
$('#btnHold').addEventListener('click', hold);
$('#ctaHold').addEventListener('click', hold);
$('#btnShot').addEventListener('click', () => shoot(null));
$('#btnGetPhotos').addEventListener('click', getPhotos);
$('#cardGetPhotos').addEventListener('click', getPhotos);
$('#btnLeave').addEventListener('click', () => {
  const hb = (S.controls && S.controls.handback) || '';
  if (hb) { toast(`<b>Hand back</b> · ${esc(hb)} Nothing was sent.`, 'info', 5000); return; }
  if (S.newPhotos > 0) {
    $('#handbackPromptText').textContent = `${S.newPhotos} new photo${S.newPhotos === 1 ? '' : 's'} waiting on the camera. Copy them before handing back?`;
    $('#hbCopy').textContent = `Copy ${S.newPhotos} photo${S.newPhotos === 1 ? '' : 's'} & hand back`;
    $('#handbackPrompt').hidden = false;
    return;
  }
  send('handback');
});
$('#hbCopy').addEventListener('click', async () => {
  $('#handbackPrompt').hidden = true;
  const r = await send('handback_copy');
  if (r.extra && r.extra.shot) renderShot(r.extra.shot);
});
$('#hbSkip').addEventListener('click', () => {
  $('#handbackPrompt').hidden = true;
  send('handback');
});
$('#hbCancel').addEventListener('click', () => { $('#handbackPrompt').hidden = true; });
$('#btnRecover').addEventListener('click', async () => {
  const r = await send('recover');
  const k = r && r.extra && r.extra.kept;
  if (k) {
    toast(`<b>Recovered · camera photo kept</b> · ${esc((k.names || []).join(', ') || 'it')} stays on the card.`, 'info', 8000);
  }
});

$('#btnStatus').addEventListener('click', () => send('status'));
$('#btnReadSettings').addEventListener('click', () => send('read_settings'));
$('#btnSnap').addEventListener('click', async () => {
  const r = await api('/api/snap', {});
  toast(r.ok ? `<b>Saved</b> · ${esc(r.path)}` : '<b>No picture yet</b>', 'info', 4000);
});

const KEYMAP = { ArrowUp: 'UP', ArrowDown: 'DOWN', ArrowLeft: 'LEFT', ArrowRight: 'RIGHT', Enter: 'OK',
                 m: 'MENU', i: 'INFO', a: 'AEL', f: 'FN' };

document.addEventListener('keyup', ev => { if (ev.key.toLowerCase() === 'h') halfUp(); });
document.addEventListener('keydown', ev => {
  if (ev.target.closest('input, select, textarea') || ev.ctrlKey || ev.metaKey || ev.altKey) return;
  if (ev.key.toLowerCase() === 'h') { ev.preventDefault(); if (!ev.repeat) halfDown(); return; }
  const k = KEYMAP[ev.key] || KEYMAP[ev.key.toLowerCase()];
  if (k) { ev.preventDefault(); if (!ev.repeat) send('key', [k], ctlEls[k]); return; }
  if (ev.key === ' ' && ev.target === document.body) { ev.preventDefault(); return; }
  const d = { '[': ['front', -1], ']': ['front', 1], ',': ['rear', -1], '.': ['rear', 1] }[ev.key];
  if (d) { ev.preventDefault(); dials[d[0]].step(d[1]); }
});

// ---------------------------------------------------------------- start
async function start() {
  try {
    const st = await api('/api/state');
    S.screens = st.screens;
    renderSnapshot(st);
    if (st.shot_stage) renderShotStage(st.shot_stage);
    if (st.copy_progress) renderCopyProgress(st.copy_progress);
    if (st.frame && st.frame.seq) { loadFrame(st.frame.seq); renderFrameMeta(st.frame, false); }
    renderMirror(st.mirror);
    const quiet = h => (h.cmd === 'status' || h.cmd === 'screen_id') && h.ok;   // the same filter as the live log
    for (const h of (st.history || []).filter(h => !quiet(h)).slice(-12))
      logLine(h.ok ? 'ok' : 'bad', `${h.cmd} ${(h.args || []).join(' ')}`, h.ok ? (h.screen_label || '') : h.reason, h.ms, h.time);
    S.scripts = await api('/api/scripts');
    renderScripts();
  } catch (e) {
    $('#linkLabel').textContent = 'The engine is not running. Start the Twin with PC/run.py.';
  }
  const es = new EventSource('/api/events');
  es.onmessage = m => {
    const ev = JSON.parse(m.data);
    if (ev.type === 'hello') {
      S.screens = ev.state.screens; renderSnapshot(ev.state);
      if (ev.state.shot_stage) renderShotStage(ev.state.shot_stage);
      if (ev.state.copy_progress) renderCopyProgress(ev.state.copy_progress);
      if (ev.state.shot && Date.now() / 1000 - ev.state.shot.time < 300) renderShot(ev.state.shot);
    }
    else if (ev.type === 'status' || ev.type === 'settings') renderSnapshot(ev.snapshot);
    else if (ev.type === 'copy_progress') renderCopyProgress(ev.progress);
    else if (ev.type === 'mirror') renderMirror(ev.mirror);
    else if (ev.type === 'frame') { renderFrameMeta(ev); loadFrame(ev.seq); }
    else if (ev.type === 'shot_stage') renderShotStage(ev.stage);
    else if (ev.type === 'reply') {
      const r = ev.reply;
      if ((r.cmd !== 'status' && r.cmd !== 'screen_id') || !r.ok) logLine(r.ok ? 'ok' : 'bad', `${r.cmd} ${(r.args || []).join(' ')}`,
        r.ok ? (r.screen_label || (r.value != null && typeof r.value !== 'object' && r.cmd !== 'key' ? String(r.value) : '')) : r.reason, r.ms, r.time);
    } else if (ev.type === 'note') logLine('note', ev.text, '', null);
    else if (ev.type === 'run') onRun(ev);
    else if (ev.type === 'shot') renderShot(ev.shot);
  };
  es.onerror = () => { $('#linkLabel').textContent = 'Lost the engine; reconnecting…'; };
  es.onopen = () => { if (S.info) renderInfo(S.info); };
}
start();
