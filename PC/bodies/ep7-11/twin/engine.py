"""ep7twin engine: one process owns the camera link; the web twin, scripts and Python tests share it.

Backends (both speak the helper's own command line and text, parsed the same way):
  LiveBackend  - the camera, only through ep7live1.py and its helper exe (one command per call,
                 serialised by the engine lock; the helper's own client lock would refuse overlap).
  SimBackend   - (sim.py) the release's same ep7live1.py run in-process over mockcam.MockCamera.

Capabilities come from the helper itself (its usage line). A command the helper lacks is refused here and nothing is
sent.
"""
from __future__ import annotations

import builtins
import hashlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import threading
import time
import os
from collections import deque
from pathlib import Path

from compose import compare, compose, placeholder
from menu_map import MenuMap
import twin_common
from pc import notes
from twin_common import (CLOSE_ON_CAMERA, CURSOR_REASONS, DIAL_STEP_MAX, EXPOSURE, HOLD_LIMIT_S, MENU_OPEN,
                         MODE_NAMES, MODE_OFF, S1_TAP_ONLY, SIDS, cursor_text, cursor_unknown,
                         dials_permitted, exposure_label, is_blocked, key_name, no_picture, osd_safe, permitted,
                         Refused, screen_info, screen_label, why_not)

HERE = Path(__file__).resolve().parent
CAMERA_NAME = re.sub(r'^(OLYMPUS( PEN)?|OM SYSTEM) ', '', json.loads((HERE.parent / 'profile.json').read_text('utf-8'))['body'], flags=re.I)
MENU_SCREENS = (0x1102, 0x1101, 0x0301)
SCREEN_REPLY = ('key', 'down', 'up', 'dial', 'get', 'set', 'screen_id')
REFRESH_AFTER = {'connect', 'enter', 'shoot', 'handback', 'leave', 'get-photos', 'release', 'recover', 'stop', 'mode', 'set'}
# One helper service per Windows login session owns the camera. This is its answer to a second one.
OWNER_ELSEWHERE = 'Another om-usb helper owns the camera'
# Lines the helper's client prints (exit 1) when it sent nothing to the camera.
NOT_SENT = ('No persistent session', 'Previous session stopped or ended unexpectedly', 'An earlier request is unresolved',
            'An earlier live helper owns this PC session', 'Usage:',
            'An older helper service owns the PC session', 'The helper file changed on disk',   # the twin's own retire
            OWNER_ELSEWHERE)
CONTROL_LINE = re.compile(r'Screen ([0-9A-F]{4}), page (\d+), sequence (\d+), manual key ([0-9A-F]{4})\.')
SAVED_LINE = re.compile(r'(?m)^Screen ([0-9A-F]{4}), page (\d+)\. Saved (.+)$')
GATE_RE = re.compile(r'\(gate (\d+), observed ([0-9A-F]{8})\)')
COUNT_RE = re.compile(r'JPEG count observed (\d+), expected (\d+)\.')
PAGE_RE = re.compile(r'Screen ([0-9A-F]{4}), page (\d+)\.')


def load_config():
    root=HERE.parent
    runs=Path(os.environ['LOCALAPPDATA'])/'CameraUSB'/'ep7-11'/'U5'/'twin'
    return dict(runs=str(runs),mock_home=str(runs/'mock-helper'),mirror_spool=str(runs/'mirror-osd'),
                menu_map=str(root/'menus'),helper_inproc=True,watch_seconds=30,port=8790,
                helper_U5=str(root/'pc/ep7live1.py'),manifest_U5=str(root/'manifest.json'))
PROFILES=('U5',)
VARIANTS=()
VARIANT_BASE={'U5':'U5'}
DEFAULT_PROFILE='U5'


def hand_off(source):
    """How a helper's client and service pass a command: 'fast' (Windows events + a shared-memory mailbox, falling back
    to the files: the fast helper) or 'file' (the service looks for a request file every 80 ms, the client for
    the answer every 100 ms)."""
    return 'fast' if 'def _mailbox(' in source and 'def _signal(' in source else 'file'


HAND_OFF_TEXT = dict(fast='fast hand-off (Windows events + shared memory)', file='file hand-off (80/100 ms polls)')


def base_profile(profile):
    """Map the camera name to the protocol ABI."""
    p = str(profile).upper()
    return VARIANT_BASE.get(p, p.split('-', 1)[0])


def live_picker(source):
    """True when a helper takes '--display both|pc --fps RATE'."""
    return 'live_fps=1' in source and "'--display'" in source


# The helper's decision fields, in its frames.jsonl rows, stream summary.json and status 'Live' line.
# active_display/active_fps = the pair the camera's builder adopted; decided_fps = the rate the camera chose after its input
# clamp (null until available); fallback = the watchdog tripped and the camera went to Auto. Never inferred from pulls.
DECISION_KEYS = ('display', 'requested_fps', 'camera_request', 'active_display', 'active_fps', 'decided_fps', 'fallback')
STATUS_LIVE_RE = re.compile(r'^Live (\{.*\})\s*$', re.M)
STATUS_SESSION_RE = re.compile(r'^SESSION (\{.*\})\s*$', re.M)
STATUS_PHOTOS_RE = re.compile(r'^PHOTOS (\{.*\})\s*$', re.M)
STATUS_GOT_PHOTOS_RE = re.compile(r'^GOT_PHOTOS (\{.*\})\s*$', re.M)
COPY_PROGRESS_RE = re.compile(r'^COPY_PROGRESS (\{.*\})\s*$', re.M)


def pair_text(display, fps):
    return '%s · %s' % (LIVE_MODE_TEXT[display == 'pc'], 'Auto' if fps in (None, 'auto', 0) else '%s fps' % fps)


def live_fast(source):
    """True when a helper takes '--fast' on its first live request of a hold (PC-only live view
    at about 30 fps; without it both displays run at the camera's normal 15 fps USB + rear cap)."""
    return 'live_fast=1' in source and "'--fast'" in source


LIVE_MODE_TEXT = {True: 'PC only', False: 'Both screens'}

# The live view targets the page can show. None = Auto, the camera's own choice (15 fps with both screens on).
TARGET_FPS = (None, 10, 15, 20, 25, 30)
BOTH_SAFE_FPS = 15
# Both-screens rates above 15 that the camera keeps up with, per profile. Others are marked as a test on the page.
BOTH_PROVEN = {'U5': frozenset({30})}
PROFILE_TARGETS = {'U5': (None, 15, 30)}
TARGETS_HIDDEN={}
TARGETS_V1=(None,15,30)
TARGETS_V1_NOTE='U5 accepts Auto, 15 and 30 fps.'
PROFILE_LIVE_DEFAULT={'U5':('both',30)}
PROFILE_WATCH_DEFAULT=frozenset({'U5'})
SCREEN_DEF = "screen_changed"
def stream_screen_end(source):
    return SCREEN_DEF in source


SNAP_REFUSAL_DEF = 'Screen read failed'


def snap_refusal(source):
    """The helper's snap turns any failed read into a refusal so the session continues."""
    return SNAP_REFUSAL_DEF in source or 'self.checked_osd(v,read_osd)' in source
TARGET_PENDING = 'The current helper does not offer a target rate.'
RATE_NOTE_RE = re.compile(r'[^\n]*fell back to auto[^\n]*', re.I)   # the helper's or the camera's own words, shown as is


def target_text(fps):
    return 'Auto' if fps is None else '%d fps' % fps


def rate_note(*values):
    """The first 'fell back to Auto' line in any string among values (a status text, a stream line, the values of a
    frame row or a stream summary), else None. The wording will come from the helper; any line with those words
    is shown as it is."""
    for v in values:
        texts = v.values() if isinstance(v, dict) else [v]
        for t in texts:
            if isinstance(t, str):
                m = RATE_NOTE_RE.search(t)
                if m:
                    return m.group(0).strip()
    return None


def config_key(profile, kind='helper'):
    """twin.json key for a profile: 'helper_U3', 'helper_U3', 'manifest_U3'."""
    base, _, variant = str(profile).upper().partition('-')
    return '%s_%s%s' % (kind, base, '_' + variant.lower() if variant else '')


def manifest_for(cfg, profile):
    """An explicit manifest for a profile (twin.json 'manifest_U3'), else None (found beside the helper)."""
    return cfg.get(config_key(profile, 'manifest')) or None


HELPER_BUILD_RE = r"build='([A-Za-z0-9._-]+)'"
SERVICE_TAG_RE = r"build='([A-Za-z0-9._-]+)'"
SERVICE_OWNER = 'An earlier live helper owns this PC session'   # ep7live1.py transact(): another tag's service
SERVICE_IDLE_S = 240      # ep7live1.py serve_owned(): a service with no request for 240 s ends by itself
SERVICE_BUSY_S = 10.0     # a service another client used this recently is in use: never retired under it


def service_tag(source):
    m = re.search(SERVICE_TAG_RE, source or '')
    return m.group(1) if m else None


def process_created(pid):
    """ep7live1.py process_state(): the process's creation FILETIME, or None when it has exited or is not there.
    Query rights only (PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE), as the helper's own alive() check."""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x101000, False, int(pid))
    if not h:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(wintypes.HANDLE(h), *(ctypes.byref(x) for x in t)):
            return None
        if k32.WaitForSingleObject(wintypes.HANDLE(h), 0) == 0:
            return None
        return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))


def filetime(epoch_seconds):
    return int((epoch_seconds + 11644473600) * 10 ** 7)


def process_cmdline(pid):
    """-> the command line of a running process (Win32_Process, read-only), or None."""
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-Command',
                            '(Get-CimInstance Win32_Process -Filter "ProcessId=%d").CommandLine' % int(pid)],
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                           errors='replace', timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() or None


def service_script(cmdline):
    """-> (python, script) from a helper service's command line '"python.exe" -B "...\\ep7live1.py" --serve RUN'."""
    if not cmdline or '--serve' not in cmdline:
        return None, None
    parts = re.findall(r'"([^"]+)"|(\S+)', cmdline)
    words = [a or b for a, b in parts]
    py = words[0] if words else None
    script = next((w for w in words[1:] if w.lower().endswith('.py')), None)
    return py, script


def helper_for(cfg, profile=PROFILES[0], mock=False):
    """Select the bundled PC helper for this body."""
    profile = str(profile).upper()
    key = config_key(profile)
    found = (cfg.get('mock_' + key) if mock else None) or cfg.get(key)
    if not found and profile == '296':
        found = (cfg.get('mock_helper') if mock else None) or cfg.get('helper')
    return found


def frame_row(path):
    """The helper's frames.jsonl row for one live frame (ep7live1.py live_frames writes it before 'Frame file'):
    pixels = SHA-256 of the decoded 640x480 picture, live_mode = 'pc-fast' or 'both' . {} if unreadable."""
    try:
        with open(Path(path).parent / 'frames.jsonl', 'rb') as f:
            lines = [l for l in f.read().splitlines() if l.strip()]
    except OSError:
        return {}
    name = Path(path).name
    for line in reversed(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get('file') == name:
            return row
    return {}


def grade_jpegs(folder, since=None):
    """Grade the helper's jpeg.json for a B leave: every file in 'files' must exist
    locally with the size and SHA-256 the helper recorded, and observed == expected == the number of files.
    -> dict(ok, expected, observed, files, reason) or None when this hand-back wrote no jpeg.json."""
    p = Path(folder) / 'jpeg.json'
    if not p.exists() or (since is not None and p.stat().st_mtime < since - 1):
        return None
    m = json.loads(p.read_text(encoding='utf-8'))
    files = m.get('files') or [m]
    expected = m.get('expected', 1)
    observed = m.get('observed', len(files))
    out, problems = [], []
    for f in files:
        local = Path(folder) / f.get('local', 'new.jpg')
        ok = local.exists() and local.stat().st_size == f.get('bytes') and file_sha256(local) == f.get('sha256')
        if not ok:
            problems.append('%s: local copy missing or its size/SHA-256 differs' % f.get('path'))
        out.append(dict(path=f.get('path'), bytes=f.get('bytes'), sha256=f.get('sha256'), dims=f.get('dimensions'),
                        local=str(local), ok=ok, card=f.get('physicalCardComparison', 'pending')))
    if not (expected == observed == len(files)):
        problems.append('expected %s, observed %s, %d files listed' % (expected, observed, len(files)))
    return dict(ok=not problems, expected=expected, observed=observed, files=out, folder=str(folder),
                reason='; '.join(problems))


class LinkLost(Exception):
    """The camera or helper stopped answering. Never retried automatically."""


# ---------------------------------------------------------------- status and replies
class Status:
    FIELDS = ('held', 'screen', 'phase', 'leg', 'generation', 'sequence', 'keys_held', 'keys', 'fault',
              'last_refusal', 'stopped', 'restarted', 'mode', 'settings', 'recover_count', 'text', 'page',
              'manual_key', 'shot_source', 'jpeg_observed', 'jpeg_expected', 'cursor', 'cursor_unknown',
              'cursor_reason', 'cursor_reason_text', 'page_cache', 'cursor_column', 'nonce', 'session')

    def __init__(self, **kw):
        for f in self.FIELDS:
            setattr(self, f, kw.get(f))
        self.held = bool(self.held)
        self.keys_held = self.keys_held or 0
        self.time = time.time()

    @property
    def screen_name(self):
        return screen_info(self.screen)[0]

    @property
    def screen_kind(self):
        return screen_info(self.screen)[1]

    def to_dict(self):
        d = {f: getattr(self, f) for f in self.FIELDS}
        d.update(screen_hex=None if self.screen is None else '%04X' % self.screen,
                 screen_name=self.screen_name, screen_kind=self.screen_kind, time=self.time)
        return d


class Reply:
    def __init__(self, cmd, args=(), ok=False, refused=False, lost=False, sent=True, reason='', text='',
                 value=None, screen=None, ms=0.0, extra=None):
        self.cmd, self.args, self.ok, self.refused, self.lost, self.sent = cmd, tuple(args), ok, refused, lost, sent
        self.reason, self.text, self.value, self.screen, self.ms = reason, text, value, screen, ms
        self.extra = extra or {}
        self.time = time.time()

    @property
    def failed(self):
        return not self.ok

    def to_dict(self):
        return dict(cmd=self.cmd, args=[str(a) for a in self.args], ok=self.ok, refused=self.refused,
                    lost=self.lost, sent=self.sent, reason=self.reason, text=self.text,
                    value=self.value if isinstance(self.value, (str, int, float, bool, type(None))) else str(self.value),
                    screen=self.screen, screen_label=screen_label(self.screen) if self.screen is not None else None,
                    ms=round(self.ms, 1), time=self.time, extra=self.extra)

    def __repr__(self):
        state = 'ok' if self.ok else 'REFUSED' if self.refused else 'LOST' if self.lost else 'FAILED'
        return '<Reply %s %s %s %s>' % (self.cmd, ' '.join(map(str, self.args)), state, self.reason)


def refused_reply(cmd, args, reason, screen=None):
    return Reply(cmd, args, refused=True, sent=False, reason=reason + ' Nothing was sent.', screen=screen)


# ---------------------------------------------------------------- the helper route
STATUS_RE = dict(
    first=re.compile(r'Generation (\d+), sequence (\d+), nonce ([0-9A-F]+), leg (\w+)\. (.+?)\. Last stage (.+?)\.'),
    screen=re.compile(r'Screen ([0-9A-F]{1,4}), release (\d+), selector (\d+), hold (\d), keys held (\d+)\.'),
    stop=re.compile(r'(?m)^STOP at (.+)$'),
    refusal=re.compile(r'(?m)^Last refusal was (.+)$'),
    restart=re.compile(r'(?m)^Before restart, (.+)$'),
    mode=re.compile(r'(?m)^Mode (\w+)'),
    page=re.compile(r'Cursor page (\d+)(?:, level (\d+), shown (\d+))?, manual key ([0-9A-F]{4})\.'),  # +level, shown
    recover=re.compile(r'Recovery count (\d+)\.'),
    shot=re.compile(r'Shot source (.+?)\. JPEG count observed (\d+), expected (\d+)\.'),
    # on an open menu: "Page cache 81, column 6110A2C0, vtable 60F7B3A8, reason 0 (accepted)."
    menu=re.compile(r'Page cache (\d+), column ([0-9A-F]{8}), vtable ([0-9A-F]{8}), reason (\d+) \(([^)]*)\)\.'),
)
FRAME_LINE = re.compile(r'(?m)^Frame file (.+)$')
# ep7live1.py live_frames(): the last line of a timed 'stream N'
STREAM_LINE = re.compile(r'(?m)^(\d+) decoded, (\d+) unique images in (\d+) s, ([0-9.]+) fps, (\d+) (?:misses|empty replies) in '
                         r'(\d+) pulls, longest gap ([0-9.]+) s\. Saved (?P<folder>.+)$')
STREAM_MAX = 90                         # the helper's own range for 'stream N': 1 to 90 s, no early end

# cancel_stream() writes a 'cancel' file into the running stream's folder; the stream ends after its
# current pull with its normal summary (cancelled: true). No WPD request, no client lock, no camera action.
CANCEL_DEF = 'def cancel_stream('
def stream_cancel(source):
    return CANCEL_DEF in source
# ask_stream(): a file in the running stream's folder asks for
# reads (SIDs 2/3/4/6/24) and one OSD picture between its pulls; the stream goes on. Results: reads.jsonl there.
ASK_DEF = 'def ask_stream('
def stream_ask(source):
    return ASK_DEF in source
AUTO_RECOVER = ('Watch stopped (STOP). The twin is recovering by itself, once: a fresh '
                'status, then Recover, then Hold. Helper: ')
LOST_MARKS = ('Camera session lost', 'live mode not on', 'Connection lost or timed out', 'WPD session ended',
              'Helper unavailable', 'helper timed out')
# After an unplug or lever cycle the old helper service keeps the dead session (camera). On these texts
# the engine sends 'stop' and then one fresh 'status', and logs both. The failed action itself is never resent.
HEAL_MARKS = ('Camera session lost', 'Previous session stopped')
# the helper's own client reopens one fresh service for status only after a lost WPD session (unplug, lever cycle, idle
# sequence changed) and says the original command was not sent. The engine's stop + status above is then only the
# fallback for when the helper's own reconnect did not happen.
RECONNECT_MARK = 'Reopening for status only'
NOT_SENT_AFTER_RECONNECT = 'The original command was not sent.'


# back belongs to that session and can only be refused (camera: "Previous session stopped or ended unexpectedly"; mock:
# a leave after the stopped status even ends in a STOP). The helper's own advice for a hold it did not enter:
# "ep7live1.py release (any session)". So: a fresh status (it opens a new helper session), then Release, then Hold.
# Only the dead-service refusal: "Stopped or session changed" and a status ending "Session stopped" also follow a
# camera refusal the user can clear (gate 126: turn the dial back), whose own alert is the right instruction.
SESSION_ENDED_MARKS = ('Previous session stopped or ended unexpectedly',)
STOP_NEXT = ('This helper session has ended and the PC no longer owns it. Wait for saving to finish. Use Status, then Release. If refused, '
             'try Recover and verify the MTP return before another Hold. Preserve the first error. ')
MIRROR_STOP = ('The live mirror stopped the helper session for this hold (STOP): the camera changed during a screen '
               'read or a live frame. ' + STOP_NEXT)
WATCH_STOP = ('Watch ended early. Check the screen, owner and first error. ' + STOP_NEXT)
LIVE_OFF = ('No valid U5 receipt. Check that the camera is on USB MTP and running U5 (protocol 2) firmware. '
                'Preserve the run folder.')


class Reconnected(Refused):
    """the helper's old WPD session had ended; it opened one fresh service and read status only. The
    original command was not sent. .status is that fresh status (parsed)."""

    def __init__(self, reason, status=None, text=''):
        super().__init__(reason, sent=False)
        self.status, self.text = status, text


def parse_status_text(text):
    """The helper's describe() text -> Status. Unknown lines are kept in .text only."""
    m = STATUS_RE['first'].search(text)
    s = STATUS_RE['screen'].search(text)
    st = Status(text=text.strip())
    if m:
        st.generation, st.sequence, st.nonce = int(m.group(1)), int(m.group(2)), m.group(3)
        st.leg, st.phase = m.group(4), m.group(5)
    if s:
        # "keys held" prints the raw receipt word: the held key code sits in its high half
        st.screen, st.held, st.keys_held = int(s.group(1), 16), s.group(4) == '1', int(bool(int(s.group(5))))
    for name, field in (('stop', 'fault'), ('refusal', 'last_refusal'), ('restart', 'restarted'), ('mode', 'mode')):
        f = STATUS_RE[name].search(text)
        if f:
            setattr(st, field, f.group(1).strip())
    p = STATUS_RE['page'].search(text)
    if p:
        st.page, st.manual_key = int(p.group(1)), int(p.group(4), 16)
        # the whole receipt word 32 (page | level << 8 | shown item << 16), for the helper's RIGHT rule
        st.cursor = st.page | (int(p.group(2)) << 8 | int(p.group(3)) << 16 if p.group(2) is not None else 0)
    st.cursor_unknown = 'Unknown cursor.' in text           # on an open menu whose row the camera can't tell
    mm = STATUS_RE['menu'].search(text)                       # the menu viewer's own read (words 31/33/34/45)
    if mm:
        st.page_cache, st.cursor_column = int(mm.group(1)), mm.group(2)
        st.cursor_reason = int(mm.group(4))
        st.cursor_reason_text = CURSOR_REASONS.get(st.cursor_reason, mm.group(5))
    r = STATUS_RE['recover'].search(text)
    if r:
        st.recover_count = int(r.group(1))
    c = STATUS_RE['shot'].search(text)
    if c:
        st.shot_source, st.jpeg_observed, st.jpeg_expected = c.group(1), int(c.group(2)), int(c.group(3))
    st.stopped = 'Session stopped' in text
    sm = STATUS_SESSION_RE.search(text)
    if sm:
        try:
            st.session = json.loads(sm.group(1))
        except ValueError:
            st.session = None
    return st


# What the PC adds to a camera gate's own words (the helper's GATES table names the gate).
STALL = ('The camera could not finish handing back. Nothing is retried from the PC. Unplug the USB cable, turn the '
         'camera off and on, wait for the shooting screen, plug in and pick MTP.')


def gate96(st):
    """Held with the unexpected-photo fault (gate 96) latched."""
    return bool(st is not None and st.held and 'gate 96,' in (st.fault or ''))


RECOVER96 = ('The camera saved a photo the PC did not ask for (gate 96). The photo stays on the card. Press Recover: it '
             'hands the camera back. Hand back stays refused until then.')
KEPT_LINE = re.compile(r'(?m)^Camera shutter (?:photo retained|set retained \(\d+ closes\)\. No PC photo grade)\. Evidence saved in (.+)$')
DANGER_TEXT = ('%s › %s is on the menu danger list (item %d, %s): %s The PC never presses OK or RIGHT on that '
               'row.')                                 # refused_reply adds 'Nothing was sent.'
_MENU_MAPS = {}


def load_menu_map(folder):
    """the local menu map, read once per folder (read only) -> (MenuMap or None, note)."""
    key = str(folder or '')
    if key not in _MENU_MAPS:
        _MENU_MAPS[key] = MenuMap.load(folder)
    return _MENU_MAPS[key]




GATE_NOTES = {
    96: RECOVER96,
    112: 'An earlier connection is still being closed. Read status again in a moment. If it stays, turn the camera off and on.',
    63: STALL,
    113: STALL,
    125: ('The camera could not restore the original settings exactly, so it keeps the hold. Nothing is retried; '
          'read status.'),
    126: ('The physical mode dial was turned while the PC\'s changes are active, so the camera will not hand back '
          'until the dial is back where it was. Meanwhile the camera\'s mode follows the physical dial. Turn it '
          'back, then hand back again: the camera then restores the original mode and exposure.'),
}


LATCHED_HISTORY = re.compile(r'Last latched fault [^()]*\(gate \d+, observed [0-9A-Fa-f]+\)\.?')


def current_gates(text):
    """The gates a helper text names now: refusals and STOP lines, not the "Last latched fault" history clause
    (it stays in every receipt after an unplug clears the fault)."""
    return {int(x) for x in re.findall(r'\(gate (\d+), observed', LATCHED_HISTORY.sub('', text or ''))}


def gate_notes(text):
    """The PC's notes for every gate a helper text names now (refusals, STOP lines, latched faults)."""
    out = []
    for g in sorted(current_gates(text)):
        if g in GATE_NOTES and GATE_NOTES[g] not in out and GATE_NOTES[g] not in (text or ''):
            out.append(GATE_NOTES[g])
    return out


def refusal_from(body):
    """A helper REFUSED/STOP text -> Refused with the screen, page and gate it names."""
    reason = body.split('REFUSED', 1)[1].strip() if 'REFUSED' in body else body.strip()
    sm = PAGE_RE.search(body) or re.search(r'[Ss]creen (?:0x)?([0-9A-F]{4})', body)
    g = GATE_RE.search(body)
    c = COUNT_RE.search(body)
    gate = int(g.group(1)) if g else (99 if c and c.group(1) != c.group(2) else None)
    for note in gate_notes(body):
        if note not in reason:
            reason = reason + ' ' + note
    page = int(sm.group(2)) if sm and sm.re is PAGE_RE else None
    return Refused(reason, screen=int(sm.group(1), 16) if sm else None,
                   sent='Nothing was sent' not in reason, gate=gate, page=page)


def file_sha256(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


class LiveBackend:
    """The camera through ep7live1.py only, never retried.

    Each command goes to the helper's running service the way its own command line does: ep7live1.client(cmd)
    takes the client lock, checks the service is alive, writes '<time>-<cmd>.request' into the run folder and polls
    for the '.answer' (ep7live1.py client() and serve_owned()). By default the twin calls that same client() in
    this process (inproc): the release file is hash-checked and loaded unchanged, only its print() is routed to a
    buffer. That saves a new Python process per command (about 250 ms each on this PC, raw.log). inproc=False
    (twin.json "helper_inproc": false) goes back to one helper process per command. A helper without client()
    (the tests' stand-in) always runs as a process."""
    kind = 'camera'
    cheap_status = False
    thread_safe = False                # every helper call goes through the engine lock

    def __init__(self, helper, python=None, timeout=360, verify=True, inproc=True, spool=None,
                 manifest=None):
        self.helper = Path(helper).resolve()
        if not self.helper.exists():
            raise FileNotFoundError('Helper not found: %s' % self.helper)
        self.manifest_path = Path(manifest).resolve() if manifest else None   # else found beside the helper
        if self.manifest_path is not None and not self.manifest_path.is_file():
            raise FileNotFoundError('Manifest not found: %s' % self.manifest_path)
        self.python = python or sys.executable
        self.timeout = timeout
        self.manifest_note = self.verify(extra=self._verify_extra()) if verify else 'not verified'
        self._caps = self._read_caps()
        self.build = self._build_name()
        self.label = '%s over USB (%s helper)' % (CAMERA_NAME, self.build)
        self.ref_key = 'camera'
        self.run_folders = []
        self.reconnects, self.reconnected = [], False     # the helper's own fresh-service reconnects
        self.spool = Path(spool) if spool else None  # mirror snapshots are moved here (D:), off the nearly full C:
        self._mod, self._stream, self._client_lock = None, None, threading.Lock()
        self._service_key, self._vetted_runs, self.service_notes = (None, None), set(), []
        self._loaded_sha = file_sha256(self.helper)
        self._pin_noted = None
        if inproc and python is None:
            self._mod = self._load_client()
        source = self.helper.read_text(encoding='utf-8', errors='replace')
        self.hand_off = hand_off(source)
        self.live_fast = live_fast(source)
        self.live_picker = live_picker(source)
        self.can_cancel = stream_cancel(source)
        self.can_ask = stream_ask(source)
        self.screen_end = stream_screen_end(source)
        self.snap_refuses = snap_refusal(source)
        self.protocol = 2 if 'session_block=1' in source else 1
        self.client_mode = 'in-process client' if self._mod is not None else 'one process per command'

    def _load_client(self):
        """The release helper as a module, for its own client(). None when it has no client() (a stand-in)."""
        source = self.helper.read_text(encoding='utf-8', errors='replace')
        if 'def client(' not in source or 'def serve_owned(' not in source:
            return None
        if self.manifest_note.startswith(('no manifest', 'not verified')) is False:
            self.verify(extra=self._verify_extra())      # checked again right before the module is loaded
        hooks = dict(vars(builtins))
        hooks['print'] = self._print
        own_mods = {}

        def own_import(name, globals=None, locals=None, fromlist=(), level=0):
            # 'from buttons import ...': a module beside the helper (hash-checked by verify() when the
            # manifest lists it), as the CLI finds it on its own script folder. Everything else: the normal import.
            own = self.helper.parent / (name + '.py') if level == 0 and name and '.' not in name else None
            if own is not None and name != 'ep7twin' and own.is_file():
                if name not in own_mods:
                    sp = importlib.util.spec_from_file_location('%s_client_%x' % (name, id(self)), str(own))
                    m = importlib.util.module_from_spec(sp)
                    sp.loader.exec_module(m)
                    own_mods[name] = m
                return own_mods[name]
            return builtins.__import__(name, globals, locals, fromlist, level)
        hooks['__import__'] = own_import
        spec = importlib.util.spec_from_file_location('ep7live1_client_%x' % id(self), str(self.helper))
        mod = importlib.util.module_from_spec(spec)
        mod.__builtins__ = hooks
        spec.loader.exec_module(mod)
        for name in ('client', 'CMDS', 'NEW', 'HOME'):
            if not hasattr(mod, name):
                return None
        return mod

    def _print(self, *args, **kw):
        if kw.get('file') is None and self._stream is not None:
            kw['file'] = self._stream
        builtins.print(*args, **kw)

    # -- identity
    def _manifest(self):
        """-> (path, parsed) of the release manifest, or (None, None): the one named in twin.json or by --manifest,
        else the last manifest*.json one folder above pc/ (every release so far), else beside the helper itself."""
        path = getattr(self, 'manifest_path', None)
        if path is None:
            manifests = (sorted(self.helper.parent.parent.glob('manifest*.json'))
                         or sorted(self.helper.parent.glob('manifest*.json')))
            if not manifests:
                return None, None
            path = manifests[-1]
        return path, json.loads(path.read_text(encoding='utf-8'))

    def _verify_extra(self):
        """Live frames import the release's own screen client (pc/ep7twin.py): hash-check it too."""
        extra = ('ep7twin.py',)
        if (self.helper.parent / 'buttons.py').exists():
            extra += ('buttons.py',)                # the helper imports it ('from buttons import ...')
        if (self.helper.parent / 'notes.py').exists():
            extra += ('notes.py',)                  # what raw.log keeps of pictures and screen reads
        return extra

    def helper_build(self):
        """Read the eight-digit build field from the helper source."""
        m = re.search(HELPER_BUILD_RE, self.helper.read_text(encoding='utf-8', errors='replace'))
        return m.group(1) if m else None

    def verify(self, extra=()):
        """Hash-check the helper and its exe (and any extra pc/ files) against the release manifest."""
        path, manifest = self._manifest()
        if manifest is None:
            return 'no manifest next to the helper (unverified copy)'
        files = manifest['files']
        try:                                        # the helper's folder as the manifest names it ('pc' so far)
            rel = self.helper.parent.relative_to(path.parent.resolve()).as_posix()
        except ValueError:
            rel = self.helper.parent.name
        checked = 0
        for name in (self.helper.name, 'live1-wpd.exe') + tuple(extra):
            key = '%s/%s' % (rel, name) if rel not in ('', '.') else name
            if key in files:
                actual = file_sha256(self.helper.parent / name)
                if actual != files[key]:
                    raise RuntimeError('Helper file %s does not match %s. Nothing was sent.' % (key, path.name))
                checked += 1
        # Protocol-2 verification uses firmware-versions.json rather than a single hardcoded build string.
        ver_path = path.parent / 'firmware-versions.json'
        if ver_path.is_file():
            ver = json.loads(ver_path.read_text(encoding='utf-8'))
            if ver.get('protocol') != 2:
                raise RuntimeError('Unsupported protocol version in %s. Nothing was sent.' % ver_path.name)
        return '%d helper files match %s' % (checked, path.name)

    def _build_name(self):
        """the manifest label, else the helper's own build number, else the folder name."""
        path, manifest = self._manifest()
        if manifest and manifest.get('label'):
            return manifest['label']
        own = self.helper_build()
        if own:
            return 'L' + own[-3:]
        m = re.search(r'usb-[a-z]+-(\d+[0-9a-f]?)\b', str(self.helper))
        return 'L' + m.group(1).upper() if m else self.helper.parent.name

    def _read_caps(self):
        """The helper's usage line lists its commands. Running it with no arguments touches no camera."""
        r = subprocess.run([self.python, '-B', str(self.helper)], cwd=str(self.helper.parent),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, errors='replace', timeout=60)
        m = re.search(r'Usage:\s*(?:[^|\n]*\bhelper\s+|\S+\s+)(.+)', r.stdout)
        if not m:
            raise RuntimeError('Could not read the helper commands from its usage line: %r' % r.stdout[:200])
        self._usage_text = m.group(0).strip()           # the in-process client answers a bad command with it
        caps = []
        for alt in m.group(1).split('|'):
            word = alt.strip().split(' ')[0].strip()
            if re.fullmatch(r'[a-z_-]+', word):
                caps.append(word)
        return tuple(caps)

    def caps(self):
        return tuple(self._caps)

    # -- commands

    def _helper_home(self):
        if self._mod is not None and getattr(self._mod, 'HOME', None) is not None:
            return Path(self._mod.HOME)
        return Path(os.environ.get('LOCALAPPDATA', str(Path.home() / 'AppData' / 'Local'))) / 'CameraUSB' / 'ep7-11' / 'U5'

    def stale_service(self):
        """-> None, or a dict about a live helper service this twin must not use as it is:
        'tag'   another build's service: this client refuses it ('An earlier live helper owns this PC session');
        'older' the same tag, started before the helper file on disk last changed: it runs the old code;
        'other' the same tag from another copy of the helper (another folder or file).
        A run this twin's own client started and that started after the file's last change is fine."""
        home = self._helper_home()
        try:
            run = json.loads((home / 'current.json').read_text(encoding='utf-8'))
            folder = home / run
            if (folder / 'ended.json').exists():
                return None
            rec = json.loads((folder / 'ready.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            return None
        if not isinstance(rec, dict) or not rec.get('pid') or rec.get('created') is None:
            return None
        pid = int(rec['pid'])
        if process_created(pid) != rec['created']:
            return None                                  # not running (or the pid was reused): the helper starts anew
        ours = service_tag(self.helper.read_text(encoding='utf-8', errors='replace'))
        info = dict(run=run, folder=folder, pid=pid, tag=rec.get('build'), ours=ours, created=rec['created'])
        if info['tag'] != ours:
            return dict(info, why='tag')
        if run in self._vetted_runs:
            return None                                  # ours, running the code this client loaded (see _pinned_service)
        if filetime(self.helper.stat().st_mtime) > rec['created']:
            return dict(info, why='older')
        py, script = service_script(process_cmdline(pid))
        info.update(python=py, script=script)
        if script and Path(script).resolve() != self.helper:
            return dict(info, why='other')
        self._vetted_runs.add(run)                       # this helper file, started after its last change: ours
        return None

    def _client_for(self, info):
        """-> a function cmd -> (rc, text) that talks to that service with a client of its own code, or None."""
        if info['tag'] == info['ours']:
            return lambda cmd: self._run_raw(cmd)[:2]   # same tag: this client speaks to it (the protocol is the same)
        py, script = info.get('python'), info.get('script')
        if not script:
            py, script = service_script(process_cmdline(info['pid']))
        if not script or not Path(script).is_file():
            return None
        if service_tag(Path(script).read_text(encoding='utf-8', errors='replace')) != info['tag']:
            return None                                  # that file was edited since: no client for the old code
        exe = py if py and Path(py).is_file() else self.python

        def other(cmd):
            r = subprocess.run([exe, '-B', script, cmd], cwd=str(Path(script).parent), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace',
                               timeout=self.timeout)
            return r.returncode, r.stdout
        return other

    def retire_service(self, info):
        """Stop (camera not held) or hand back (held by that service) an older helper service, through a client of
        its own code, so this twin's code starts a fresh one. Never under another client still using it.
        -> (retired, text). Status, stop and leave are the helper's own commands; nothing else is sent."""
        why = dict(tag='another build (service tag %s, this twin %s)' % (info['tag'], info['ours']),
                   older='the same build started before the helper file changed (it runs the old code)',
                   other='the same build from another copy of the helper (%s)' % info.get('script'))[info['why']]
        head = 'An older helper service owns the PC session: %s, PID %d, run %s.' % (why, info['pid'], info['run'])
        try:
            last = max(f.stat().st_mtime for f in info['folder'].iterdir())
        except (OSError, ValueError):
            last = time.time()
        idle = time.time() - last
        if idle < SERVICE_BUSY_S:
            return False, ('%s Another client used it %.0f s ago: stop that twin or tool first (it ends by itself %d s '
                           'after its last command).' % (head, idle, SERVICE_IDLE_S))
        client = self._client_for(info)
        if client is None:
            return False, ('%s No client for its code is on this PC (its file has changed). It ends by itself %d s '
                           'after its last command, about %s.'
                           % (head, SERVICE_IDLE_S, time.strftime('%H:%M:%S', time.localtime(last + SERVICE_IDLE_S))))
        rc, out = client('status')
        st = parse_status_text(out)
        if rc not in (0, 2) or st.generation is None:
            return False, '%s Its status read failed: %s' % (head, (out.strip().splitlines() or ['no answer'])[-1])
        cmd = 'leave' if st.held and not st.stopped and not st.fault else 'stop'
        rc2, out2 = client(cmd)
        if cmd == 'leave' and rc2 != 0:
            cmd, (rc2, out2) = 'stop', client('stop')   # not its hold, or it refused: stop it, the hold stays
        deadline = time.monotonic() + 15
        while not (info['folder'] / 'ended.json').exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        ended = (info['folder'] / 'ended.json').exists()
        done = dict(leave='handed the camera back', stop='stopped it (the camera hold is unchanged%s)'
                    % ('; the camera is still held: Recover next' if st.held else ''))[cmd]
        text = '%s The twin %s through its own client; %s.' % (
            head, done, 'it has ended' if ended else 'it has NOT ended yet (%s)'
            % ((out2.strip().splitlines() or ['no answer'])[-1]))
        self.service_notes.append(dict(time=time.time(), text=text, retired=ended, why=info['why'], cmd=cmd))
        return ended, text

    def _own_client_current(self):
        """The in-process client is the helper file as loaded. If the file changed on disk since, the next new service
        would run the new file against this old client: re-check the manifest and load the new file (refused if
        it no longer matches the manifest)."""
        if self._mod is None:
            return
        sha = file_sha256(self.helper)
        if sha == self._loaded_sha:
            return
        pinned = self._pinned_service()
        if pinned:

            # Hand back included. The live service this client started runs the code it loaded, so the two still
            # match: keep both until that service ends (Hand back, stop, its idle end), then check and load the file.
            if self._pin_noted != sha:
                self._pin_noted = sha
                self.service_notes.append(dict(time=time.time(), retired=False, why='pinned', cmd=None, text=(
                    'The helper file changed on disk while this twin\'s service %s is running. The twin keeps the '
                    'helper it loaded until that service ends (Hand back works as before), then checks and loads '
                    'the new file.' % pinned)))
            return 'pinned'
        try:
            self.manifest_note = self.verify(extra=self._verify_extra())
        except RuntimeError as exc:
            raise Refused('The helper file changed on disk since the twin started and does not match its manifest '
                          '(%s). Restart the twin with a checked helper.' % str(exc).replace(' Nothing was sent.', ''),
                          sent=False)
        mod = self._load_client()
        if mod is None:
            raise Refused('The helper file changed on disk and has no client any more.', sent=False)
        self._mod, self._loaded_sha = mod, sha
        src = self.helper.read_text(encoding='utf-8', errors='replace')
        self.hand_off, self.live_fast, self.live_picker = hand_off(src), live_fast(src), live_picker(src)
        self.can_cancel, self.screen_end = stream_cancel(src), stream_screen_end(src)
        self.can_ask = stream_ask(src)
        self.snap_refuses = snap_refusal(src)
        self._vetted_runs.clear()
        self.service_notes.append(dict(time=time.time(), text='The helper file changed on disk; the twin re-checked %s '
                                       'and loaded it.' % self.manifest_note, retired=False, why='reload', cmd=None))

    def _pinned_service(self):
        """-> the run of the live service this client is using, if it runs the helper code this client loaded (a run
        it started, or vetted before the file changed); else None."""
        run = self._current_run()
        if not run or run not in self._vetted_runs:
            return None
        folder = self._helper_home() / run
        try:
            if (folder / 'ended.json').exists():
                return None
            rec = json.loads((folder / 'ready.json').read_text(encoding='utf-8'))
            if process_created(int(rec['pid'])) != rec['created']:
                return None
        except (OSError, ValueError, TypeError, KeyError):
            return None
        return run

    def _current_run(self):
        try:
            return json.loads((self._helper_home() / 'current.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None

    def _check_service(self):
        """Before a command: cheap unless the helper home or the helper file changed since the last look."""
        home = self._helper_home()
        try:
            key = ((home / 'current.json').stat().st_mtime_ns, self.helper.stat().st_mtime_ns)
        except OSError:
            key = (None, None)
        if key == self._service_key:
            return
        if self._own_client_current() == 'pinned':
            self._service_key = (None, None)             # look again at every command until that service ends
            return
        info = self.stale_service()
        if info is not None:
            retired, text = self.retire_service(info)
            if not retired:
                raise Refused(text, sent=False)
        try:
            self._service_key = ((home / 'current.json').stat().st_mtime_ns, self.helper.stat().st_mtime_ns)
        except OSError:
            self._service_key = (None, None)

    def run(self, *argv):
        """Every helper call. First makes sure the service it will meet runs this twin's helper code (see
        stale_service); a refusal 'An earlier live helper owns this PC session' (nothing sent) is retired the same way
        and the command tried once more."""
        try:
            self._check_service()
        except Refused as exc:
            return 1, str(exc) + '\n', 0.0
        before = self._current_run()
        rc, out, dt = self._run_raw(*argv)
        after = self._current_run()
        if after and after != before and after in out:
            self._vetted_runs.add(after)                 # this client started it, from this helper file
        if rc == 1 and SERVICE_OWNER in out:
            self._service_key = (None, None)
            info = self.stale_service()
            if info is None:
                return rc, out, dt
            retired, text = self.retire_service(info)
            if not retired:
                return rc, out.rstrip('\n') + '\n' + text + '\n', dt
            rc, out, dt2 = self._run_raw(*argv)
            return rc, out, dt + dt2
        return rc, out, dt

    def _run_raw(self, *argv):
        if self._mod is not None:
            return self._run_inproc(*argv)
        t0 = time.monotonic()
        try:
            r = subprocess.run([self.python, '-B', str(self.helper), *map(str, argv)], cwd=str(self.helper.parent),
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors='replace', timeout=self.timeout)
        except subprocess.TimeoutExpired:
            raise LinkLost('helper timed out on %s; do not resend, keep the run folder' % ' '.join(map(str, argv)))
        folder = re.findall(r'(?m)^Run folder (.+)$', r.stdout)
        if folder:
            self.run_folders.append(folder[-1].strip())
        return r.returncode, r.stdout, time.monotonic() - t0

    def _run_inproc(self, *argv):
        """ep7live1.py's own __main__ dispatch and client(), in this process. Exit codes and text as the CLI:
        client()'s return code; an exception is 'STOP <text>' with exit 1 (its sys.exit('STOP '+str(exc)))."""
        t0 = time.monotonic()
        mod = self._mod
        words = [str(a) for a in argv]
        if not words or words[0] not in (tuple(mod.NEW) + tuple(mod.CMDS)):
            return 1, self._usage_text + '\n', time.monotonic() - t0
        with self._client_lock:
            buf = io.StringIO()
            self._stream = buf
            try:
                rc = mod.client(' '.join(words))
            except Exception as exc:                     # the CLI's sys.exit('STOP '+str(exc)): exit 1, text on stderr
                rc = 1
                buf.write('STOP %s\n' % exc)
            finally:
                self._stream = None
        out = buf.getvalue()
        folder = re.findall(r'(?m)^Run folder (.+)$', out)
        if folder and (not self.run_folders or self.run_folders[-1] != folder[-1].strip()):
            self.run_folders.append(folder[-1].strip())  # once per folder: live view calls 'frame' thousands of times
        return (rc if isinstance(rc, int) else 1), out, time.monotonic() - t0

    def call(self, cmd, *args):
        """-> (value, text). Raises Refused (nothing or a refused action), LinkLost, or RuntimeError (a STOP).
        self.extra carries what the reply adds: page, manual key, sequence, gate, run folder, JPEG grade."""
        self.extra = {}
        t0 = time.time()
        rc, out, _ = self.run(cmd, *args)
        tail, old = self._reconnect_tail(cmd, out)
        if tail is not None:
            st = parse_status_text(tail)
            lost = any(mark in tail for mark in LOST_MARKS) or not st.text or st.generation is None
            raise Reconnected('The helper\'s old WPD session had ended (unplug, lever cycle or another owner); the helper '
                              'opened one fresh service and read status only. %r was not sent. %s'
                              % (' '.join([cmd] + [str(a) for a in args]),
                                 'The fresh status failed too: ' + tail.strip().splitlines()[-1] if lost and tail.strip()
                                 else 'Check the fresh status before going on.'),
                              status=None if lost else st, text=out)
        body = '\n'.join(l for l in out.splitlines() if not l.startswith('Run folder'))
        folder = re.findall(r'(?m)^Run folder (.+)$', out)
        if folder:
            self.extra['run_folder'] = folder[-1].strip()
        ctl = CONTROL_LINE.findall(body)
        if ctl:
            s, page, seq, key = ctl[-1]
            self.extra.update(page=int(page), sequence=int(seq), manual_key=int(key, 16))
        if rc == 0:
            lines = [l.strip() for l in body.splitlines() if l.strip()]
            last = lines[-1] if lines else ''
            sm = STATUS_SESSION_RE.search(body)
            if sm:
                try:
                    self.extra['session'] = json.loads(sm.group(1))
                except ValueError:
                    pass
            pm = STATUS_PHOTOS_RE.search(body)
            if pm:
                try:
                    self.extra['photos'] = json.loads(pm.group(1))
                except ValueError:
                    pass
            gm = STATUS_GOT_PHOTOS_RE.search(body)
            if gm and folder:
                try:
                    got_m = json.loads(gm.group(1))
                    froot = Path(folder[-1].strip())
                    out_files = []
                    for f in (got_m.get('files') or []):
                        local = froot / f.get('local', 'new.jpg')
                        out_files.append(dict(path=f.get('path'), bytes=f.get('bytes'), sha256=f.get('sha256'),
                                              dims=f.get('dimensions'), local=str(local), ok=local.is_file(),
                                              card='verified' if f.get('reread_sha256') else 'decoded'))
                    grade = dict(ok=all(x['ok'] for x in out_files) and len(out_files) == got_m.get('observed', len(out_files)),
                                 expected=got_m.get('expected', len(out_files)),
                                 observed=got_m.get('observed', len(out_files)),
                                 files=out_files, folder=str(froot), reason='',
                                 photos_folder=got_m.get('photos_folder'), photos_note=got_m.get('photos_note'))
                    self.extra['got_photos'] = got_m
                    self.extra['jpeg'] = grade
                except ValueError:
                    pass
            prog = COPY_PROGRESS_RE.findall(body)
            if prog:
                try:
                    self.extra['copy_progress'] = [json.loads(p) for p in prog]
                except ValueError:
                    pass
            if cmd in ('leave', 'handback', 'release') and folder and 'jpeg' not in self.extra:
                if '--copy' in args:
                    grade = grade_jpegs(folder[-1].strip(), since=t0)
                    if grade is not None:
                        self.extra['jpeg'] = grade
            if cmd == 'set':                    # exposure: "Verified SID 3, property 430, raw scalar 1113"
                v = re.search(r'Verified SID (\d+), property (\d+), raw scalar (-?\d+)', body)
                if v:
                    self.extra.update(property=int(v.group(2)), scalar=int(v.group(3)))
                    return int(v.group(3)), body
            if cmd in ('get', 'set'):           # "SID 865 = 3 (focus differential)", control line, then the bare value
                if ctl:
                    self.extra['screen'] = int(ctl[-1][0], 16)
                return (last.rsplit('=', 1)[1].split('(')[0].strip() if '=' in last else last), body
            if cmd in SCREEN_REPLY:             # contract: the reply names the screen it left the camera on
                sm = re.findall(r'[Ss]creen (?:0x)?([0-9A-Fa-f]{4})\b', body) or re.findall(r'^([0-9A-F]{4})$', last)
                if sm:
                    return int(sm[-1], 16), body
            return last, body
        if any(mark in out for mark in LOST_MARKS):
            raise LinkLost(body.strip().splitlines()[-1] if body.strip() else 'no answer')
        if 'REFUSED' in out:
            exc = refusal_from(body)
            self.extra.update(gate=exc.gate)
            if exc.page is not None:
                self.extra['page'] = exc.page
            raise exc
        if cmd == 'shoot' and 'no new photo was recorded' in out:  # pressed, but nothing was saved: a failure, not a refusal
            raise RuntimeError(body.strip().splitlines()[-1])
        if rc == 1 and any(mark in out for mark in NOT_SENT):     # the client refused before queueing anything
            line = body.strip().splitlines()[-1] if body.strip() else 'refused'
            line = line.replace('STOP ', '', 1)
            raise Refused(line if 'Nothing was sent' in line else line + ' Nothing was sent to the camera.', sent=False)
        raise RuntimeError(body.strip() or 'helper exit %d' % rc)

    def _reconnect_tail(self, cmd, out):
        """the reconnect: 'Previous WPD session ended. Reopening for status only. Saved <old run>', then the
        fresh run folder and status. -> (fresh status text, old run folder) or (None, None)."""
        if RECONNECT_MARK not in out:
            return None, None
        head, tail = out.split(RECONNECT_MARK, 1)
        saved = re.search(r'Saved (.+)', tail)
        self.reconnects.append(dict(time=time.time(), cmd=cmd, previous=saved.group(1).strip() if saved else None))
        return tail.replace(NOT_SENT_AFTER_RECONNECT, '').split('\n', 1)[-1], (saved.group(1).strip() if saved else None)

    def status(self):
        rc, out, _ = self.run('status')
        tail, _old = self._reconnect_tail('status', out)
        self.reconnected = tail is not None
        if rc == 1 and OWNER_ELSEWHERE in out:              # the link is fine: another helper holds the camera
            line = [l for l in out.strip().splitlines() if OWNER_ELSEWHERE in l][-1].replace('STOP ', '', 1)
            raise Refused(line if 'Nothing was sent' in line else line + ' Nothing was sent to the camera.', sent=False)
        if rc not in (0, 2) or any(mark in out for mark in LOST_MARKS):
            raise LinkLost((out.strip().splitlines() or ['status unanswered'])[-1])
        return parse_status_text(tail if tail is not None else out)

    # -- screen: the helper's own snap / screen_id / wait_change

    def snap(self, record=True):
        """The helper's snap takes no argument and prints the screen.png it saved in its run folder (each snap
        also keeps the raw planes there, about 1.3 MB). The file: run folder/osd-<hex>/screen.png."""
        from PIL import Image
        if 'snap' not in self._caps:
            raise Refused('This build has no screen read.', sent=False)
        _, body = self.call('snap')
        saved = SAVED_LINE.search(body)
        root = self.extra.get('run_folder')
        if not saved or not root:
            raise RuntimeError('No screen receipt in the snap reply')
        path = Path(saved.group(3).strip()).resolve(strict=True)
        if (path.parent.parent != Path(root).resolve(strict=True) or path.name != 'screen.png'
                or not re.fullmatch(r'osd-[0-9a-f]{32}', path.parent.name)):
            raise RuntimeError('Unexpected screen location %s' % path)
        with Image.open(path) as im:
            img = im.convert('RGB')
        read_ms = None
        try:                                            # the camera's own read time for this capture
            read_ms = json.loads((path.parent / 'screen.json').read_text(encoding='utf-8')).get('read_ms')
        except (OSError, ValueError):
            pass
        if not record and (self.spool is not None or not notes.on()):
            path = self._spool(path)
        return dict(lv=None, layers=[], image=img, screen=int(saved.group(1), 16), page=int(saved.group(2)),
                    frame=None, path=str(path), read_ms=read_ms)

    def _spool(self, png, keep=False):
        """A mirror snapshot's folder (screen.png, the raw planes, screen.json: about 1.3 MB) moves from the
        helper's run folder on C: to the mirror spool on D:, under the run folder's name. Moved, never deleted;
        the helper never reads an osd- folder again. -> the moved screen.png (or the original if the move failed).
        live frames (frames-<hex>/<10 digits>.jpg and frames.jsonl, about 40 KB each) move the same way."""
        src = png.parent
        if not (keep or notes.on()) and re.fullmatch(r'(frames|osd)-[0-9a-f]{32}', src.name):
            self._drop(src)
            return png
        dest = self.spool / src.parent.name / src.name
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            return dest / png.name
        except OSError:
            return png

    @staticmethod
    def _drop(folder):
        """Detailed notes off: a shown preview is not kept. A stream keeps its summary.json and reads.jsonl (frame rate,
        gaps, button and redraw events); its pictures go. Photos are never here: they are in the photo folder."""
        stream = (folder / 'summary.json').exists()
        for f in list(folder.iterdir()):
            try:
                if f.is_dir():
                    shutil.rmtree(str(f))
                elif not stream or f.name not in ('summary.json', 'reads.jsonl'):
                    f.unlink()
            except OSError:
                pass
        if not stream:
            try:
                folder.rmdir()
            except OSError:
                pass

    def live_jpeg(self, record=False, decode=True, fast=False, extra=()):
        """'frame': one 640x480 live-view JPEG through the same owner: the file sits in <run folder>/frames-<32 hex>/<10 digits>.jpg and decodes to 640x480.
        -> dict(image RGB, jpeg bytes, id, path). Raises Refused / LinkLost / RuntimeError (a STOP) like call().
        decode=False (the mirror's fetch thread): only the helper call and the location check -> dict(id, path,
        record); live_load() then reads, decodes and spools it on the render thread, off the camera link."""
        if 'frame' not in self._caps:
            raise Refused('This build has no live view.', sent=False)
        _, body = self.call('frame', *(('--fast',) if fast else ()), *extra)
        saved = FRAME_LINE.search(body)
        root = self.extra.get('run_folder')
        if not saved or not root:
            raise RuntimeError('No frame receipt in the frame reply')
        path = Path(saved.group(1).strip())
        root = Path(root)
        if (path.parent.parent != root
                or not re.fullmatch(r'frames-[0-9a-f]{32}', path.parent.name)
                or not re.fullmatch(r'[0-9]{10}\.jpg', path.name)):
            path, root = path.resolve(strict=True), root.resolve(strict=True)   # the slow, exact check (a stat)
            if (path.parent.parent != root or not re.fullmatch(r'frames-[0-9a-f]{32}', path.parent.name)
                    or not re.fullmatch(r'[0-9]{10}\.jpg', path.name)):
                raise RuntimeError('Unexpected frame location %s' % path)
        item = dict(id=int(path.stem), path=str(path), record=record)
        return self.live_load(item) if decode else item

    def watch_root(self):
        """The helper's current run folder (its stream writes frames-<32 hex>/ there), or None before any reply."""
        return Path(self.run_folders[-1]) if self.run_folders else None

    def cancel_stream(self):
        """Ask the running 'stream' to end after its current pull: the helper's own cancel_stream() (one file in the
        stream's folder; no WPD request, no client lock, no camera action). -> (rc, text), or None for a helper
        without it. Never waits: the stream's own call returns with its normal summary."""
        if not self.can_cancel:
            return None
        if self._mod is not None:
            return self._mod.cancel_stream()
        r = subprocess.run([self.python, '-B', str(self.helper), 'cancel'], cwd=str(self.helper.parent),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', timeout=20)
        return r.returncode, (r.stdout or r.stderr).strip()

    def ask_stream(self, items):
        """Ask the running 'stream' for reads or one OSD picture between its pulls: the helper's own ask_stream() (one
        file in the stream's folder; no WPD request, no client lock, nothing sent from here). -> (rc, text), or None
        for a helper without it."""
        if not getattr(self, 'can_ask', False):
            return None
        if self._mod is not None:
            return self._mod.ask_stream(list(items))
        args = ['osd' if i == 'osd' else i.split()[1] for i in items]
        r = subprocess.run([self.python, '-B', str(self.helper), 'ask', *args], cwd=str(self.helper.parent),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, errors='replace', timeout=20)
        return r.returncode, (r.stdout or r.stderr).strip()

    def live_stream(self, seconds, fast=False, extra=()):
        """Watch mode: the helper's own timed 'stream N' (ep7live1.py live_frames). Inside its service it pulls frames
        back to back for N s (1-90), writing <10 digits>.jpg and one frames.jsonl row per frame into
        <run folder>/frames-<32 hex>/, then misses.jsonl (clean misses) and summary.json. The call returns after N s,
        or sooner after cancel_stream(). -> dict(folder, summary, line). Raises Refused / LinkLost / RuntimeError like call()."""
        if 'stream' not in self._caps:
            raise Refused('This build has no stream.', sent=False)
        seconds = max(1, min(STREAM_MAX, int(seconds)))
        _, body = self.call('stream', str(seconds), *(('--fast',) if fast else ()), *extra)
        m = STREAM_LINE.search(body)
        root = self.extra.get('run_folder')
        if not m or not root:
            raise RuntimeError('No stream summary in the stream reply')
        folder = Path(m.group('folder').strip())
        if (folder.parent.resolve() != Path(root).resolve()
                or not re.fullmatch(r'frames-[0-9a-f]{32}', folder.name)):
            raise RuntimeError('Unexpected stream location %s' % folder)
        try:
            summary = json.loads((folder / 'summary.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            summary = {}
        return dict(folder=str(folder), summary=summary, line=m.group(0).strip(), seconds=seconds)

    def watch_spool(self, folder, keep=False):
        """A finished stream's folder (about 40 KB a frame) moves to the spool on D:, under the run folder's name.
        keep: detailed notes were on at some point while it ran, so it stays even if they are off by now.
        Moved, never deleted; the helper never reads it again. -> the new folder (or the old one if not moved)."""
        folder = Path(folder)
        if self.spool is None and (keep or notes.on()):
            return folder
        return self._spool(folder / 'summary.json', keep).parent

    def live_load(self, item, decode=True):
        """A fetched live frame: read the file the helper wrote, check it decodes to 640x480, move its folder to the
        spool on D: (never deleted). decode=False only moves it (a stale frame the mirror dropped). No camera I/O."""
        from PIL import Image
        path = Path(item['path'])
        out = dict(id=item['id'], path=str(path))
        row = frame_row(path)                         # the helper's own row: its hash of the decoded pixels, the mode
        out.update(pixels=row.get('pixels'), live_mode=row.get('live_mode'), row=row)
        if decode:
            data = path.read_bytes()
            with Image.open(io.BytesIO(data)) as pic:
                out.update(image=twin_common.fit_live(pic.convert('RGB')), jpeg=data)
        if not item.get('record') and (self.spool is not None or not notes.on()):
            out['path'] = str(self._spool(path))
        return out

    def screen_id(self):
        value, _ = self.call('screen_id')
        if isinstance(value, int):
            return value
        m = re.search(r'([0-9A-Fa-f]{4})', value)
        return int(m.group(1), 16) if m else None

    def wait_change(self, timeout, since=None):
        timeout = max(0.0, min(10.0, timeout))      # the helper takes 0..10 s
        value, _ = self.call('wait_change', '%.2f' % timeout)
        return str(value).strip().lower() == 'changed'

    def frame_key(self):
        return None


# ---------------------------------------------------------------- the engine
class Engine:
    def __init__(self, backend, hold_limit=HOLD_LIMIT_S):
        self.b = backend
        self.hold_limit = hold_limit
        self.lock = threading.RLock()
        self.letting_lock = threading.Lock()
        self.caps = tuple(backend.caps())
        self.session = None                         # latest selector-16 session block dict
        self.new_photos = 0                         # uncopied photos taken this session (either side)
        self.copy_progress = None                   # dict(done, total, name, bytes) while copying
        self.saving_text = ''                       # 'Saving...' or 'Still saving (N s). Don't switch off.'
        self.keys_down = {}
        self.letting_go = 0                          # above 0: the live picture waits, so a release never queues behind it
        self.listeners = []
        self.history = deque(maxlen=300)
        self.last_status = None
        self.last_refusal = None
        self.last_screen = None
        self.last_page = None                       # menu cursor page (receipt word 32 low byte)
        self.last_cursor = None                     # the whole word 32 (page | level << 8 | item << 16)
        self.last_jpeg = None                       # the last B hand-back's graded jpeg.json
        self.last_kept = None                       # the camera photo the last recover kept
        self.last_row = None                        # the last level-1 cursor word (names a picker's row)
        self.menu_map, self.menu_map_note = load_menu_map(load_config().get('menu_map'))
        self.settings = {}                          # SID -> last raw value read or set (get/set)
        self.pc_changes = None                      # dict(original=mode name) once the PC changed mode/exposure
        self.alert = None                           # dict(kind, text): the instruction the page shows in red
        self.heals = 0                              # automatic stop + status after a dead helper session
        self._healing = False
        self.busy_reason = None                     # set while a script owns the engine
        self.mirror_stop = None                     # the helper's STOP text after a live-mirror snap stopped it
        self.session_ended = None                   # the helper's words when the session that owned the hold ended
        self.mirror_stop_watch = False
        self.auto_armed = False                     # Watch: a STOP in this chunk is recovered once by itself (mirror)
        self.lv_fast_ok = False                     # PC-only live view: the helper takes --fast
        self.lv_pc_only = False                     # the page's choice: PC only (30 fps) or rear screen on (15 fps)
        self.lv_bound = None                        # (hold key, fast): what this hold's first live request chose
        self.lv_target = None                       # the page's target fps (None = Auto)
        self.lv_target_ok = False                   # True once a helper takes a target
        self.lv_picker = False                      # '--display' and '--fps' on every live request
        self.lv_both_proven = frozenset()           # both-screens rates above 15 proven for this profile (BOTH_PROVEN)
        self.lv_targets = TARGET_FPS                # the targets this profile offers (PROFILE_TARGETS)
        self.lv_targets_note = None                 # why some are not offered (TARGETS_HIDDEN)
        self.lv_decision = None                     # (hold key, when, the helper's decision fields)
        self.retry_lock = threading.Lock()
        self.lv_retry = self.retry_note = None     # (hold, display, target), one ordinary pull only
        self.retry_active = None
        self.lv_rate_note = None                    # the last 'fell back to Auto' line from a frame row or stream
        self._closed = False
        self._watch = threading.Thread(target=self._hold_watch, name='hold-watch', daemon=True)
        self._watch.start()

    # -- events
    def on(self, fn):
        self.listeners.append(fn)

    def emit(self, kind, **data):
        for fn in list(self.listeners):
            try:
                fn(kind, data)
            except Exception:
                pass

    def has(self, cap):
        return cap in self.caps

    def info(self):
        return dict(kind=self.b.kind, label=self.b.label, camera=CAMERA_NAME, caps=list(self.caps), build=getattr(self.b, 'build', 'mock'),
                    client=getattr(self.b, 'client_mode', 'in-process (mock)'), hand_off=getattr(self.b, 'hand_off', None),
                    live_mode=self.live_mode_info(), profile=getattr(self, 'profile_name', None),
                    stream_cancel=self.stream_cancel_ok, stream_screen_end=bool(getattr(self.b, 'screen_end', False)),
                    helper_service=(getattr(self.b, 'service_notes', None) or [None])[-1],
                    manifest=getattr(self.b, 'manifest_note', ''), helper=str(getattr(self.b, 'helper', '')))

    def _apply_session(self, info):
        """Update cached session telemetry, photo queue counter, and saving status from selector 16."""
        if not isinstance(info, dict):
            return
        self.session = dict(info)
        if 'screen' in info and info['screen'] is not None:
            self.last_screen = int(info['screen'])
        if info.get('files_saved') is not None:      # 0xFFFFFFFF (not available) shows nothing and changes nothing
            self.new_photos = int(info['files_saved'])
        if info.get('saving'):
            el = float(info.get('save_elapsed_s', 0.0))
            self.saving_text = ("Still saving (%d s). Don't switch off." % int(el)) if el >= 10.0 else 'Saving\u2026'
        else:
            self.saving_text = ''

    def snapshot(self):
        """Everything the status panel shows."""
        st = self.last_status.to_dict() if self.last_status else None
        sess = self.session
        # While a session block is available it alone says whether the camera is saving (the status copy can be old).
        saving = bool(sess.get('saving')) if sess else bool(st and st.get('phase') == 'saving')
        save_el = float(sess.get('save_elapsed_s', 0.0)) if sess and saving else 0.0
        return dict(info=self.info(), status=st, connected=bool(st and st.get('held')),
                    session=sess, new_photos=self.new_photos, saving=saving,
                    saving_elapsed=save_el, saving_text=self.saving_text if saving else '',
                    copy_progress=self.copy_progress,
                    keys_down=sorted(self.keys_down),
                    last_refusal=self.last_refusal, busy=self.busy_reason, page=self.last_page,
                    cursor=self.last_cursor,
                    screen=self.last_screen, screen_label=screen_label(self.last_screen, self.last_page),
                    jpeg=self.last_jpeg, settings={str(k): v for k, v in dict(self.settings).items()},
                    exposure={str(k): exposure_label(k, v) for k, v in dict(self.settings).items()
                              if k in EXPOSURE and str(v).lstrip('-').isdigit()},
                    pc_changes=self.pc_changes, alert=self.alert, heals=self.heals,
                    kept=self.last_kept,
                    menu_label=self.menu_label(), menu_danger=self.menu_danger(), menu_map=self.menu_map_note)

    def menu_label(self):
        """Display names for the menu cursor ('Shooting Menu 2 › Bracketing › On'), or None."""
        if self.menu_map is None or self.last_screen != 0x1102 or not self.last_cursor:
            return None
        return self.menu_map.describe(self.last_cursor, self.last_row)

    def menu_danger(self):
        if self.menu_map is None or self.last_screen != 0x1102 or not self.last_cursor:
            return None
        return self.menu_map.danger_row(self.last_cursor, self.last_row)

    def _row_seen(self):
        if self.last_cursor and (int(self.last_cursor) >> 8 & 255) == 1:
            self.last_row = int(self.last_cursor)

    def _set_cursor(self, word):
        """Receipt word 32 from a reply ('page %d' prints the whole word) or a mirror frame."""
        word = int(word)
        self.last_cursor = word
        self.last_page = word & 255
        self._row_seen()

    def _adopt_reconnect(self, st):
        """the helper reopened one fresh service and read status only. Take that status as the current one,
        log it, and say so. Nothing is resent."""
        note = ('Auto (helper): the old WPD session had ended; it opened one fresh service and read status only. '
                'The original command was not sent.')
        self.history.append(dict(cmd='auto-reconnect', args=[], ok=st is not None, refused=False, lost=st is None,
                                 sent=True, reason=note, text='', value=None, screen=None, screen_label=None, ms=0,
                                 time=time.time(), extra={}))
        self.emit('note', text=note)
        if st is None:
            return
        self.last_status = st
        if st.screen is not None:
            self.last_screen = st.screen
        self.last_page, self.last_cursor = st.page, st.cursor
        self._row_seen()
        if not st.held:
            self.mirror_stop = self.session_ended = None
            if not st.fault:
                self.pc_changes = None
        self.keys_down.clear() if not st.held else None
        self.alert = self._status_alert(st)
        self.emit('status', status=st.to_dict(), snapshot=self.snapshot())

    # -- core
    def _missing(self, cmd, args):
        return refused_reply(cmd, args, 'This version has no %r command.' % cmd)

    def _record(self, reply):
        self.history.append(reply.to_dict())
        if reply.ok and reply.cmd in ('release', 'recover', 'enter', 'leave'):
            self.session_ended = None
        if reply.screen is not None:
            self.last_screen = reply.screen
        if reply.extra.get('page') is not None:
            self._set_cursor(reply.extra['page'])
        if reply.extra.get('session'):
            self._apply_session(reply.extra['session'])
        if reply.extra.get('jpeg'):
            self.last_jpeg = reply.extra['jpeg']
        if reply.ok and reply.cmd in ('get', 'set') and reply.args and reply.extra.get('property') is None:
            self.settings[int(reply.args[0])] = reply.value
        text = '%s\n%s' % (reply.reason, reply.text)
        if 'live mode not on' in text:
            self.alert = dict(kind='live', text=LIVE_OFF
                              + ' (Helper: %s)' % reply.reason.strip())
        elif (not reply.ok and any(mk in text for mk in SESSION_ENDED_MARKS)
              and (self.last_status is None or self.last_status.held)):
            self.session_ended = (reply.reason or '').strip() or 'Session stopped.'
            if not self.mirror_stop:
                self.alert = dict(kind='session', text=STOP_NEXT + self.session_ended, action='status-release')
        elif (96 in current_gates(text) or RECOVER96 in text) and (reply.cmd != 'status' or gate96(self.last_status)):
            if not (reply.cmd == 'recover' and reply.ok):
                self.alert = (dict(kind='recover96', text=RECOVER96))
        elif 'gate 63,' in text or 'gate 113,' in text:
            self.alert = dict(kind='stall', text=STALL)
        elif reply.extra.get('gate') == 126:
            self.alert = dict(kind='dial', text=GATE_NOTES[126] + ' ' + self._dial_text())
        if reply.refused and (reply.cmd != 'screen_id' or (self.last_status and self.last_status.held)):   # the page asks before Connect too
            self.last_refusal = dict(time=reply.time, cmd=reply.cmd, args=[str(a) for a in reply.args],
                                     reason=reply.reason, screen=reply.screen,
                                     screen_label=screen_label(reply.screen) if reply.screen is not None else None,
                                     sent=reply.sent)
        self.emit('reply', reply=reply.to_dict())

    def _do(self, cmd, *args, refresh=None):
        if cmd not in self.caps:
            r = self._missing(cmd, args)
            self._record(r)
            return r
        with self.lock:
            t0 = time.monotonic()
            try:
                value, text = self.b.call(cmd, *args)
                extra = dict(getattr(self.b, 'extra', None) or {})
                screen = extra.pop('screen', None)
                if screen is None and cmd in ('key', 'down', 'up', 'dial', 'screen_id') and isinstance(value, int):
                    screen = value
                r = Reply(cmd, args, ok=True, value=value, text=text, screen=screen, extra=extra)
                grade = extra.get('jpeg')
                if grade is not None and not grade['ok']:
                    r.ok, r.reason = False, 'JPEG grade failed: ' + grade['reason']
            except Reconnected as exc:
                r = Reply(cmd, args, refused=True, sent=False, reason=exc.reason, text=exc.text,
                          extra=dict(reconnected=True))
                self._record(r)
                self._adopt_reconnect(exc.status)
                r.ms = (time.monotonic() - t0) * 1000
                return r
            except Refused as exc:
                r = Reply(cmd, args, refused=True, sent=exc.sent, reason=exc.reason, screen=exc.screen,
                          extra=dict(getattr(self.b, 'extra', None) or {}, gate=exc.gate))
            except LinkLost as exc:
                r = Reply(cmd, args, lost=True, reason=str(exc))
            except Exception as exc:                        # a helper STOP or an unexpected answer
                r = Reply(cmd, args, reason=str(exc))
                for note in gate_notes(str(exc)):
                    r.reason += ' ' + note
            r.ms = (time.monotonic() - t0) * 1000
            if (r.refused and cursor_unknown(r.screen or self.last_screen, self.last_cursor)
                    and self._cursor_text() not in r.reason):
                r.reason += ' ' + self._cursor_text()
            if r.refused and r.extra.get('gate') == 126:
                r.reason += ' ' + self._dial_text()
            if (r.refused and cmd in ('leave', 'release', 'shoot', 'recover') and CLOSE_ON_CAMERA not in r.reason
                    and ('Wait for the shooting screen' in r.reason or 'Blocked screen for recovery' in r.reason)
                    and MENU_OPEN not in r.reason):
                r.reason += ' ' + CLOSE_ON_CAMERA
            self._record(r)
            healed = self._heal(r) is not None
            if (not healed and (refresh if refresh is not None else (cmd in REFRESH_AFTER or self.b.cheap_status))
                    and not r.lost):
                self.status()
            return r

    def _heal(self, r):
        """'Camera session lost' or 'Previous session stopped': the old helper service still holds a dead session
        (after an unplug or lever cycle). Send 'stop', then one fresh 'status', and log both. The failed command is
        not resent; a later shoot still needs its own fresh status first. -> the fresh status Reply, or None."""
        text = '%s\n%s' % (getattr(r, 'reason', '') or '', getattr(r, 'text', '') or '')
        if not any(mark in text for mark in HEAL_MARKS) or self._healing:
            return None
        self._healing = True
        try:
            with self.lock:
                try:
                    rc, out, _ = self.b.run('stop')
                except Exception as exc:            # the helper itself did not answer: log it, read status anyway
                    rc, out = -1, str(exc)
                last = (out.strip().splitlines() or [''])[-1]
                self.heals += 1
                note = ('Auto: the old helper session was dead (%s). Sent stop (exit %d: %s), then a fresh status.'
                        % ('session lost' if 'Camera session lost' in text else 'previous session stopped', rc, last))
                self.history.append(dict(cmd='auto-stop', args=[], ok=rc == 0, refused=False, lost=False, sent=True,
                                         reason=note, text=out, value=None, screen=None, screen_label=None, ms=0,
                                         time=time.time(), extra={}))
                self.emit('note', text=note)
                st = self.status()
                self.emit('note', text='Auto: fresh status %s' % ('read' if st.ok else 'failed: ' + st.reason))
            return st
        finally:
            self._healing = False

    def _dial_text(self):
        orig = (self.pc_changes or {}).get('original')
        return ('Turn the mode dial back to %s.' % orig) if orig else 'Turn the mode dial back to where it was.' 

    def status(self):
        with self.lock:
            t0 = time.monotonic()
            try:
                st = self.b.status()
            except LinkLost as exc:
                r = Reply('status', lost=True, reason=str(exc), ms=(time.monotonic() - t0) * 1000)
                self._record(r)
                fresh = None if self._healing else self._heal(r)
                return fresh or r
            except Refused as exc:
                # refused before reaching the camera (another helper owns it): no heal, nothing sent
                quiet = not getattr(exc, 'sent', True)
                r = Reply('status', refused=quiet, sent=not quiet, reason=str(exc), ms=(time.monotonic() - t0) * 1000)
                self._record(r)
                return r
            except Exception as exc:                        # refused or unreadable: not an answer we trust
                r = Reply('status', reason=str(exc), ms=(time.monotonic() - t0) * 1000)
                self._record(r)
                return r
            if getattr(self.b, 'reconnected', False):
                self.b.reconnected = False
                self.history.append(dict(cmd='auto-reconnect', args=[], ok=True, refused=False, lost=False, sent=True,
                                         reason='Auto (helper): the old WPD session had ended; it opened one fresh '
                                         'service for this status.', text='', value=None, screen=None,
                                         screen_label=None, ms=0, time=time.time(), extra={}))
                self.emit('note', text='Auto (helper): a fresh service was opened for this status.')
            self.last_status = st
            if st.screen is not None:
                self.last_screen = st.screen
            if st.page is not None or not st.held:
                self.last_page, self.last_cursor = st.page, st.cursor
                self._row_seen()
            if st.session is not None:
                self._apply_session(st.session)
            if not st.held and not st.fault:
                self.pc_changes = None
            if not st.held:
                self.mirror_stop = self.session_ended = None
                self.session = None
                self.saving_text = ''
            self.alert = self._status_alert(st)
            r = Reply('status', ok=True, value=st, text=st.text, screen=st.screen, ms=(time.monotonic() - t0) * 1000)
            self.history.append(r.to_dict())
            self.emit('status', status=st.to_dict(), snapshot=self.snapshot())
            return r

    def _status_alert(self, st):
        if gate96(st):
            return dict(kind='recover96', text=RECOVER96)
        if 'gate 63,' in (st.fault or '') or ('gate 113,' in (st.last_refusal or '') and st.held):
            return dict(kind='stall', text=STALL)
        if self.mirror_stop and st.held and self.mirror_stop_watch and self.auto_armed:
            return dict(kind='auto', text=AUTO_RECOVER + self.mirror_stop)
        if self.mirror_stop and st.held:
            return dict(kind='mirror', text=(WATCH_STOP if self.mirror_stop_watch else MIRROR_STOP) + self.mirror_stop,
                        action='status-release')
        if st.held and self.session_ended:
            return dict(kind='session', text=STOP_NEXT + self.session_ended, action='status-release')
        if 'gate 126,' in (st.last_refusal or '') and st.held and self.pc_changes:
            return dict(kind='dial', text=GATE_NOTES[126] + ' ' + self._dial_text())
        if st.held and cursor_unknown(st.screen, st.cursor):
            return dict(kind='cursor', text=self._cursor_text(st))
        return None

    def _cursor_text(self, st=None):
        """The unknown-cursor instruction; with the camera's reason from the last status on 1102."""
        st = st or self.last_status
        reason = st.cursor_reason if st is not None and st.screen == 0x1102 else None
        return cursor_text(reason)

    # -- protocol 2: connect, hand back, session block, photo queue, shoot
    def connect(self, body_keys_live=True):
        args = () if body_keys_live else ('--no-body-shutter',)
        r = self._do('connect', *args)
        if not r.ok and not r.sent and any(m in (r.reason or '') for m in SESSION_ENDED_MARKS):
            # The old session went with the camera (battery, cable). _do has cleared it and read a fresh status, and nothing
            # was sent: one more try, so Connect works the first time.
            r = self._do('connect', *args)
        if r.ok:
            self.new_photos = 0
            if r.extra.get('session'):
                self._apply_session(r.extra['session'])
        return r

    def enter(self):
        return self.connect()

    def session_poll(self, step='poll'):
        """Read selector 16 (session block) once; renews camera countdown, updates new_photos & saving state."""
        r = self._quiet('session', step)
        if r.ok and r.extra.get('session'):
            prev = (self.new_photos, self.last_screen, self.saving_text, bool((self.session or {}).get('recording')))
            self._apply_session(r.extra['session'])
            cur = (self.new_photos, self.last_screen, self.saving_text, bool((self.session or {}).get('recording')))
            if cur != prev:
                self.emit('settings', snapshot=self.snapshot())
        return r

    def photos(self):
        """Read selector 17 photo records."""
        return self._do('photos', refresh=False)

    def get_photos(self, *, verify_reread=False, reconnect=True, on_progress=None):
        """Hand back -> copy all new photos with progress & size+decode verify -> reconnect automatically."""
        args = []
        if not reconnect:
            args.append('--no-reconnect')
        if verify_reread:
            args.append('--verify-reread')
        self.copy_progress = dict(done=0, total=max(1, self.new_photos), name='', bytes=0, active=True)
        self.emit('settings', snapshot=self.snapshot())
        if on_progress:
            on_progress(self.copy_progress)
        try:
            r = self._do('get-photos', *args)
            for p in (r.extra.get('copy_progress') or []):
                self.copy_progress = dict(p, active=True)
                if on_progress:
                    on_progress(self.copy_progress)
            if r.ok:
                self.new_photos = 0
            return r
        finally:
            self.copy_progress = None
            self.emit('settings', snapshot=self.snapshot())

    def shoot(self, *, fast=False, verify_reread=False, save_timeout=120.0):
        """Send ONE shutter press (op 3) after a fresh status read. Never repeats op 3."""
        st = self.status()
        if not st.ok:
            return st
        args = []
        if fast:
            args.append('--fast')
        if verify_reread:
            args.append('--verify-reread')
        if save_timeout != 120.0:
            args.extend(['--save-timeout', str(save_timeout)])
        return self._do('shoot', *args)

    def handback(self, *, copy_photos=False, verify_reread=False, refresh=None):
        self.release_all()
        args = []
        if copy_photos:
            args.append('--copy')
        if verify_reread:
            args.append('--verify-reread')
        r = self._do('handback', *args, refresh=refresh)
        if r.ok:
            if copy_photos:
                self.new_photos = 0
            self.session = None
            self.saving_text = ''
        return r

    def leave(self, *, copy_photos=False, verify_reread=False, defer_verify=False, refresh=None):
        return self.handback(copy_photos=copy_photos, verify_reread=verify_reread, refresh=refresh)

    def release(self):
        return self.handback(copy_photos=False)

    def recover(self):
        self.keys_down.clear()
        return self._do('recover')

    def _kept(self, r):
        """Recover after gate 96: the helper prints 'Camera shutter photo retained. Evidence saved in
        camera-photo.json' and lists the new file names when it found this generation's A baseline."""
        m = KEPT_LINE.search('%s\n%s' % (r.text or '', r.reason or ''))
        if not (r.ok and m):
            return r
        kept = dict(evidence=m.group(1).strip(), names=[], files=[])
        try:
            record = json.loads(Path(kept['evidence']).read_text(encoding='utf-8'))
            kept['files'] = list(record.get('new_files') or [])
            kept['names'] = [f.rsplit('/', 1)[-1] for f in kept['files']]
            kept['baseline'] = bool(record.get('baseline'))
        except (OSError, ValueError):
            kept['error'] = 'camera-photo.json not readable'
        r.extra['kept'] = kept
        self.last_kept = kept
        self.alert = None
        return r

    def stop(self):
        self.release_all()
        return self._do('stop')

    def shot(self, *, fast=False, verify_reread=False, save_timeout=120.0, defer_verify=False, on_stage=None, wait=True):
        """Protocol 2 single-press shot: connects if idle, sends ONE op-3 press (never repeated), shows Saving...
        only while the camera says saving, and returns straight to live view. With fast=True, copies and verifies
        immediately (automated tests)."""
        done = []
        r = self.status()
        if not r.ok:
            return r
        st = r.value
        if st.fault or st.stopped:
            return Reply('shot', ok=False, reason='Camera reports a stop: %s' % (st.fault or 'session stopped'),
                         extra=dict(steps=done))
        if not st.held:
            rc = self.connect()
            done.append('connect')
            if not rc.ok:
                rc.extra['steps'] = done
                return rc
            st = self.last_status
        if st and st.phase == 'saving':
            return Reply('shot', refused=True, sent=False, screen=st.screen, extra=dict(steps=done),
                         reason='Saving in progress; wait for saving to finish.')
        if st and st.screen is not None and st.screen != 0x0108:
            return Reply('shot', refused=True, sent=False, screen=st.screen, extra=dict(steps=done),
                         reason='Shoot requires the shooting screen (0108); current screen is %s.' % screen_label(st.screen, st.page))
        if on_stage:
            on_stage('shooting')
        args = []
        if fast:
            args.append('--fast')
        if verify_reread:
            args.append('--verify-reread')
        if save_timeout != 120.0:
            args.extend(['--save-timeout', str(save_timeout)])
        if not wait and not fast:
            args.append('--no-wait')                # the page's Shoot: one press, back to live view at once
        res = self._do('shoot', *args)
        done.append('shoot --fast' if fast else 'shoot')
        res.extra['steps'] = done
        if res.ok and on_stage:
            on_stage('live')
        elif not res.ok and on_stage:
            on_stage('idle')
        return res

    # -- keys and dials
    def _key_check(self, cmd, raw):
        name, why = key_name(raw)
        if name=='PLAY':
            return None,refused_reply(cmd,(name,),'Playback can\'t be opened over USB.',screen=self.last_screen)
        if why:
            return None, refused_reply(cmd, (raw,), why, screen=self.last_screen)
        if self.last_screen is not None and is_blocked(self.last_screen):
            return None, refused_reply(cmd, (name,), 'Screen %s is not on the PC\'s list: the PC presses nothing '
                                       'here. Stop and check Status.' % screen_label(self.last_screen),
                                       screen=self.last_screen)
        if name in ('OK', 'RIGHT') and self.last_screen == 0x1102:
            d = self.menu_danger()
            if d:
                page = self.menu_map.pages.get(int(self.last_cursor) & 255, {}).get('title', d.get('page_title', ''))
                return None, refused_reply(cmd, (name,), DANGER_TEXT % (page, d['label'], d['id'],
                                                                         d['category'] or 'blocked', d['reason']),
                                           screen=self.last_screen)
        if name == 'S1' and self.last_screen in MENU_SCREENS and cmd == 'down':
            return None, refused_reply(cmd, (name,), S1_TAP_ONLY, screen=self.last_screen)
        if self.last_screen is not None and not permitted(self.last_screen, self.last_cursor, name):
            text = why_not(self.last_screen, self.last_page, name)
            if text == cursor_text():
                text = self._cursor_text()                # with the camera's reason
            return None, refused_reply(cmd, (name,), text, screen=self.last_screen)
        return name, None

    def _settled_check(self, cmd, raw):
        """_key_check, but a screen number that is old or still opening gets a fresh read first. Without live view nothing
        else refreshes it, so a script's next key would be refused although the screen had long finished opening [camera]."""
        name, bad = self._key_check(cmd, raw)
        if not bad or self.last_screen is None or key_name(raw)[0] in (None, 'PLAY'):
            return name, bad
        def opening():
            if self.last_screen == 0x1102 and not self.last_cursor:      # the highlight is moving: the row reads 0 for about 0.1 s [camera]
                return True
            return self.last_screen in (0x1101, 0x0104) or screen_info(self.last_screen)[1] == 'opening'
        deadline = time.monotonic() + ((.8 if self.last_screen == 0x1102 else 2.5) if opening() else 0)
        while True:
            before = self.last_screen
            time.sleep(.15 if opening() else 0)         # the app's live view may refresh it by itself
            if self.last_screen == before and not self.status().ok:
                return name, bad
            name, bad = self._key_check(cmd, raw)
            if not bad or not opening() or time.monotonic() >= deadline:
                return name, bad

    def key(self, raw, ms=100):
        name, bad = self._settled_check('key', raw)
        if bad:
            self._record(bad)
            return bad
        ms = max(20, min(int(ms), int(self.hold_limit * 1000) - 500))
        if name == 'S1' and self.last_screen in MENU_SCREENS and ms > 150:
            r = refused_reply('key', (name, ms), S1_TAP_ONLY, screen=self.last_screen)
            self._record(r)
            return r
        return self._do('key', name, ms)

    def exit_menu(self):
        return refused_reply('exit_menu', (), 'Wait for the shooting screen. Nothing sent.', screen=self.last_screen)

    def down(self, raw):
        name, bad = self._settled_check('down', raw)
        if bad:
            self._record(bad)
            return bad
        r = self._do('down', name)
        if r.ok:
            self.keys_down[name] = time.monotonic()
        return r

    def up(self, raw):
        name, why = key_name(raw)
        if name == 'PLAY':
            r = refused_reply('up', (name,), 'Playback can\'t be opened over USB.', screen=self.last_screen)
            self._record(r)
            return r
        if why:
            r = refused_reply('up', (raw,), why)
            self._record(r)
            return r
        r = self._do('up', name)
        self.keys_down.pop(name, None)
        return r

    def let_go(self, name):
        """Up for a key this PC holds, ending a running live view stream first (it can last 30 s)."""
        done = threading.Event()
        with self.letting_lock:
            self.letting_go += 1

        def cut():                                  # the stream holds the link, so ask until the release is through
            while not done.wait(.1):
                self.cancel_stream()
        if self.stream_cancel_ok:
            threading.Thread(target=cut, name='let-go', daemon=True).start()
        try:
            return self.up(name)
        finally:
            done.set()
            with self.letting_lock:
                self.letting_go -= 1

    def release_all(self):
        """Up for every key this PC pressed (leave, stop, recover, exit, Ctrl-C, page closed)."""
        out = []
        for name in list(self.keys_down):
            out.append(self.let_go(name))
        return out

    def _hold_watch(self):
        while not self._closed:
            time.sleep(.2)
            for name, t in list(self.keys_down.items()):
                if time.monotonic() - t > self.hold_limit - .5:
                    self.emit('note', text='PC hold limit: releasing %s' % name)
                    self.let_go(name)

    def dial(self, which, n):
        which = str(which).lower()
        n = int(n)
        if which not in ('front', 'rear') or not n:
            r = refused_reply('dial', (which, n), 'Dial must be front or rear, with a non-zero step count.')
            self._record(r)
            return r
        if self.last_screen is not None and not dials_permitted(self.last_screen):
            r = refused_reply('dial', (which, n), 'Dials work only on the shooting screen or the Super Control '
                              'Panel; the camera shows %s.' % screen_label(self.last_screen, self.last_page),
                              screen=self.last_screen)
            self._record(r)
            return r
        r = None
        left = n
        while left:
            step = max(-DIAL_STEP_MAX, min(DIAL_STEP_MAX, left))
            r = self._do('dial', which, step)
            if not r.ok:
                return r
            left -= step
        return r

    # -- settings and mode
    def get(self, sid):
        try:
            sid_n = int(sid)
        except (TypeError, ValueError):
            sid_n = None
        if sid_n not in SIDS:
            r = refused_reply('get', (sid,), 'Readable: %s.' % ', '.join('%d %s' % kv for kv in SIDS.items()))
            self._record(r)
            return r
        return self._do('get', sid_n, refresh=False)

    def _note_original(self):
        """Before the PC's first mode or exposure change in a hold, read SID 24: the mode to turn the dial back to
        if gate 126 refuses the hand-back."""
        if self.pc_changes is None:
            r = self._do('get', 24, refresh=False)
            orig = MODE_NAMES.get(int(r.value)) if r.ok and str(r.value).isdigit() else None
            self.pc_changes = dict(original=orig)

    def set(self, sid, value):
        """SIDs 3/4/6 (aperture, shutter, ISO) to an exact standard property value from the release's property tables. The
        helper sends the table index and checks the camera's raw scalar; the engine then reads the SID back with
        get. The camera keeps the originals and restores them exactly on hand-back."""
        try:
            sid_n, val_n = int(sid), int(value)
        except (TypeError, ValueError):
            sid_n = val_n = None
        if sid_n in EXPOSURE:
            if val_n not in EXPOSURE[sid_n]:
                r = refused_reply('set', (sid, value), 'Setting %d only takes these values: %s.' % (sid_n, ', '.join(str(x) for x in EXPOSURE[sid_n])))
                self._record(r)
                return r
            self._note_original()
            r = self._do('set', sid_n, val_n)
            if r.ok:
                want = EXPOSURE[sid_n][val_n][1]
                if r.value != want:
                    r.ok, r.reason = False, 'Raw scalar %s, wanted %s. Not retried.' % (r.value, want)
                    return r
                back = self._do('get', sid_n, refresh=False)       # the grouped read, as on the camera test
                r.extra.update(readback=back.value if back.ok else None,
                               label=exposure_label(sid_n, back.value) if back.ok else None)
                if not back.ok:
                    r.reason = 'Set verified by the camera; the read-back get failed: %s' % back.reason
            return r
        r = refused_reply('set', (sid, value), 'From the PC only aperture (3), shutter speed (4) and ISO (6) can be changed. '
                          'The other settings are read only.')
        self._record(r)
        return r

    def mode(self, m):
        """Always refused: the mode is chosen with the dial on the camera. Nothing is sent."""
        r = refused_reply('mode', (str(m).strip().upper(),), MODE_OFF, screen=self.last_screen)
        self._record(r)
        return r

    # -- screen
    def screen_id(self):
        if self.has('screen_id'):
            r = self._do('screen_id', refresh=False)
            return r.value if r.ok else None
        r = self.status()
        return r.value.screen if r.ok else None

    def frame_key(self):
        return self.b.frame_key() if hasattr(self.b, 'frame_key') else None

    def wait_change(self, timeout=2.0, since=None):
        if self.has('wait_change') and self.has('screen_id'):
            before = self.screen_id()               # status only; wait_change reads the OSD (selector 0)
            if not osd_safe(before, self.last_cursor):
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    time.sleep(.25)
                    if self.screen_id() != before:
                        return True
                return False
        if self.has('wait_change'):
            try:
                if self.b.thread_safe:
                    return self.b.wait_change(timeout, since)
                deadline = time.monotonic() + timeout   # short slices, so commands are never starved
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        return False
                    with self.lock:
                        if self.b.wait_change(min(left, .3), since):
                            return True
            except Exception:                        # not held, lost or unreadable: no change seen
                return False
        before = self.screen_id()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(.25 if self.has('screen_id') else 1.0)
            if self.screen_id() != before:
                return True
        return False

    def wait_screen(self, sid, timeout=3.0):
        deadline = time.monotonic() + timeout
        while True:
            cur = self.screen_id()
            if cur == sid:
                return True, cur
            left = deadline - time.monotonic()
            if left <= 0:
                return False, cur
            self.wait_change(min(left, 1.0))

    def page(self):
        """The menu cursor page (receipt word 32) from a fresh status; None when not held."""
        r = self.status()
        return r.value.page if r.ok else None

    def wait_page(self, page, timeout=3.0):
        deadline = time.monotonic() + timeout
        while True:
            cur = self.page()
            if cur == page:
                return True, cur
            left = deadline - time.monotonic()
            if left <= 0:
                return False, cur
            self.wait_change(min(left, 1.0))

    # -- the live mirror's calls (mirror.py). Quiet: a successful tick leaves no history line; failures are kept.
    def _quiet(self, cmd, *args):
        if cmd not in self.caps:
            return Reply(cmd, args, refused=True, sent=False, reason='This build has no %s.' % cmd)
        with self.lock:
            t0 = time.monotonic()
            try:
                value, text = self.b.call(cmd, *args)
                extra = dict(getattr(self.b, 'extra', None) or {})
                screen = extra.pop('screen', None)
                if screen is None and cmd == 'screen_id' and isinstance(value, int):
                    screen = value
                r = Reply(cmd, args, ok=True, value=value, text=text, screen=screen, extra=extra)
            except Refused as exc:
                r = Reply(cmd, args, refused=True, sent=exc.sent, reason=exc.reason, screen=exc.screen,
                          extra=dict(gate=exc.gate))
            except LinkLost as exc:
                r = Reply(cmd, args, lost=True, reason=str(exc))
            except Exception as exc:                        # a helper STOP
                r = Reply(cmd, args, reason=str(exc))
            r.ms = (time.monotonic() - t0) * 1000
            r.extra['mirror'] = True
            if r.ok or r.refused:                           # a refused tick is skipped quietly (the mirror log has it)
                if r.screen is not None:
                    self.last_screen = r.screen
                if r.ok and r.extra.get('page') is not None:
                    self.last_page = r.extra['page']
                return r
            self._record(r)
            if self._heal(r) is None and not r.lost:
                self.status()
            return r

    def mirror_wait(self, timeout, since=None):
        """True (the OSD page flipped), False (no flip within timeout) or None (refused or unreadable; the helper's
        words are in self.mirror_wait_reason)."""
        self.mirror_wait_reason = ''
        if self.b.thread_safe and hasattr(self.b, 'wait_change'):
            try:
                return bool(self.b.wait_change(timeout, since))
            except Refused as exc:
                self.mirror_wait_reason = exc.reason
                return None
            except Exception as exc:
                self.mirror_wait_reason = str(exc)
                return None
        r = self._quiet('wait_change', '%.2f' % max(0.0, min(10.0, timeout)))
        if not r.ok:
            self.mirror_wait_reason = r.reason
            return None
        return str(r.value).strip().lower() == 'changed'

    def mirror_snap_safe(self, sid):
        """Protocol 2: OSD/menu screens may be read on any non-blocked screen, whichever side opened it."""
        if sid is None:
            return False
        return not is_blocked(sid)

    @property
    def snap_refuses(self):
        return bool(getattr(self.b, 'snap_refuses', False))

    def mirror_screen_id(self):
        r = self._quiet('screen_id')
        if not r.ok:
            return None
        if isinstance(r.value, int):
            return r.value
        m = re.search(r'([0-9A-Fa-f]{4})', str(r.value))
        return int(m.group(1), 16) if m else None

    def mirror_release(self):
        """Watch's wait for the release word: one status read, nothing recorded or retried -> dict(screen,
        release, selector, held, generation, nonce, fault) from the helper's 'Screen X, release R, selector S, hold H'
        line, or None (refused, lost or unreadable: the caller stops automatic restarts)."""
        with self.lock:
            try:
                st = self.b.status()
            except Exception:
                return None
        m = STATUS_RE['screen'].search(st.text or '')
        if not m:
            return None
        return dict(screen=int(m.group(1), 16), release=int(m.group(2)), selector=int(m.group(3)),
                    held=m.group(4) == '1', generation=st.generation, nonce=st.nonce, leg=st.leg, fault=st.fault or st.stopped or st.last_refusal or st.keys_held)

    def mirror_get(self, sid):
        r = self._quiet('get', sid)
        if r.ok:
            self.settings[int(sid)] = r.value
            if (int(sid) == 24 and self.pc_changes and str(r.value).isdigit()
                    and MODE_NAMES.get(int(r.value)) != self.pc_changes.get('original')):
                self.alert = dict(kind='dial', text='The camera now reads mode %s: the physical mode dial seems to '
                                  'have been turned while the PC\'s changes are active. Hand-back will be refused at '
                                  'gate 126 until it is back. %s' % (MODE_NAMES.get(int(r.value)), self._dial_text()))
            self.emit('settings', snapshot=self.snapshot())
        return r

    def mirror_frame(self):
        """-> (frame, Reply). frame is None when the snap was refused, lost or stopped; the Reply says which."""
        if not self.has('snap'):
            return None, Reply('snap', refused=True, sent=False, reason='This build has no screen read.')
        t0 = time.monotonic()
        try:
            if self.b.thread_safe:
                got = self.b.snap(record=False)
            else:
                with self.lock:
                    got = self.b.snap(record=False)
        except Refused as exc:
            return None, Reply('snap', refused=True, sent=exc.sent, reason=exc.reason, screen=exc.screen)
        except LinkLost as exc:
            r = Reply('snap', lost=True, reason=str(exc), ms=(time.monotonic() - t0) * 1000, extra=dict(mirror=True))
            self._record(r)
            self._heal(r)
            return None, r
        except Exception as exc:                            # a helper STOP: the helper session is stopped
            r = Reply('snap', reason=str(exc), ms=(time.monotonic() - t0) * 1000, extra=dict(mirror=True))
            for note in gate_notes(str(exc)):
                r.reason += ' ' + note
            self._record(r)
            if self._heal(r) is None:
                self.mirror_stop = r.reason.strip()
                self.status()
            return None, r
        if got.get('page') is not None:
            self._set_cursor(got['page'])                   # the whole word 32 ('Screen X, page N. Saved')
        if got.get('screen') is not None:
            self.last_screen = got['screen']
            kind = (self.alert or {}).get('kind')            # a menu opened or closed on the camera itself
            if cursor_unknown(got['screen'], self.last_cursor) and self.alert is None:
                self.alert = dict(kind='cursor', text=self._cursor_text())
            elif not cursor_unknown(got['screen'], self.last_cursor) and kind == 'cursor':
                self.alert = None
        image = got.get('image') or compose(got.get('lv'), got.get('layers') or [])
        return (dict(image=image, screen=got.get('screen'), page=self.last_page if got.get('page') is not None
                     else None, frame=got.get('frame'),
                     path=got.get('path'), read_ms=got.get('read_ms')),
                Reply('snap', ok=True, screen=got.get('screen'), ms=(time.monotonic() - t0) * 1000))

    # -- PC-only live view, chosen per hold
    def hold_key(self):
        """The helper binds the live-view choice to (generation, nonce, leg) of the hold (ep7live1.py live_frames)."""
        st = self.last_status
        if st is None or not st.held:
            return None
        return (st.generation, st.nonce, st.leg)

    def live_fast_now(self):
        """-> (fast, key) for the next live request. A hold whose first live request succeeded keeps its choice (the
        helper's rule: sticky; '--fast' after a both-displays start is refused); an unbound hold takes the page's choice.
        Sending '--fast' again in a PC-only hold is accepted, so a refused first request loses nothing."""
        if not self.lv_fast_ok:
            return False, None
        key = self.hold_key()
        if self.lv_picker:                          # the pair goes as --display/--fps (live_args_now)
            return False, key
        if self.lv_bound is not None and self.lv_bound[0] == key:
            return self.lv_bound[1], key
        return self.lv_pc_only, key

    def _selection(self):
        return self.hold_key(), self.lv_pc_only, self.lv_target

    def live_args_now(self):
        """Consume an explicit Retry only on the selected pair and the same hold."""
        if self.lv_picker:
            with self.retry_lock:
                choice = self._selection()
                key, pc, target = choice
                retry = self.lv_retry if self.lv_retry == choice else None
                self.lv_retry = None
                if retry:
                    self.retry_active = retry
                    self.retry_note = (retry, 'Waiting for the camera to confirm the selected display and rate.')
            args = ('--display', 'pc' if pc else 'both', '--fps', str(target or 'auto'))
            return False, args + (('--retry-pair',) if retry else ()), key, retry
        fast, key = self.live_fast_now()
        return fast, (), key, None

    def lv_observe(self, fields, key=None):
        """one decision from the helper (a frames.jsonl row, a stream summary.json, the status 'Live' line),
        kept for its hold. The camera's own word (X15), never inferred from successful pulls."""
        if not self.lv_picker or not isinstance(fields, dict) or 'requested_fps' not in fields:
            return
        self.lv_decision = (key, time.monotonic(), {k: fields[k] for k in DECISION_KEYS if k in fields})

    def lv_decision_now(self):
        """This hold's latest decision: from a live frame or stream, else the last status 'Live' line."""
        key = self.hold_key()
        if key is None:
            return None
        if self.lv_decision is not None and self.lv_decision[0] == key:
            return self.lv_decision[2]
        st = self.last_status
        m = STATUS_LIVE_RE.search((st.text if st is not None else '') or '')
        if m:
            try:
                got = json.loads(m.group(1))
            except ValueError:
                return None
            return {k: got[k] for k in DECISION_KEYS if k in got}
        return None

    def lv_retry_now(self):
        with self.retry_lock:
            choice = self._selection()
            decision = self.lv_decision_now() or {}
            if choice == self.retry_active:
                note = 'Waiting for the camera to confirm the selected display and rate.'
            elif not self.lv_picker or not choice[0] or not decision.get('fallback'):
                note = 'No Auto fallback on this hold. Nothing sent.'
            else:
                self.lv_retry = choice
                note = 'Retry queued for the next live view request.'
            self.retry_note = (choice, note)
        return self.live_mode_info()

    def _retry_result(self, retry, fields, pictures):
        if not retry:
            return
        _, pc, rate = retry
        mode = 'pc' if pc else 'both'
        label = pair_text(mode, rate)
        confirmed = (pictures and not fields.get('fallback') and fields.get('camera_request') == 2 * (rate or 0) + int(pc)
                     and fields.get('active_display') == mode and fields.get('active_fps') == (rate or 'auto')
                     and (not rate or fields.get('decided_fps') == rate))
        if confirmed:
            text = 'Camera confirmed %s.' % label
        else:
            why = 'Camera stayed on Auto' if fields.get('fallback') else 'No matching camera confirmation'
            text = ('%s for %s. Wait for card activity to finish, hand back, unplug USB, then switch off and on.'
                    % (why, label))
        with self.retry_lock:
            if self.retry_active != retry:
                return
            self.retry_active = None
            if retry == self._selection() and self.lv_retry is None:
                self.retry_note = (retry, text)

    def lv_bind(self, key, fast, why=None):
        if not self.lv_fast_ok or key is None or self.lv_picker:
            return
        if self.lv_bound != (key, fast):
            self.lv_bound = (key, fast)
            if why:
                self.emit('note', text=why)

    def set_lv_pc_only(self, on):
        with self.retry_lock:
            old = self._selection()
            self.lv_pc_only = bool(on) and self.lv_fast_ok
            if self._selection() != old:
                self.lv_retry = self.retry_note = self.retry_active = None
        return self.live_mode_info()

    def lv_experimental(self, fps, pc):
        """Both screens above 15 fps, unless the camera proved that rate for this profile (BOTH_PROVEN)."""
        return bool(fps and not pc and fps > BOTH_SAFE_FPS and fps not in self.lv_both_proven)

    def set_lv_target(self, fps):
        """The page's target fps (None = Auto). -> (info, refusal text or None). A target the helper can't take yet is
        refused here, with nothing sent, and Auto stays."""
        fps = None if fps in (None, '', 'auto', 'Auto', 0) else int(fps)
        if fps not in TARGET_FPS and self.lv_targets == TARGET_FPS:
            return self.live_mode_info(), 'Target fps must be Auto, 10, 15, 20, 25 or 30.'
        if fps not in self.lv_targets:
            offered = ', '.join(target_text(f) for f in self.lv_targets)
            return self.live_mode_info(), ('Target fps on this build: %s. Nothing was changed. %s'
                                           % (offered, self.lv_targets_note or '')).strip()
        if fps is not None and not self.lv_target_ok:
            return self.live_mode_info(), TARGET_PENDING
        with self.retry_lock:
            old = self._selection()
            self.lv_target = fps
            if self._selection() != old:
                self.lv_retry = self.retry_note = self.retry_active = None
        return self.live_mode_info(), None

    def live_mode_info(self):
        if not self.lv_fast_ok:
            return dict(available=False)
        key = self.hold_key()
        hold = self.lv_bound[1] if self.lv_bound is not None and self.lv_bound[0] == key else None
        pc = self.lv_pc_only
        targets = [dict(fps=f, label=target_text(f), available=f is None or self.lv_target_ok,
                        experimental=self.lv_experimental(f, pc)) for f in TARGET_FPS if f in self.lv_targets]
        st = self.last_status
        info = dict(available=True, picker=self.lv_picker, pc_only=pc, display='pc' if pc else 'both',
                    choice=LIVE_MODE_TEXT[pc], target=self.lv_target, target_text=target_text(self.lv_target),
                    target_label=pair_text('pc' if pc else 'both', self.lv_target), target_ok=self.lv_target_ok,
                    target_note=None if self.lv_target_ok else TARGET_PENDING, targets=targets,
                    targets_hidden=self.lv_targets_note,
                    experimental=self.lv_experimental(self.lv_target, pc),
                    hold=None if hold is None else ('pc-fast' if hold else 'both'),
                    hold_text=None if hold is None else LIVE_MODE_TEXT[hold],
                    hold_target='Auto' if hold is not None else None,     # every hold runs at Auto
                    pending=hold is not None and hold != pc,
                    fallback=self.lv_rate_note or rate_note(st.text if st is not None else None))
        if not self.lv_picker:
            return info
        # a change applies at the next live request (no new Hold); what the camera adopted comes from its X15
        dec = self.lv_decision_now()
        active = dec.get('active_display') if dec else None
        act_text = None
        if active:
            act_text = pair_text(active, dec.get('active_fps')) + (
                ' (the camera chose %d fps)' % dec['decided_fps'] if dec.get('decided_fps')
                else ' (decision not available yet)')
        fallback = None
        with self.retry_lock:
            choice = self._selection()
            note = self.retry_note[1] if self.retry_note and self.retry_note[0] == choice else None
            queued = self.lv_retry == choice or self.retry_active == choice
            if fallback and note and note.startswith('Camera confirmed'):
                note = 'Camera has fallen back to Auto again.'
        fallback, queued, note = None, False, None
        info.update(pending=False, decision=dec, active_text=act_text, retry=queued, retry_note=note,
                    requested_text=pair_text(dec.get('display'), dec.get('requested_fps')) if dec else None,
                    hold=None if not active else ('pc-fast' if active == 'pc' else 'both'),
                    hold_text=None if not active else LIVE_MODE_TEXT[active == 'pc'],
                    hold_target=None if not active else target_text(None if dec.get('active_fps') in (None, 'auto')
                                                                    else int(dec['active_fps'])),
                    fallback=fallback)
        return info

    def live_frame(self, decode=True):
        """live view for the mirror -> (frame, Reply). frame is None when refused, lost or stopped; the Reply
        says which. Never retried: the helper reads status once after a failed read and never repeats a JPEG.
        decode=False: the helper call only (the mirror's fetch thread); live_decode() does the rest elsewhere."""
        if not self.has('frame'):
            return None, Reply('frame', refused=True, sent=False, reason='This build has no live view.')
        t0 = time.monotonic()
        fast, extra, key, retrying = self.live_args_now()
        kw = dict(({'fast': True} if fast else {}), **({'extra': extra} if extra else {}))
        try:
            if self.b.thread_safe:
                got = self.b.live_jpeg(decode=decode, **kw)
            else:
                with self.lock:
                    got = self.b.live_jpeg(decode=decode, **kw)
        except Refused as exc:
            self._retry_result(retrying, {}, False)
            return None, Reply('frame', refused=True, sent=exc.sent, reason=exc.reason, screen=exc.screen,
                               extra=dict(gate=exc.gate))
        except LinkLost as exc:
            self._retry_result(retrying, {}, False)
            r = Reply('frame', lost=True, reason=str(exc), ms=(time.monotonic() - t0) * 1000, extra=dict(mirror=True))
            self._record(r)
            self._heal(r)
            return None, r
        except Exception as exc:                            # a helper STOP: the helper session is stopped
            self._retry_result(retrying, {}, False)
            r = Reply('frame', reason=str(exc), ms=(time.monotonic() - t0) * 1000, extra=dict(mirror=True))
            for note in gate_notes(str(exc)):
                r.reason += ' ' + note
            self._record(r)
            if self._heal(r) is None:
                self.mirror_stop = r.reason.strip()
                self.status()
            return None, r
        self.last_screen = 0x0108                           # the helper sends frame only from an idle 0108 hold
        self.lv_bind(key, fast)
        fields = got.get('row') or {}
        self.lv_observe(fields, key)
        self._retry_result(retrying, fields, True)
        got.update(hold=key, fast=fast)
        if got.get('live_mode') and key is not None:        # decoded here: the helper's own row says the mode
            self.lv_bind(key, got['live_mode'] == 'pc-fast')
        return got, Reply('frame', ok=True, screen=0x0108, ms=(time.monotonic() - t0) * 1000)

    def watch_root(self):
        fn = getattr(self.b, 'watch_root', None)
        return fn() if fn else None

    def watch_spool(self, folder, keep=False):
        fn = getattr(self.b, 'watch_spool', None)
        return (fn(folder, keep=True) if keep else fn(folder)) if fn else Path(folder)

    def watch_stream(self, seconds):
        """Watch mode: one helper 'stream SECONDS' -> (got, Reply). got = dict(folder, summary, line), or None when
        refused, lost or stopped; the Reply says which. The helper allows 1-90 s and offers no early end, so this holds
        the camera link for the whole chunk (a PC command waits for it). Never retried, like live_frame: inside a
        stream the helper continues only after a verified clean miss; anything else stops its session."""
        if not self.has('stream'):
            return None, Reply('stream', refused=True, sent=False, reason='This build has no stream.')
        t0 = time.monotonic()
        fast, extra, key, retrying = self.live_args_now()
        kw = dict(({'fast': True} if fast else {}), **({'extra': extra} if extra else {}))
        try:
            if self.b.thread_safe:
                got = self.b.live_stream(seconds, **kw)
            else:
                with self.lock:
                    got = self.b.live_stream(seconds, **kw)
        except Refused as exc:
            self._retry_result(retrying, {}, False)
            return None, Reply('stream', (seconds,), refused=True, sent=exc.sent, reason=exc.reason, screen=exc.screen,
                               extra=dict(gate=exc.gate))
        except LinkLost as exc:
            self._retry_result(retrying, {}, False)
            r = Reply('stream', (seconds,), lost=True, reason=str(exc), ms=(time.monotonic() - t0) * 1000,
                      extra=dict(mirror=True))
            self._record(r)
            self._heal(r)
            return None, r
        except Exception as exc:                            # a helper STOP: the helper session is stopped
            self._retry_result(retrying, {}, False)
            r = Reply('stream', (seconds,), reason=str(exc), ms=(time.monotonic() - t0) * 1000, extra=dict(mirror=True))
            for note in gate_notes(str(exc)):
                r.reason += ' ' + note
            self._record(r)
            if self._heal(r) is None:
                self.mirror_stop = r.reason.strip()
                self.mirror_stop_watch = True               # the banner the status read builds names watch mode
                self.status()
            return None, r
        if not twin_common.live_over(self.last_screen):     # its own session rows name an arrow screen; else it is 0108
            self.last_screen = 0x0108
        fields = got.get('summary') or {}
        self.lv_observe(fields, key)
        self._retry_result(retrying, fields, fields.get('frames', 0))
        mode = (got.get('summary') or {}).get('live_mode')
        self.lv_bind(key, (mode == 'pc-fast') if mode else fast)
        note = rate_note(got.get('summary') or {}, got.get('line'))
        if note:
            self.lv_rate_note = note
        return got, Reply('stream', (seconds,), ok=True, screen=0x0108, ms=(time.monotonic() - t0) * 1000)

    def live_decode(self, item, decode=True):
        """The render side of a live frame live_frame(decode=False) fetched: read, decode, spool. No helper call and
        no engine lock, so it never waits on (or delays) the camera link. The helper's row names the hold's
        live mode; if it differs from what the twin sent (the twin started mid-hold), the twin follows the helper."""
        out = self.b.live_load(item, decode)
        self.lv_observe(out.get('row') or {}, item.get('hold'))
        note = rate_note(out.get('row') or {})
        if note:
            self.lv_rate_note = note
        mode, key = out.get('live_mode'), item.get('hold')
        if mode and key is not None and key == self.hold_key():
            self.lv_bind(key, mode == 'pc-fast')
        return out

    @property
    def stream_cancel_ok(self):
        return bool(getattr(self.b, 'can_cancel', False))

    @property
    def stream_ask_ok(self):
        return bool(getattr(self.b, 'can_ask', False))

    def stream_ask(self, items):
        """Watch: ask the running stream for reads / one OSD picture between its pulls (no engine lock: the stream
        holds it). -> (rc, text), or None when the helper has no asks."""
        fn = getattr(self.b, 'ask_stream', None)
        if fn is None or not self.stream_ask_ok:
            return None
        try:
            return fn(items)
        except Exception as exc:                    # an ask never stops anything: the stream just runs on
            return 1, 'Ask failed: %s' % exc

    def watch_read(self, sid, value):
        """A read the stream served between its pulls (reads.jsonl): the same raw value 'get SID' gives."""
        self.settings[int(sid)] = value
        self.emit('settings', snapshot=self.snapshot())

    def cancel_stream(self):
        """A PC command while Watch streams: ask the stream to end after its current pull. No engine lock (the stream
        holds it until it returns). -> (rc, text), or None when the helper has no cancel."""
        fn = getattr(self.b, 'cancel_stream', None)
        if fn is None:
            return None
        try:
            return fn()
        except Exception as exc:                    # a cancel never stops anything: the stream just runs its length
            return 1, 'Cancel failed: %s' % exc

    def mirror_stopped(self, text, watch=False):
        self.mirror_stop = text
        self.mirror_stop_watch = watch                  # the banner names watch mode when a stream stopped it
        st = self.last_status
        if st is None or st.held:
            self.alert = dict(kind='mirror', text=(WATCH_STOP if watch else MIRROR_STOP) + text, action='status-release')
        self.emit('note', text='Live mirror paused: ' + text)

    def snap(self, record=True):
        """{'image': composed RGB, 'screen': id, 'page': n, 'path': saved screen.png, 'synthetic': bool}.
        record=True is the helper's own snap (it keeps screen.png and the raw planes in its run folder);
        record=False is a mirror frame, which a backend may read in memory instead (the mock does)."""
        err = None
        held = self.last_status is None or self.last_status.held
        sid = None
        if self.has('snap') and held and self.has('screen_id'):
            sid = self.screen_id()                  # status only: never an OSD read on a screen the helper can't read
            if not self.mirror_snap_safe(sid):
                return dict(image=placeholder([no_picture(sid), 'Screen word %s' % screen_label(sid),
                                               'The helper can\'t read this screen\'s picture.',
                                               'Stop streaming. Wait for shooting. Check Status before Recover.']),
                            lv=None, layers=[], screen=sid, frame=None, page=None, path=None, synthetic=True,
                            no_picture=True)
        if self.has('snap') and held:
            try:
                if self.b.thread_safe:
                    got = self.b.snap(record=record)
                else:
                    with self.lock:
                        got = self.b.snap(record=record)
            except Exception as exc:                # refused (not held), lost, or an unreadable screen
                got, err = None, str(exc)
            if got is not None:
                image = got.get('image') or compose(got.get('lv'), got.get('layers') or [])
                if got.get('screen') is not None:
                    self.last_screen = got['screen']
                if got.get('page') is not None:
                    self._set_cursor(got['page'])
                return dict(image=image, lv=got.get('lv'), layers=got.get('layers') or [], screen=got.get('screen'),
                            frame=got.get('frame'), page=got.get('page'), path=got.get('path'), synthetic=False)
        st = self.last_status
        held = bool(st and st.held)
        if not held and st is not None:
            lines = ['Camera handed back',
                     'Unplug it to use it as normal.',
                     'Press Connect to start a session.']
        else:
            lines = ['No screen picture' if self.has('snap') else 'No screen read on this build',
                     'Screen word %s' % screen_label(st.screen if st else self.last_screen),
                     'Connected: %s' % ('yes' if held else 'not checked yet'),
                     'Phase: %s' % (st.phase if st and st.phase else 'not read'),
                     'Press Connect to start a session.' if self.has('snap') and not held
                     else 'OSD only: no sensor picture.' if self.has('snap')
                     else 'The mirror needs screen read support.']
        if err:
            lines.insert(1, 'Snap: ' + err[:70])
        return dict(image=placeholder(lines), lv=None, layers=[], screen=self.last_screen, frame=None,
                    page=None, path=None, synthetic=True)

    def close(self):
        try:
            self.release_all()
        finally:
            self._closed = True


# ---------------------------------------------------------------- the Python test API (scope Q10)
class TwinError(RuntimeError):
    def __init__(self, reply):
        super().__init__('%s %s: %s' % (reply.cmd, ' '.join(map(str, reply.args)), reply.reason or 'failed'))
        self.reply = reply


class Cam:
    """cam.press/keys/half/shot/dial/snap/screen_id/wait_change/wait_screen/compare/get/set.
    Every call raises TwinError on a refusal or failure, so a test stops where it went wrong."""

    def __init__(self, engine, refs=None, out=None):
        self.e = engine
        self.refs = Path(refs) if refs else None
        self.out = Path(out) if out else None

    def _ok(self, r):
        if not r.ok:
            raise TwinError(r)
        return r

    def status(self):
        return self._ok(self.e.status()).value

    def connect(self):
        return self._ok(self.e.connect())

    def enter(self):
        return self._ok(self.e.enter())

    def handback(self, copy_photos=False):
        return self._ok(self.e.handback(copy_photos=copy_photos))

    def leave(self):
        return self._ok(self.e.leave())

    def get_photos(self, verify_reread=False):
        return self._ok(self.e.get_photos(verify_reread=verify_reread))

    def recover(self):
        return self._ok(self.e.recover())

    def press(self, name, ms=100):
        return self._ok(self.e.key(name, ms)).screen

    def keys(self, seq):
        """atx grammar: names are taps, numbers are waits in ms. "MENU 300 DOWN DOWN OK"."""
        for tok in str(seq).split():
            if tok.isdigit():
                time.sleep(int(tok) / 1000.0)
            else:
                self.press(tok)

    def half(self, ms=500):
        self._ok(self.e.down('S1'))
        try:
            time.sleep(ms / 1000.0)
        finally:
            self._ok(self.e.up('S1'))

    def shot(self):
        return self._ok(self.e.shot())

    def dial(self, which, n):
        return self._ok(self.e.dial(which, n)).screen

    def mode(self, m):
        return self._ok(self.e.mode(m)).value

    def get(self, sid):
        return self._ok(self.e.get(sid)).value

    def set(self, sid, value):
        return self._ok(self.e.set(sid, value)).value

    def snap(self, name=None):
        s = self.e.snap()
        if name and self.out:
            self.out.mkdir(parents=True, exist_ok=True)
            s['image'].save(self.out / ('%s.png' % name))
        return s['image']

    def screen_id(self):
        return self.e.screen_id()

    def wait_change(self, timeout=2.0):
        return self.e.wait_change(timeout)

    def wait_screen(self, sid, timeout=3.0):
        ok, cur = self.e.wait_screen(sid, timeout)
        if not ok:
            raise TwinError(Reply('wait_screen', (screen_label(sid),),
                                  reason='screen is %s, wanted %s' % (screen_label(cur), screen_label(sid))))
        return cur

    def page(self):
        return self.e.page()

    def wait_page(self, page, timeout=3.0):
        ok, cur = self.e.wait_page(page, timeout)
        if not ok:
            raise TwinError(Reply('wait_page', (page,), reason='cursor page is %s, wanted %s' % (cur, page)))
        return cur

    def compare(self, ref, mask=None, tol=0.02):
        """ref: an image or a reference name under refs/. Returns (passed, score, diff image)."""
        from PIL import Image
        if not hasattr(ref, 'size'):
            ref = Image.open(self.refs / ('%s.png' % ref))
        return compare(self.e.snap(record=False)['image'], ref, mask, tol)
