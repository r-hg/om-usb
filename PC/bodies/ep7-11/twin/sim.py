"""The release's own live helper (ep7live1.py), run in-process over mockcam.MockCamera. Mock only.

The helper's Session talks to a pipe object with .folder and .request(line). Here that pipe is the mock
camera instead of live1-wpd.exe, so every status text, refusal, gate number, jpeg.json and snap the twin
sees on the mock comes from the real helper code, unchanged. What a real process gives the helper (one
service per run folder, the 240 s idle end, which commands may start a session, the 'Run folder' line,
REFUSED = exit 1, STOP = exit 2, ended.json / first-fault.json) is copied here from ep7live1.client() and
serve_owned(), because those need a real exe and a second process.

The helper's snapshot and wait_change do `import ep7twin`. That name is this folder's CLI, so the helper
module gets its own import hook that hands it the release's screen client (pc/ep7twin.py) instead.
Nothing here opens a USB device: the screen client's WPD class is never used.
"""
from __future__ import annotations

import builtins
import importlib.util
import io
import os
import re
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from engine import (hand_off, LinkLost, live_fast, live_picker, LiveBackend, Refused, snap_refusal, stream_ask,
                    stream_cancel, stream_screen_end)

RUN_LINE = re.compile(r'(?m)^Run folder (.+)$')


def load_module(path, name, builtins_dict=None):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    if builtins_dict is not None:
        mod.__builtins__ = builtins_dict          # read by exec before any helper code runs
    spec.loader.exec_module(mod)
    return mod


class FastTime:
    """The helper's clock for tests: sleeps advance a virtual offset instead of waiting."""

    def __init__(self):
        self.offset = 0.0

    def sleep(self, seconds):
        self.offset += max(0.0, seconds)

    def monotonic(self):
        return time.monotonic() + self.offset

    def __getattr__(self, name):
        return getattr(time, name)


class SimPipe:
    """Stands in for ep7live1.Pipe: the same raw.log, the same request/reply lines."""

    def __init__(self, cam, folder):
        self.cam, self.folder = cam, folder
        self.raw = folder / 'raw.log'                        # opened per request, so no handle stays open
        self.raw.touch()
        self.quiet = False

    def request(self, line):
        out = self.cam.request(line, self.folder)
        if not self.quiet:
            lines = [datetime.now().isoformat() + ' > ' + line]
            for text in out:
                lines.append('%s... (%d characters)' % (text[:80], len(text)) if len(text) > 160 else text)
            lines.append('OK')
            with open(self.raw, 'ab') as f:
                f.write(('\n'.join(lines) + '\n').encode())
        for n, text in enumerate(out):                           # the real pipe raises on an ERROR line
            if text.startswith('ERROR'):
                raise RuntimeError(text + ' ' + repr(out[:n][-1:]))
        return out

    def close(self):
        pass


class NotHeld(Exception):
    pass


class SimHelper:
    """One helper 'service' at a time, like the real one: commands go in one by one."""

    def __init__(self, cam, helper, home, fast=False):
        self.cam = cam
        self.helper = Path(helper).resolve()
        self.home = Path(home)
        self.home.mkdir(parents=True, exist_ok=True)
        self._stream = None
        screen = self.helper.with_name('ep7twin.py')
        self.screen = load_module(screen, 'ep7twin_release_%x' % id(self)) if screen.exists() else None
        hooks = dict(vars(builtins))
        hooks['__import__'] = self._import
        hooks['print'] = self._print
        self.mod = load_module(self.helper, 'ep7live1_sim_%x' % id(self), hooks)
        self.mod.HOME = self.home
        if fast:
            self.mod.time = FastTime()
        if getattr(self.mod, 'PROTOCOL', None) != 2:
            raise ValueError('The mock requires a protocol-2 helper.')
        self.protocol = 2
        self.build = 'protocol-2'
        self.tag = 'protocol-2-u5'
        self.caps = tuple(self.mod.CMDS) + tuple(getattr(self.mod, 'NEW', ()))
        self.lock = threading.RLock()
        self.session = self.pipe = self.folder = None
        self.last = 0.0

    # -- the helper module's own import and print
    def _import(self, name, globals=None, locals=None, fromlist=(), level=0):
        if name == 'ep7twin':
            if self.screen is None:
                raise ImportError('No screen client in this release')
            return self.screen
        if level == 0 and name and '.' not in name:          # 'from buttons import ...', a module beside the
            own = self.helper.parent / (name + '.py')        # helper (the CLI finds it on its own script folder)
            if own.is_file():
                mods = self.__dict__.setdefault('_own_mods', {})
                if name not in mods:
                    mods[name] = load_module(own, '%s_release_%x' % (name, id(self)))
                return mods[name]
        return builtins.__import__(name, globals, locals, fromlist, level)

    def _print(self, *args, **kw):
        if kw.get('file') is None and self._stream is not None:
            kw['file'] = self._stream
        builtins.print(*args, **kw)

    # -- client() and serve_owned()
    def usage(self):
        return ('Usage: ep7live1.py status|enter|shoot|leave|release|recover|stop'
                + ('|key NAME [ms]|down NAME|up NAME|dial WHEEL N|get SID|set SID VALUE|mode NAME' if 'key' in self.caps
                   else '')
                + ('|frame OUT.jpg|stream [SECONDS] [--overlay]' if 'frame' in self.caps else '')
                + ('|snap|screen_id|wait_change SECONDS' if 'key' in self.caps else ''))

    def _retire(self):
        if self.session is None:
            return
        try:
            self.pipe.close()
        finally:
            self.mod.store(self.folder / 'ended.json', True)
            self.session = self.pipe = None

    def _open(self, cmd):
        check = self.mod.check
        if self.session is not None and time.monotonic() - self.last > 240:
            self._retire()                                   # the service ends after 240 s idle
        if self.session is None:
            prior = self.folder
            if prior is not None and ((prior / 'first-fault.json').exists() or not (prior / 'ended.json').exists()):
                check(cmd.split()[0] in ('status', 'recover'), 'Previous session stopped or ended unexpectedly. Start with a new status.')
            check(cmd.split()[0] in ('status', 'connect', 'enter', 'recover', 'release', 'get-photos'), 'No persistent session. Start with status or connect.')
            folder = self.home / (datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:8])
            folder.mkdir()
            self.pipe = SimPipe(self.cam, folder)
            self.session = self.mod.Session(self.pipe)
            ready = dict(protocol=2, release='U5', build=self.tag, pid=os.getpid(), created=None, run=folder.name,
                         simulated=True, live_jpeg=1, live_fast=1, live_fps=1, live_renew=1, session_block=1, photo_queue=1)
            self.mod.store(folder / 'ready.json', ready)
            self.folder = folder

    def run(self, *argv, _prior=None):
        """-> (exit code, output) exactly as the helper CLI would print them."""
        words = [str(a) for a in argv]
        if not words or words[0] not in (tuple(getattr(self.mod, 'NEW', ())) + tuple(self.mod.CMDS)):
            return 1, self.usage() + '\n'
        cmd = ' '.join(words)
        probe = False
        with self.lock:
            reused = self.session is not None
            try:
                self._open(cmd)
            except RuntimeError as exc:
                return 1, 'STOP %s\n' % exc
            if _prior is not None:
                self.mod.store(self.folder / 'reconnect.json', _prior)
            st, folder = self.session, self.folder
            head = 'Run folder %s\n' % folder
            msg = io.StringIO()
            self._stream = msg
            try:
                rc = st.command(cmd)
            except self.mod.Refusal as exc:
                rc = 1
                self._print('REFUSED', ('Screen %04X.' % st.last_screen if st.last_screen is not None
                                            and 'Screen ' not in str(exc) else ''), exc, 'The session continues.', file=msg)
            except Exception as exc:
                st.stopped = True
                rc = 2
                self._print('STOP', ('Screen %04X.' % st.last_screen if st.last_screen is not None
                                         else 'Screen unavailable.'), exc, file=msg)
            finally:
                self._stream = None
            text = msg.getvalue()
            probe = rc == 2 and getattr(st, 'failed_probe', False)
            if probe:
                self.mod.store(folder / 'link-lost.json', dict(request=cmd, command=cmd, message=text, preflight=True))
            if rc == 2 and not (folder / 'first-fault.json').exists():
                self.mod.store(folder / 'first-fault.json', dict(request=cmd, command=cmd, message=text))
            if st.done:
                self._retire()
            self.last = time.monotonic()
        if probe and reused and _prior is None and self.session is None:
            rc2, out2 = self.run('status', _prior=dict(previous=folder.name, original=cmd, reason=text))
            out = 'Previous WPD session ended. Reopening for status only. Saved %s\n' % folder + out2
            if cmd != 'status':
                return rc2 or 1, out + 'The original command was not sent. Check the fresh status before proceeding.\n'
            return rc2, out
        return rc, head + text

    def cancel(self):
        """The helper's stream cancel (its cancel_stream() on this service's run folder). Never takes self.lock: the
        stream it ends holds it."""
        fn = getattr(self.mod, 'cancel_stream', None)
        folder = self.folder
        if fn is None or folder is None:
            return None
        return fn(folder)

    def ask(self, items):
        """The helper's in-stream ask (its ask_stream() on this service's run folder). Never takes self.lock."""
        fn = getattr(self.mod, 'ask_stream', None)
        folder = self.folder
        if fn is None or folder is None:
            return None
        return fn(list(items), folder)

    # -- the screen, in-process: Twin(session.gen, session.screen_read), the single-owner route
    def _owner(self):
        st = self.session
        if self.screen is None or st is None or st.stopped or st.done or not st.nonce or st.gen is None:
            raise NotHeld('The screen is read only while this PC holds the camera (enter first).')
        return st

    def frame_key(self):
        with self.lock:
            st = self._owner()
            self.pipe.quiet = True
            try:
                return self.screen.Twin(st.gen, st.screen_read).frame_key()
            finally:
                self.pipe.quiet = False

    def frame(self):
        """A mirror frame, in memory only (no files). Allowed on any non-blocked screen when not saving."""
        with self.lock:
            st = self._owner()
            v = st.status()
            if st.stopped or not v[9] or v[4] == 3 or v[5] or v[19]:
                raise NotHeld('Screen %04X: camera saving or busy; mirror paused.' % v[37])
            self.pipe.quiet = True
            try:
                frame = self.screen.Twin(st.gen, st.screen_read).snap(None)
            finally:
                self.pipe.quiet = False
            frame['page'] = v[32]
            return frame

    def wait_change(self, timeout, since=None):
        start = self.frame_key() if since is None else since
        deadline = time.monotonic() + timeout
        while True:
            if self.frame_key() != start:
                return True
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(.012, left))


class SimBackend(LiveBackend):
    """The engine's helper route (LiveBackend parsing, refusals, jpeg.json grading) over the in-process helper.

    camera_like=True makes the mirror take the camera's route: the helper's own snap and wait_change commands (files
    in the mock home, a STOP when the screen changes mid-snapshot), no frame key, every call under the engine lock."""
    kind = 'mock'
    cheap_status = True
    thread_safe = True

    def __init__(self, cam, helper, home, fast=False, verify=True, camera_like=False, spool=None,
                 manifest=None):
        self.helper = Path(helper).resolve()
        if not self.helper.exists():
            raise FileNotFoundError('Helper not found: %s' % self.helper)
        self.manifest_path = Path(manifest).resolve() if manifest else None
        self.python = sys.executable
        self.timeout = 0
        self.manifest_note = self.verify(extra=self._verify_extra()) if verify else 'not verified'
        self.cam = cam
        source = self.helper.read_text(encoding='utf-8', errors='replace')
        self.hand_off = hand_off(source)
        self.live_fast = live_fast(source)
        self.live_picker = live_picker(source)
        self.can_cancel = stream_cancel(source)
        self.can_ask = stream_ask(source)
        self.screen_end = stream_screen_end(source)
        self.snap_refuses = snap_refusal(source)
        self.protocol = 2
        self.sim = SimHelper(cam, self.helper, home, fast=fast)
        self._caps = self.sim.caps
        self.camera_like = camera_like
        if camera_like:
            self.thread_safe = False
        self.spool = Path(spool) if spool else None
        self.reconnects, self.reconnected = [], False     # the helper's own fresh-service reconnects
        self._mod = None
        self.client_mode = 'in-process (mock%s)' % (', camera route' if camera_like else '')
        self.build = self._build_name()
        self.label = 'Mock camera through the %s helper' % self.build
        self.ref_key = 'mock'
        self.screen = None
        self.run_folders = []

    def cancel_stream(self):
        return self.sim.cancel() if self.can_cancel else None

    def ask_stream(self, items):
        return self.sim.ask(items) if self.can_ask else None

    def run(self, *argv):
        t0 = time.monotonic()
        rc, out = self.sim.run(*argv)
        folder = RUN_LINE.findall(out)
        if folder and (not self.run_folders or self.run_folders[-1] != folder[-1].strip()):
            self.run_folders.append(folder[-1].strip())
        return rc, out, time.monotonic() - t0

    def snap(self, record=False):
        if record or self.camera_like:      # the helper's own snap: screen.png + raw planes in its run folder
            return LiveBackend.snap(self, record=record)
        try:
            frame = self.sim.frame()
        except NotHeld as exc:
            raise Refused(str(exc), sent=False)
        except RuntimeError as exc:
            if self.sim.screen is not None and isinstance(exc, self.sim.screen.ScreenError):
                raise Refused('Screen read torn (%s); frame skipped.' % exc, sent=False)   # flipped twice mid-read
            raise LinkLost(str(exc))
        return dict(image=frame['image'], screen=frame['screen'], frame=frame['frame'], page=frame.get('page'),
                    lv=None, layers=[])

    def wait_change(self, timeout, since=None):
        if self.camera_like:
            return LiveBackend.wait_change(self, timeout, since)
        try:
            return self.sim.wait_change(timeout, since)
        except NotHeld as exc:
            raise Refused(str(exc), sent=False)

    def frame_key(self):
        if self.camera_like:
            return None
        try:
            return self.sim.frame_key()
        except (NotHeld, RuntimeError):
            return None
