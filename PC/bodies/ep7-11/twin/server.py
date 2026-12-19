"""The twin's local server: twin.html talks to the one engine that owns the camera link.

Binds to 127.0.0.1 only. Commands run one at a time, in order, on one worker thread. The live mirror
(mirror.py) follows the camera's own screen while the PC holds it and nothing else is running: a new
frame whenever the camera's screen changes, through the same helper session; it pauses while a PC
command or a script runs, and the page can switch it off. When the last page closes, every key the PC
holds is released. POSTs need the X-Twin header, so other web pages cannot drive it.
"""
from __future__ import annotations

import io
import json
import os
import mimetypes
import queue
import sys
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import script as S
from pc import notes

RECOVER96_TIP = ('The camera saved a photo from its own shutter during a dry hold. Recover keeps that photo, hands '
                 'the camera back and names the file. Hand back stays refused until then.')
from mirror import SCRIPT_RUNS, LiveMirror
from twin_common import (EXPOSURE, EXPOSURE_NAMES, KEYS, MODE_NAMES, MODE_OFF, MODES_DIAL,
                         PAGES, REFUSED, SCREENS, SIDS, cursor_text, cursor_unknown, dials_permitted,
                         exposure_choices, is_blocked, permitted, S1_TAP_ONLY, why_not)

HERE = Path(__file__).resolve().parent
CS_JS = HERE / 'web' / 'js07.js'
STATIC = {'/': HERE / 'twin.html', '/twin.html': HERE / 'twin.html'}
COMMANDS = ('status', 'connect', 'enter', 'shot', 'shoot', 'handback', 'handback_copy', 'leave',
            'get_photos', 'session', 'photos', 'release', 'recover', 'stop', 'key', 'down', 'up',
            'dial', 'get', 'set', 'mode', 'release_all', 'read_settings')

NEEDS = dict(key=1, down=1, up=1, dial=2, get=1, set=2, mode=1)         # arguments a command can't do without


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):     # a browser closing a connection is normal
        if not isinstance(sys.exc_info()[1], ConnectionError):
            super().handle_error(request, client_address)


class Hub:
    def __init__(self, engine, runs, watch_seconds=None):
        self.e, self.runs = engine, Path(runs)
        self.clients = []
        self.clients_lock = threading.Lock()
        self.frame_seq, self.frame_jpg, self.frame_png, self.frame_meta = 0, None, None, {}
        self.frame_lock = threading.Lock()
        self.cmdq = queue.Queue()
        self.run_state = None
        self.mirror_kick = threading.Event()
        self.user_busy, self.busy_lock = 0, threading.Lock()
        self.live = LiveMirror(engine, publish=self.publish_frame, busy=self.mirror_busy, pipeline=True,
                               log_path=self.runs / 'mirror-logs' / ('%s-mirror.log' % datetime.now().strftime('%Y-%m-%d')))
        if watch_seconds:
            self.live.watch_seconds = max(1, min(self.live.WATCH_MAX, int(watch_seconds)))
        if getattr(engine, 'watch_default', False) and engine.has('stream'):
            self.live.set_watch(True)               # Watch on from the start, with the two-way mirror
        self._card_key = None
        self._mirror_sent = None
        self.last_shot = None                       # latest copied-photo banner (from Get photos or fast shot)
        self.shot_stage = 'idle'                    # 'idle' | 'shooting' | 'saving' | 'live'
        self.copy_progress = None                   # dict(done, total, name, bytes, active) while copying photos
        self._thumb = (None, None)                  # (local path + mtime, thumbnail JPEG bytes)
        engine.on(self.on_engine)
        threading.Thread(target=self.worker, name='cmd-worker', daemon=True).start()
        threading.Thread(target=self.mirror, name='mirror', daemon=True).start()

    # -- events to every page
    def broadcast(self, ev):
        data = json.dumps(ev, default=str)
        with self.clients_lock:
            for q in list(self.clients):
                q.put(data)

    def on_engine(self, kind, data):
        if kind in ('status', 'settings') and data.get('snapshot'):
            data = dict(data, snapshot=self.live_snapshot(data['snapshot']))
        self.broadcast(dict(type=kind, **data))
        if kind in ('status', 'reply'):
            self.live.kick(((data.get('reply') or {}).get('cmd') if kind == 'reply' else 'status') or None)
            self.mirror_kick.set()

    def set_shot_stage(self, stage):
        if self.shot_stage == stage:
            return
        self.shot_stage = stage
        self.broadcast(dict(type='shot_stage', stage=stage))

    def state(self):
        snap = self.e.snapshot()
        snap.update(frame=dict(seq=self.frame_seq, **self.frame_meta), mirror=self.live.info(),
                    run=self.run_state, controls=self.controls(snap), shot=self.last_shot,
                    shot_stage=self.shot_stage,
                    screens={'%04X' % k: dict(name=v[0], kind=v[1], source=v[2]) for k, v in SCREENS.items()},
                    pages={str(k): v for k, v in PAGES.items()},
                    history=list(self.e.history)[-40:])
        return snap

    def live_snapshot(self, snap=None):
        snap = dict(snap or self.e.snapshot())
        snap['controls'] = self.controls(snap)
        return snap

    def controls(self, snap):
        """What the page may offer right now: the keys allowed on this screen and menu row, and the exposure tables."""
        st = snap.get('status') or {}
        held = bool(st.get('held'))
        saving = bool(snap.get('saving'))
        screen, page = snap.get('screen'), snap.get('page')
        cursor = snap.get('cursor') if snap.get('cursor') is not None else page
        now, why = {}, {}
        for k in KEYS:
            ok = held and not saving and screen is not None and not is_blocked(screen) and permitted(screen, cursor, k)
            now[k] = ok
            if not ok:
                if saving:
                    why[k] = 'Saving in progress; wait for saving to finish.'
                elif held and screen is not None and is_blocked(screen):
                    why[k] = 'Blocked screen open on the camera; PC keys wait until it closes.'
                else:
                    why[k] = why_not(screen if held else 0x0105, page, k)
                if k == 'PLAY':
                    why[k] = 'USB PLAY is disabled in this version.'
                if why[k] == cursor_text():
                    why[k] = self.e._cursor_text()           # with the camera's reason
        danger = snap.get('menu_danger')
        if danger and held and screen == 0x1102:
            for k in ('OK', 'RIGHT'):
                if k in now:
                    now[k] = False
                    why[k] = ('%s is on the menu danger list (%s): %s The PC never presses OK or RIGHT on that row.'
                              % (danger['label'], danger['category'] or 'blocked', danger['reason']))
        sids = {str(k): dict(name=v) for k, v in SIDS.items()}
        ready = held and not saving and screen == 0x0108
        if not held:
            handback = None
        elif saving:
            handback = 'Saving in progress; wait for saving to finish.'
        else:
            handback = ('Blocked screen open on the camera; close it first.'
                        if screen is not None and is_blocked(screen) else '')
        why_mode = {m: MODE_OFF for m in MODES_DIAL}
        exposure = ({str(sid): dict(name=EXPOSURE_NAMES[sid], choices=exposure_choices(sid)) for sid in EXPOSURE})
        recover96 = held and ((snap.get('alert') or {}).get('kind') == 'recover96'
                              or 'gate 96,' in (st.get('fault') or ''))
        return dict(keys={k: v[1] for k, v in KEYS.items()}, refused=REFUSED, modes=[], why_mode=why_mode,
                    protocol=2, liveview=self.e.has('frame'),
                    recover96=bool(recover96), recover96_text=RECOVER96_TIP if recover96 else '',
                    cursor_unknown=bool(held and cursor_unknown(screen, cursor)),
                    s1_tap_only=S1_TAP_ONLY if held and screen == 0x1102 else '',
                    handback=handback,
                    now=now, why=why, dials=held and not saving and screen is not None and not is_blocked(screen) and dials_permitted(screen),
                    settings_ok=ready, mode_ok=False, exposure=exposure,
                    mode_off=MODE_OFF,
                    exposure_ok=ready and bool(exposure), sids=sids,
                    mode_names={str(k): v for k, v in MODE_NAMES.items()})

    # -- commands, in order
    def worker(self):
        while True:
            cmd, args, box, done = self.cmdq.get()
            try:
                box['reply'] = self.execute(cmd, args)
            except Exception as exc:
                box['reply'] = dict(ok=False, cmd=cmd, reason='%s: %s' % (type(exc).__name__, exc))
            done.set()

    def submit(self, cmd, args, timeout=420):
        box, done = {}, threading.Event()
        with self.busy_lock:
            self.user_busy += 1                     # the live mirror waits while a PC command is queued or running
        until = self.live.watch_until
        if until is not None and self.cancel_watch():
            pass                                    # the stream ends after its current pull; this command goes next
        elif until is not None and cmd not in ('status',):
            self.broadcast(dict(type='note', text='Watch: %s waits for the current %d s stream to end (about %.1f s '
                                'left; the helper has no early end), then it is sent and watch carries on.'
                                % (cmd, self.live.watch_seconds, max(0.0, until - time.monotonic()))))
        try:
            self.cmdq.put((cmd, args, box, done))
            done.wait(timeout)
        finally:
            with self.busy_lock:
                self.user_busy -= 1
                idle = self.user_busy == 0
            if idle:
                self.mirror_kick.set()
        return box.get('reply', dict(ok=False, cmd=cmd, reason='timed out waiting for the camera'))

    def cancel_watch(self):
        """A PC command or script while a Watch chunk streams: ask that chunk to end (the helper's stream cancel).
        -> True when asked, False on a helper without it (the command then waits for the chunk's end)."""
        if self.live.watch_until is None or not getattr(getattr(self, 'e', None), 'stream_cancel_ok', False):
            return False
        threading.Thread(target=self._cancel_watch, args=(self.live.watch_serial,), name='watch-cancel',
                         daemon=True).start()
        return True

    def _cancel_watch(self, serial):
        """Ask the running Watch stream (chunk number `serial`) to end. A cancel that lands before the stream has
        named itself finds nothing, so ask again every 0.1 s until that chunk returns (3 s at most). Never touches a
        later chunk."""
        m = self.live
        t0 = time.monotonic()
        if m.cancel_asked is None:
            m.cancel_asked = t0
        while m.watch_until is not None and m.watch_serial == serial and time.monotonic() - t0 < 3.0:
            out = self.e.cancel_stream()
            if out is None or out[0] != 0:
                break
            time.sleep(0.1)

    def mirror_busy(self):
        if self.user_busy:
            return 'a PC command is running'
        if self.run_state and self.run_state.get('state') not in ('end', None):
            return SCRIPT_RUNS
        return None

    def execute(self, cmd, args):
        e = self.e
        if self.run_state and self.run_state.get('state') not in ('end', None) and cmd not in ('status', 'release_all'):
            return dict(ok=False, refused=True, cmd=cmd, reason='A script is running; wait for it to finish.')
        if cmd == 'release_all':
            rs = e.release_all()
            return dict(ok=all(r.ok for r in rs), cmd=cmd, released=[r.args[0] for r in rs])
        if cmd == 'read_settings':                  # every readable SID, one get each (raw values)
            last = None
            for sid in SIDS:
                last = e.get(sid)
                if not last.ok:
                    return last.to_dict()
            return dict(ok=True, cmd=cmd, reason='', values=e.settings)
        if cmd == 'shot':
            return self.shot()
        if cmd == 'get_photos':
            return self.get_photos()
        if cmd == 'handback_copy':
            return self.handback(copy_photos=True)
        if cmd in ('handback', 'leave'):
            return self.handback(copy_photos=False)
        if cmd == 'session':
            return e.session_poll(args[0] if args else 'poll').to_dict()
        fn = getattr(e, cmd)
        if cmd == 'key':
            r = fn(args[0], int(args[1]) if len(args) > 1 else 100)
        elif cmd == 'dial':
            r = fn(args[0], int(args[1]))
        else:
            r = fn(*args)
        return r.to_dict()

    def _on_copy_progress(self, progress):
        self.copy_progress = dict(progress) if progress else None
        self.broadcast(dict(type='copy_progress', progress=self.copy_progress))
        self.broadcast(dict(type='settings', snapshot=self.live_snapshot()))

    def _build_shot_card(self, g, *, verifying=False, shot_time=None, handed_back_text=None):
        files = g.get('files') or []
        last = files[-1] if files else {}
        name = (last.get('path') or '').rsplit('/', 1)[-1]
        sha = last.get('sha256') or last.get('usb_sha256') or ''
        return dict(time=shot_time or time.time(), name=name,
                    names=[(f.get('path') or '').rsplit('/', 1)[-1] for f in files],
                    ok=bool(g.get('ok', True)), verifying=bool(verifying), grade=g,
                    thumb='/api/photo.jpg?sha=%s' % sha[:16],
                    photos_folder=g.get('photos_folder'), photos_note=g.get('photos_note'),
                    handed_back=handed_back_text if handed_back_text is not None else (
                        'Copied and verified over USB. Connected and back to live view.'))

    def shot(self):
        """Protocol 2 single-press shot: connects if idle, sends ONE op-3 press (never repeated),
        stays connected and returns straight to live view; photo count updates via selector 16."""
        e = self.e
        self.set_shot_stage('shooting')
        try:
            r = e.shot(on_stage=self.set_shot_stage, wait=False)
        except Exception:
            self.set_shot_stage('idle')
            raise
        d = r.to_dict()
        self.live.t_session = 0.0
        self.mirror_kick.set()
        self.broadcast(dict(type='settings', snapshot=self.live_snapshot()))
        if not r.ok:
            self.set_shot_stage('idle')
        return d

    def get_photos(self):
        """Hand back -> copy all queued photos with progress & size+decode verify -> reconnect automatically."""
        e = self.e
        r = e.get_photos(on_progress=self._on_copy_progress)
        self.copy_progress = None
        self.broadcast(dict(type='copy_progress', progress=None))
        d = r.to_dict()
        g = r.extra.get('jpeg')
        if r.ok and g and g.get('files'):
            card = self._build_shot_card(
                g,
                handed_back_text='Copied %d photo%s and reconnected to live view.' % (
                    len(g['files']), '' if len(g['files']) == 1 else 's'),
            )
            self.last_shot = card
            d.setdefault('extra', {})['shot'] = card
            self.broadcast(dict(type='shot', shot=card))
        self.live.t_session = 0.0
        self.mirror_kick.set()
        self.broadcast(dict(type='settings', snapshot=self.live_snapshot()))
        return d

    def handback(self, copy_photos=False):
        """Hand the camera back to ordinary camera use (optionally copying queued photos first)."""
        e = self.e
        if copy_photos:
            self._on_copy_progress(dict(done=0, total=max(1, e.new_photos), name='', bytes=0, active=True))
        try:
            r = e.handback(copy_photos=copy_photos)
        finally:
            if copy_photos:
                self.copy_progress = None
                self.broadcast(dict(type='copy_progress', progress=None))
        d = r.to_dict()
        g = r.extra.get('jpeg')
        if r.ok and copy_photos and g and g.get('files'):
            card = self._build_shot_card(
                g,
                handed_back_text='Copied %d photo%s and handed the camera back.' % (
                    len(g['files']), '' if len(g['files']) == 1 else 's'),
            )
            self.last_shot = card
            d.setdefault('extra', {})['shot'] = card
            self.broadcast(dict(type='shot', shot=card))
        if r.ok:
            self.live._reset_hold()
            self._card_key = None
            self.status_card()
        self.mirror_kick.set()
        self.broadcast(dict(type='settings', snapshot=self.live_snapshot()))
        return d

    def thumbnail(self):
        """A small JPEG of the newest copied photo in the helper's run folder."""
        g = self.e.last_jpeg or {}
        files = g.get('files') or []
        if not files:
            return None
        p = Path(files[-1].get('local') or '')
        if not p.is_file():
            return None
        key = (str(p), p.stat().st_mtime, p.stat().st_size)
        if self._thumb[0] == key:
            return self._thumb[1]
        from PIL import Image
        with Image.open(p) as im:
            im.draft('RGB', (640, 480))             # JPEG: decode at a reduced scale, fast for a 9 MB file
            im = im.convert('RGB')
            im.thumbnail((640, 480))
            out = io.BytesIO()
            im.save(out, 'JPEG', quality=85)
        self._thumb = (key, out.getvalue())
        return self._thumb[1]

    # -- the screen mirror
    def publish_frame(self, img, meta, synthetic=False):
        jpg = io.BytesIO()
        img.save(jpg, 'JPEG', quality=88)

        key = (meta.get('screen'), meta.get('page'), None if synthetic else self.e.last_cursor)
        with self.frame_lock:
            moved = key != getattr(self, '_frame_key', None)
            self._frame_key = key
            self.frame_seq += 1
            self.frame_jpg, self.frame_img = jpg.getvalue(), img
            self.frame_meta = dict(meta, synthetic=synthetic)
            seq, fmeta = self.frame_seq, self.frame_meta    # live view publishes from its own render thread
        self.broadcast(dict(type='frame', seq=seq, mirror=self.live.info(), **fmeta))
        if moved and not synthetic:                 # the camera's own buttons moved the screen: page, keys, alerts
            self.broadcast(dict(type='settings', snapshot=self.live_snapshot()))

    def status_card(self):
        """Not held (or no screen read on this build): the status card, redrawn when the status changes."""
        st = self.e.last_status
        key = (st.held, st.phase, st.screen, st.fault) if st else None
        if key == self._card_key and self.frame_seq:
            return
        self._card_key = key
        s = self.e.snap(record=False)               # not held: a drawn status card, nothing is sent
        self.publish_frame(s['image'], dict(screen=s.get('screen'), page=s.get('page'), known=True),
                           synthetic=bool(s.get('synthetic')))

    def mirror(self):
        """The live mirror loop (mirror.py LiveMirror.step), plus the status card while nothing is held."""
        while True:
            try:
                out = self.live.step()
                if out == 'wait':
                    if self.live.state in ('not held', 'this build has no screen read'):
                        self.status_card()
                    self.mirror_kick.wait(1.0)
                    self.mirror_kick.clear()
                elif out in ('skip', 'lost', 'stopped'):
                    time.sleep(0.2)
                else:
                    self._card_key = None
            except Exception as exc:                   # keep mirroring; say what happened
                self.broadcast(dict(type='note', text='mirror: %s' % exc))
                time.sleep(1.0)
            info = self.live.info()
            sent = (info['on'], info['state'], info['paused'], info['rate'], info['snap_ms'], info['note'],
                    info['lv']['on'], info['lv']['state'], info['lv']['rate'], info['lv']['note'], info['lv']['misses'],
                    info['lv']['mode'].get('retry_note'), info['lv']['issue'],
                    info['lv']['watch']['on'], info['lv']['watch']['state'], info['lv']['watch']['chunks'],
                    self.e.new_photos, self.e.saving_text, self.live.menu_open, self.live.saving_active)
            if sent != self._mirror_sent:
                self._mirror_sent = sent
                self.broadcast(dict(type='mirror', mirror=info))

    def save_snap(self):
        with self.frame_lock:
            img = getattr(self, 'frame_img', None)
        if img is None:
            return None
        folder = self.runs / 'snaps'
        folder.mkdir(parents=True, exist_ok=True)
        p = folder / ('%s-%s.png' % (datetime.now().strftime('%Y-%m-%d_%H%M%S'), self.e.b.kind))
        img.save(p)
        return str(p)

    # -- scripts
    def scripts(self):
        out = []
        for p in sorted((HERE / 'scripts').glob('*.ep7')):
            text = p.read_text(encoding='utf-8')
            try:
                steps = S.parse(text, p.name)
                out.append(dict(name=p.name, steps=[s.raw for s in steps],
                                missing=S.missing_caps(steps, self.e.caps)))
            except S.ScriptError as exc:
                out.append(dict(name=p.name, steps=[], error=str(exc)))
        return out

    def start_run(self, name, repeat):
        if self.run_state and self.run_state.get('state') not in ('end', None):
            return dict(ok=False, reason='A script is already running.')
        p = HERE / 'scripts' / Path(name).name
        try:
            steps = S.parse(p.read_text(encoding='utf-8'), p.name)
        except (OSError, S.ScriptError) as exc:
            return dict(ok=False, reason=str(exc))

        def on_event(kind, data):
            if kind == 'run':
                self.run_state = dict(data)
                self.e.busy_reason = None if data.get('state') == 'end' else 'script %s' % p.name
            self.broadcast(dict(type=kind, **data))

        def go():
            runner = S.Runner(self.e, steps, p.name, self.runs, p.parent / 'refs', repeat=repeat, on_event=on_event)
            try:
                runner.run()
            except Exception as exc:
                on_event('run', dict(state='end', stopped='runner error: %s' % exc, passed=0, ran=0, tally={}))

        self.run_state = dict(state='start', script=p.name)
        self.cancel_watch()                         # the mirror waits from here; a running Watch chunk ends early
        threading.Thread(target=go, name='script-run', daemon=True).start()
        return dict(ok=True)


def make_handler(hub, port):
    allowed_origins = {'http://127.0.0.1:%d' % port, 'http://localhost:%d' % port}

    class H(BaseHTTPRequestHandler):
        server_version = 'ep7twin'

        def log_message(self, fmt, *args):
            pass

        def send(self, code, body, ctype='application/json', extra=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, default=str).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlparse(self.path).path
            if path in STATIC:
                return self.send(200, STATIC[path].read_bytes(), 'text/html; charset=utf-8')
            if path.startswith('/web/'):
                f = (HERE / 'web' / Path(path[5:]).name)
                if f.is_file():
                    ctype = mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
                    if ctype.startswith('text/') or ctype.endswith('javascript'):
                        ctype += '; charset=utf-8'
                    return self.send(200, f.read_bytes(), ctype)
                return self.send(404, dict(error='not found'))
            if path == '/cs/js07.js':
                return self.send(200, CS_JS.read_bytes(), 'text/javascript; charset=utf-8')
            if path == '/api/state':
                return self.send(200, hub.state())
            if path == '/api/scripts':
                return self.send(200, hub.scripts())
            if path == '/api/frame.jpg':
                with hub.frame_lock:
                    data = hub.frame_jpg
                if data is None:
                    return self.send(404, dict(error='no frame yet'))
                return self.send(200, data, 'image/jpeg')
            if path == '/api/photo.jpg':
                data = hub.thumbnail()
                if data is None:
                    return self.send(404, dict(error='no photo yet'))
                return self.send(200, data, 'image/jpeg')
            if path == '/api/events':
                return self.events()
            return self.send(404, dict(error='not found'))

        def events(self):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'keep-alive')
            self.end_headers()
            q = queue.Queue()
            with hub.clients_lock:
                hub.clients.append(q)
            try:
                self.wfile.write(('data: %s\n\n' % json.dumps(dict(type='hello', state=hub.state()), default=str)).encode())
                self.wfile.flush()
                while True:
                    try:
                        data = q.get(timeout=15)
                        self.wfile.write(('data: %s\n\n' % data).encode())
                    except queue.Empty:
                        self.wfile.write(b': keepalive\n\n')
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass
            finally:
                with hub.clients_lock:
                    hub.clients.remove(q)
                    last = not hub.clients
                if last and hub.e.keys_down:
                    threading.Thread(target=hub.e.release_all, daemon=True).start()

        def do_POST(self):
            origin = self.headers.get('Origin')
            if self.headers.get('X-Twin') != '1' or (origin and origin not in allowed_origins):
                return self.send(403, dict(error='forbidden'))
            n = int(self.headers.get('Content-Length') or 0)
            try:
                body = json.loads(self.rfile.read(n) or b'{}')
            except ValueError:
                return self.send(400, dict(error='bad json'))
            path = urlparse(self.path).path
            if path == '/api/cmd':
                cmd = str(body.get('cmd', ''))
                if cmd not in COMMANDS:
                    return self.send(400, dict(ok=False, reason='unknown command %r' % cmd))
                args = [a for a in body.get('args', [])][:3]
                if cmd in NEEDS and len(args) < NEEDS[cmd]:
                    return self.send(400, dict(ok=False, reason='%s needs %d argument%s' % (cmd, NEEDS[cmd], 's' * (NEEDS[cmd] > 1))))
                reply = hub.submit(cmd, args)
                return self.send(200, dict(reply=reply, state=hub.live_snapshot()))
            if path == '/api/run':
                return self.send(200, hub.start_run(body.get('script', ''), max(1, min(100, int(body.get('repeat', 1))))))
            if path == '/api/open-photos':             # only ever the folder the last copy went to
                folder = (hub.last_shot or {}).get('photos_folder')
                ok = bool(folder and Path(folder).is_dir())
                if ok:
                    os.startfile(folder)
                return self.send(200, dict(ok=ok))
            if path == '/api/snap':
                p = hub.save_snap()
                return self.send(200, dict(ok=bool(p), path=p))
            if path == '/api/liveview':
                hub.live.set_lv(bool(body.get('on', True)))
                hub.mirror_kick.set()
                info = hub.live.info()
                hub.broadcast(dict(type='mirror', mirror=info))
                return self.send(200, dict(ok=True, mirror=info))
            if path == '/api/livemode':                 # Display (both screens / PC only) and target fps
                note = None
                if 'pc_only' in body:
                    hub.e.set_lv_pc_only(bool(body.get('pc_only')))
                if 'target' in body:
                    _, note = hub.e.set_lv_target(body.get('target'))
                if body.get('retry') and note is None:
                    if hub.live.lv_stuck or hub.live.rel_pause is not None or not hub.live.lv_on:
                        note = 'Live view unavailable. Nothing sent.'
                    else:
                        hub.e.lv_retry_now()
                info = hub.live.info()
                hub.broadcast(dict(type='mirror', mirror=info))
                return self.send(200, dict(ok=note is None, note=note, mirror=info))
            if path == '/api/watch':
                if not body.get('on', True):
                    hub.cancel_watch()              # Watch off: the running chunk ends after its current pull
                hub.live.set_watch(bool(body.get('on', True)), body.get('seconds'))
                hub.mirror_kick.set()
                info = hub.live.info()
                hub.broadcast(dict(type='mirror', mirror=info))
                return self.send(200, dict(ok=True, mirror=info))
            if path == '/api/notes':                    # detailed notes: keep every picture and screen read, or not
                notes.switch(bool(body.get('on', False)))
                info = hub.live.info()
                hub.broadcast(dict(type='mirror', mirror=info))
                return self.send(200, dict(ok=True, mirror=info))
            if path == '/api/mirror':
                hub.live.set_on(bool(body.get('on', True)))
                hub.mirror_kick.set()
                return self.send(200, dict(ok=True, mirror=hub.live.info()))
            return self.send(404, dict(error='not found'))

    return H


def serve(engine, port=8790, open_browser=False, runs=None, watch_seconds=None):
    from engine import load_config
    hub = Hub(engine, runs or load_config()["runs"], watch_seconds=watch_seconds)
    if engine.b.cheap_status:
        engine.status()
    httpd = Server(('127.0.0.1', port), make_handler(hub, port))
    httpd.daemon_threads = True
    url = 'http://127.0.0.1:%d/' % port
    print('om-usb on %s (%s). Ctrl-C to stop.' % (url, engine.b.label), flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        engine.close()
        httpd.server_close()
    return hub
