"""Mirror the current screen. Coordinate live JPEG batches, OSD and incoming commands under one owner."""
from __future__ import annotations

import io
import json
import os
import queue
import re
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageChops

from compose import SIZE, placeholder
import twin_common
from pc import notes
from twin_common import (CAMERA_SCREEN, MODE_NAMES, NO_PICTURE_NOTE, NOT_CAPTURED, OSD_BODY, STALE_CAPTURE,
                         is_blocked, live_over, no_picture, screen_info, screen_label, torn_safe)


MENU_NOTE = 'Menu open on the camera. Live view returns when it closes.'
BLOCKED_NOTE = 'Blocked screen open on the camera; PC keys wait until it closes.'
BUTTON_NOTE = MENU_NOTE
STUCK_NOTE = ('Live view paused waiting for frames. Check Status if this persists.')
HELPER_STUCK = 'Live view is stuck in the camera'
GEOMETRY_NOTE = ('The helper refused this screen\'s picture ({why}); its session goes on. The PC shows the screen ID '
                 'and keeps polling it; the picture is tried again the next time the camera opens this screen.')
VIA_PC_S = 2.0      # a new screen ID this soon after a PC command counts as opened from the PC, else from the camera

AUTO_RECOVER_GAP = 20.0     # Watch: a STOP this soon after an automatic recover gets the banner, not another try

SHOOTING = 0x0108


def osd_mask(osd):
    """The OSD snap is drawn over black: its black is where the live picture shows through."""
    return osd.convert('L').point(lambda v: 255 if v > 10 else 0)


def draw_boxes(im, boxes):
    """The focus boxes the camera picked: left, top, right, bottom in the 640x480 picture."""
    from PIL import ImageDraw
    draw, sx, sy = ImageDraw.Draw(im), im.width / 640, im.height / 480
    for x0, y0, x1, y1 in boxes:
        draw.rectangle((round(x0 * sx), round(y0 * sy), round(x1 * sx), round(y1 * sy)), outline=(0, 255, 0), width=2)
    return im


def overlay(lv, osd, mask=None):
    """Live picture (RGB, 720x480) under the OSD snap."""
    if osd is None:
        return lv
    if osd.size != lv.size:
        osd = osd.resize(lv.size)
        mask = None
    return Image.composite(osd.convert('RGB'), lv, mask if mask is not None else osd_mask(osd))
HALT_MARKS = ('Require an idle held leg in this session', 'Session stopped',
              # the helper's client, with no live service: only status works
              'Previous session stopped or ended unexpectedly', 'No persistent session',
              # a helper from another Windows session or folder owns the camera. Each try would start a service that
              # waits 3 s and is refused; halt until a PC command or a status read instead
              'Another om-usb helper owns the camera')
# Commands that leave the camera's OSD as it was: after these, live view does not take a fresh overlay snap.
OSD_QUIET = ('status', 'get', 'screen_id', 'wait_change', 'frame', 'stream', 'snap', 'caps')
BOTH_MARK = 'Both displays selected'   # '--fast' asked after this hold's first live request chose both
BUSY_MARK = 'Frame requires this idle held leg at 0108'   # ep7live1.py live_frames(): safe(v) failed
MISS_MARK = 'Same idle hold verified'          # ep7live1.py checked_screen(): a clean miss, the hold re-checked


def blank(img, level=24, share=0.002):
    """True when (almost) nothing is drawn: under 0.2 % of pixels brighter than `level`."""
    grey = img.convert('L')
    lit = grey.point(lambda v: 255 if v > level else 0).histogram()[255]
    return lit < share * grey.width * grey.height


def same_picture(a, b):
    return a is not None and b is not None and a.size == b.size and ImageChops.difference(
        a.convert('RGB'), b.convert('RGB')).getbbox() is None


SCRIPT_RUNS = 'a script is running'
LETTING_GO = 'letting go of a key'


class LiveMirror:
    SCRIPT_EVERY = 0.5      # while a script runs: the camera's screen at most this often
    WAIT = 0.5              # one wait_change window per helper call (a PC click waits at most about this long)
    SETTLE = 0.25           # quiet time before a snap where a torn read would stop the helper session
    REFRESH_ACTIVE = 1.5    # camera route: refresh snaps while the camera is being used...
    ACTIVE_FOR = 20.0       # ...for this long after the last change seen or PC command
    REFRESH_IDLE = 10.0     # ...and this often otherwise
    SETTLE_MAX = 2.0
    IDCHECK_EVERY = 2.0
    MODE_EVERY = 3.0
    RATE_WINDOW = 5.0
    NOPIC_POLL = 0.5        # screen_id polling on a screen whose picture the helper can't read
    # The camera's own MENU button
    # gives 0108 -> 1101 -> 1102 and its exit 1102 -> 0104 -> 0108. 1101 is the camera drawing its menu (every snap
    # there was refused: "display flipped during capture" / "Display changed during snapshot") and 0104 the way out
    # (not playback). Neither shows on the rear screen. There the last picture stays and the screen is tried again
    # every TRANSIT_POLL; the no-picture card only if the camera stays on it TRANSIT_MAX.
    TRANSIT_POLL = 0.15
    TRANSIT_MAX = 2.0
    # Protocol 2: no 1.5 s / 8 s resume timers; live view returns on the first shooting-screen status
    # where picture_running is true. Selector 16 is polled ~1 Hz to renew watchdog and update photo count/saving.
    SESSION_POLL = 1.0
    SAVING_POLL = 0.25
    REL_POLL = 0.08
    READY_SECONDS = 0.0
    REPEAT_WINDOW = 0.0
    REPEAT_QUIET = 0.0
    STABLE = 0.3            # back on a readable screen: the same screen ID twice, this far apart, before a snap
    LV_RETRY = 5.0          # live view: after a refused frame, the OSD mirror for this long, then one more try
    CAMERA_SETTLE = 0.4     # Watch, the camera's own buttons: after a stream ended on a screen change, the OSD
    #                         mirror for this long before the next try on 0108 (camera: word 38 drops before 1102 shows)
    CAMERA_QUIET = 30.0     # ...and for this long a 'requires this idle held leg at 0108' refusal is that, not a fault
    OVERLAY_RETRY = 10.0    # live view: an OSD snap refused on 0108 (camera: every
    OVERLAY_RETRY_MAX = 60.0  # snap "unrecognized OSD geometry") never holds frames back: they go on without the
                            # overlay, and one more snap follows after this long, doubling up to the max while refused.
                            # The helper's frame and stream never read the OSD geometry (ep7twin.Twin.frame, osd=False).
    OVERLAY_EVERY = 2.0     # live view: one OSD snap this often for the overlay (and at once after a PC key, dial,
                            # set or mode)... The helper offers no cheap 'OSD changed since' read, so it is a time rule
    OVERLAY_IDLE = 8.0      # ...doubling up to this while the OSD snap comes back the same.
                            # On the camera: a frame 36 ms, an OSD snap 375 ms, so 1 s -> 4 s capped the page at
                            # 12.8 fps against 25.8 for frames alone. The helper serves one request at a time: a snap
                            # always pauses frames for its own length, so it is taken rarely. A screen change needs no
                            # snap to be seen: a frame is refused off 0108 and the OSD mirror follows at once.
    LV_PROVEN = 0.25        # live view: a frame fetched this recently proved the screen is 0108 (the helper's safe()
                            # test), so the timed overlay snap needs no screen ID read of its own first
    BUSY_BURST = 1.5        # live view: "Frame requires this idle held leg at 0108" on 0108 (a busy word set for a
    BUSY_PAUSE = 0.02       # moment; camera: 10 frames, about 0.2 s) is pulled again after this pause, not
                            # counted as a refusal, for this long; only a longer run backs off as a refusal
    MISS_RUN_MAX = 6        # live view: misses in a row before a miss counts as a refusal (camera: runs of up to 3)
    LV_FRESH = 1.5          # live view: a picture this recent goes under a new OSD snap
    LV_GAP = 1 / 60.0       # live view: at most 60 pulls a second (the PC's own cap; the camera is far slower)
    STAT_N = 20             # the page's live-view numbers: means over the last 20
    WATCH_SECONDS = 30      # watch mode: one helper 'stream' chunk; a PC command waits at most this long for it to end.
                            # The helper serves one request at a time, so the next stream cannot start before
                            # this one ends: longer chunks make the gap rarer (one per 30 s), they cannot hide it.
    WATCH_OSD_EVERY = 60.0  # watch mode: a cached overlay is refreshed this rarely between chunks (a PC key, dial, set
                            # or mode still refreshes it at once); no snap before every chunk
    WATCH_MAX = 90          # the helper's own range for 'stream N' is 1 to 90 s
    # The helper serves reads and one OSD picture between its pulls, about 55 ms each, the stream going
    # on:
    ASK_SETTLE = 0.6        # ...this long after a PC command that may change the OSD, or at once back from the
                            # camera's own screen: the overlay plus 3/4/6
    REDRAW_EVERY = 1.0      # the camera redrew its screen (a touched focus point): the overlay again, this often at most
    OSD_LATE = 3.0          # an asked overlay with no answer after this long is asked for again
    OSD_KEEP = 5.0          # every read torn by the camera redrawing: the last good overlay stays this long
    REDRAW_OVER = 0.12      # ...on an arrow screen (ISO, focus points): at once, so it follows the keys
    ASK_EVERY = 1.0         # ...otherwise one read this often, in turn (each value about every 3 s); a value that
    ASK_READS = (3, 4, 6)   # changed (the camera's own dials) asks for the overlay at once
    STUCK_PULLS = 30        # live view: no picture at all in this many pulls of a hold = the camera's live view is
                            # stuck (every pull a clean miss until the camera is
                            # switched off and on; a normal start misses at most 3 in a row). Then nothing more is pulled in this hold.

    def __init__(self, engine, publish=None, busy=None, log_path=None, live_view=None, pipeline=False):
        self.e = engine
        self.publish = publish or (lambda image, meta: None)
        self.busy = busy or (lambda: None)        # -> a reason while the PC is busy (a command or a script), else None
        self.log_path = Path(log_path) if log_path else None
        self.on = True
        self.paused = None                        # the helper's STOP text after a mirror snap stopped its session
        self.paused_hold = None                   # the hold (generation, nonce, leg) that STOP belonged to
        self.kicked = True
        self.last = None                          # the last shown frame: screen, page, key, image
        self.trailing = False
        self.mode_dirty = True
        self.t_script = 0.0
        self.t_mode = self.t_id = self.t_frame = self.t_active = 0.0
        self.first = False
        self.times = deque(maxlen=128)            # when frames were shown (monotonic)
        self.snap_ms = deque(maxlen=20)           # how long each snap took, end to end
        self.usb_ms = deque(maxlen=20)            # the camera's own read time, when the snap reports it
        self.log = deque(maxlen=300)
        self.counts = dict(frames=0, unchanged=0, skipped=0, refused=0, idchecks=0, modes=0, stops=0, lost=0,
                           idskips=0, transit=0)
        self.note = None
        self.nopic = None                         # the screen ID shown as "no picture", while the camera is on it
        self.snap_failed = None                   # a body-opened screen whose snap the helper refused: (sid, why)
        self.transit = None                       # (sid, since): an in-between screen (1101, 0104 after 1102)
        self._reset_pause()
        self.rel_ms = deque(maxlen=50)            # how long each of those pauses lasted
        self.settled = None                       # the last screen ID seen that was not an in-between one
        self.screens_seen = {}                    # '%04X' -> {'pc': n, 'camera': n, 'first': t}: the IDs seen
        self.t_cmd = 0.0                          # the last PC command (kick)
        self.halted = None                        # the helper refused a tick because its session stopped
        # live view (the page's "Live view" button): on by default where the build has 'frame'
        self.lv_on = engine.has('frame') if live_view is None else bool(live_view) and engine.has('frame')
        self.lv_note = None                       # why live view is not showing (the helper's refusal), else None
        self.lv_fail_at = None
        self.body_cache = None
        self.lv_img, self.lv_t = None, 0.0        # the last live picture (720x480) and when
        self.lv_osd = self.lv_mask = None         # the last OSD snap on 0108, the overlay
        self.lv_state = 'starting' if self.lv_on else 'off'
        self.lv_miss_run = 0                      # misses in a row ("Same idle hold verified")
        self.lv_miss_ms = deque(maxlen=20)
        self.osd_every = self.OVERLAY_EVERY
        self.lv_times = deque(maxlen=128)
        self.lv_ms = deque(maxlen=20)
        self.lv_id = None                         # the last live frame's ID (on some cameras: count << 8 | context tag)
        self.t_osd = 0.0
        self.osd_fail = None                      # why the last OSD snap on 0108 was refused (live view goes on)
        self.osd_next = 0.0                       # while refused: no overlay snap before this (monotonic)
        self.osd_retry = self.OVERLAY_RETRY
        self.counts.update(lv_frames=0, lv_refused=0, lv_misses=0, lv_fetched=0, lv_dropped=0, lv_bad=0, lv_busy=0,
                           lv_distinct=0, lv_repeats=0)
        # the fps the page shows counts DISTINCT decoded camera frames: the helper's own SHA-256 of each
        # decoded picture (its frames.jsonl 'pixels'), for every frame fetched, drawn or dropped (and every watch row);
        # a picture equal to the one before is a repeat, not a frame
        self.lv_distinct = deque(maxlen=512)
        self._lv_px = None
        self.state = 'starting'
        # Pipelining (the page's server): the loop thread only fetches (one helper request at a time, as ever); a
        # render thread reads, decodes, composes and publishes. One slot: a newer frame replaces one not yet drawn
        # (counted as dropped, its file still moved to the spool). pipeline=False (tests) draws inline.
        self.pipeline = pipeline
        self.osd_kick = True                      # the last kick came from a command that may change the OSD
        self.lv_fetch_t = 0.0
        self.lv_pull_t = 0.0                      # when the last pull began: LV_GAP counts from here
        self.lv_busy_t0 = None                    # live view: when the current run of busy refusals began
        self.lv_busy_run = 0
        self.lv_fetch_times = deque(maxlen=128)
        self.lv_fetch_ms = deque(maxlen=self.STAT_N)
        self.lv_render_ms = deque(maxlen=self.STAT_N)
        self.lv_overlay_ms = deque(maxlen=self.STAT_N)
        self._epoch = 0                           # bumped when live pictures must stop showing (hold ended, off...)
        self._cv = threading.Condition()
        self._slot, self._stale, self._render_thread = None, [], None
        # Watch mode: the helper's timed stream in short chunks (the page's "Watch" button; off by default)
        self.watch_on = False
        self.watch_seconds = self.WATCH_SECONDS
        self.watch_state = 'off'
        self.watch_until = None                   # while a chunk runs: when it is due to end (monotonic)
        self.watch_serial = 0                     # chunk number (a PC command's cancel ends only the chunk it saw)
        self.watch_key0 = None                    # the hold a chunk started in
        self.cancel_asked = None                  # when a PC command asked the running chunk to end (monotonic)
        self.watch_cancel_ms = deque(maxlen=20)   # from that ask to the chunk's return
        self.auto_recover = True
        self.auto_t = None                        # when it last did that
        self.cam_screen_t = None                  # when a Watch chunk last ended on the camera's own screen change
        self.ask_due = None                       # Watch with in-stream asks: when the next settle ask is due
        self.t_ask = 0.0                          # ...when the last ask went
        self.ask_rot = 0                          # ...the next rotating read (ASK_READS)
        self.ask_known = {}                       # ...the last value read per SID this hold
        self.ask_osd_pending = False              # ...an asked overlay not yet served (no second ask meanwhile)
        self.t_osd_ask = 0.0                      # ...when it was asked for
        self.osd_due, self.osd_tries = None, 0    # ...when the overlay alone is due (the AF point), and tries left
        self.body_now = (False, False, False)     # ...half press, recording, saving or exposing
        self.redrawn = False                      # ...the camera redrew its screen since the last overlay read
        self.focus = []                           # ...the focus boxes of this half press (U5e)
        self.hold_pictures = self.hold_misses = 0  # live view pictures / misses this hold (the stuck check)
        self.lv_stuck = None                      # STUCK_NOTE once this hold's live view is stuck
        self.counts.update(lv_stuck=0, rel_pauses=0)
        self.counts.update(asks=0, ask_reads=0, ask_osd=0, ask_refused=0)
        self.cam_screen = None                    # ...and the screen it reported
        self.watch_rows = deque(maxlen=256)       # when each stream frame's row appeared (PC clock): the camera rate
        self.watch_gap_ms = deque(maxlen=self.STAT_N)   # last picture of one chunk to the first of the next
        self.watch_last = None                    # the last chunk's summary.json (the helper's own count)
        self.watch_end_t = None                   # when the last chunk's last picture was shown
        self.counts.update(watch_chunks=0, watch_frames=0, watch_skipped=0, watch_misses=0, watch_pulls=0,
                           watch_cancels=0, auto_recovers=0, watch_screen_ends=0)
        self._spool_q, self._spool_thread = None, None
        self.t_session = 0.0
        self.menu_open = False
        self.saving_active = False
        self.saving_text = ''
        self.blocked_screen = None

    # -- state the page shows
    def rate(self):
        """Frames shown per second over the last 5 s (0 while the screen does not change). Counted over at least
        one second, so two quick frames don't read as 60/s."""
        now = time.monotonic()
        recent = [t for t in list(self.times) if now - t <= self.RATE_WINDOW]
        if len(recent) < 2:
            return 0.0
        return len(recent) / max(1.0, now - recent[0])

    def snap_cost(self):
        if not self.snap_ms:
            return None
        ms = sorted(self.snap_ms)
        return ms[len(ms) // 2]

    def lv_info(self):
        def per_s(times):
            now = time.monotonic()
            recent = sorted(t for t in list(times) if now - t <= self.RATE_WINDOW)
            return round((len(recent) - 1) / max(1.0, recent[-1] - recent[0]), 1) if len(recent) >= 2 else 0.0

        def mean(values):
            values = list(values)
            return round(sum(values) / len(values)) if values else None
        ms = sorted(self.lv_ms)[len(self.lv_ms) // 2] if self.lv_ms else None
        miss_ms = sorted(self.lv_miss_ms)[len(self.lv_miss_ms) // 2] if self.lv_miss_ms else None
        issue, note = None, self.lv_note
        if self.saving_active:
            issue, note = 'saving', (self.saving_text or self.e.saving_text or 'Saving\u2026')
        elif self.blocked_screen is not None:
            issue, note = 'blocked', BLOCKED_NOTE
        elif self.menu_open:
            issue, note = 'menu', MENU_NOTE
        elif self.halted and (self.rel_pause is not None or 'Check Status before continuing' in self.halted):
            issue, note = 'hold', self.halted
        return dict(available=self.e.has('frame'), on=self.lv_on, state=self.lv_state, rate=per_s(self.lv_times),
                    ms=round(ms) if ms else None, issue=issue, note=note, frames=self.counts['lv_frames'],
                    misses=self.counts['lv_misses'], miss_run=self.lv_miss_run,
                    miss_ms=round(miss_ms) if miss_ms else None, osd_every=self.osd_every,
                    last_id=self.lv_id, context=self.lv_context(),
                    fetch_rate=per_s(self.lv_fetch_times), fetch_ms=mean(self.lv_fetch_ms),
                    render_ms=mean(self.lv_render_ms), overlay_ms=mean(self.lv_overlay_ms),
                    fetched=self.counts['lv_fetched'], dropped=self.counts['lv_dropped'], pipeline=self.pipeline,
                    busy=self.counts['lv_busy'], camera_rate=per_s(self.lv_distinct),
                    distinct=self.counts['lv_distinct'], repeats=self.counts['lv_repeats'],
                    mode=self.e.live_mode_info(), mirror_on=self.on, osd_note=self.osd_fail,
                    osd_next=round(max(0.0, self.osd_next - time.monotonic())) if self.osd_fail else None,
                    watch=self.watch_info(per_s, mean))

    def watch_info(self, per_s, mean):
        last = self.watch_last or {}
        left = max(0.0, self.watch_until - time.monotonic()) if self.watch_until is not None else None
        return dict(available=self.e.has('stream'), on=self.watch_on, seconds=self.watch_seconds,
                    state=self.watch_state, streaming=left is not None, left=round(left, 1) if left is not None else None,
                    camera_rate=per_s(self.watch_rows), gap_ms=mean(self.watch_gap_ms),
                    chunks=self.counts['watch_chunks'], frames=self.counts['watch_frames'],
                    skipped=self.counts['watch_skipped'], misses=self.counts['watch_misses'],
                    pulls=self.counts['watch_pulls'], cancels=self.counts['watch_cancels'],
                    cancel_ms=mean(self.watch_cancel_ms), auto_recovers=self.counts['auto_recovers'],
                    screen_ends=self.counts['watch_screen_ends'], camera_screen=self.cam_screen,
                    asks=self.counts['asks'], ask_reads=self.counts['ask_reads'], ask_osd=self.counts['ask_osd'],
                    rel_pauses=self.counts['rel_pauses'],
                    rel_ms=round(sorted(self.rel_ms)[len(self.rel_ms) // 2]) if self.rel_ms else None,
                    last=dict(fps=last.get('fps'), frames=last.get('frames'), unique=last.get('unique'),
                              misses=last.get('misses'), attempts=last.get('attempts'),
                              max_gap=last.get('max_gap')) if last else None)

    def lv_context(self):
        """A live frame's producing context, where a camera tags its frame IDs with one. The E-P7 doesn't."""
        return None

    def info(self):
        cost = self.snap_cost()
        return dict(on=self.on, state=self.state, paused=self.paused, notes=notes.on(), rate=round(self.rate(), 1), lv=self.lv_info(),
                    snap_ms=round(cost) if cost else None, max_rate=round(1000.0 / cost, 1) if cost else None,
                    usb_ms=round(sorted(self.usb_ms)[len(self.usb_ms) // 2]) if self.usb_ms else None,
                    note=self.note, counts=dict(self.counts), last_log=self.log[-1] if self.log else None,
                    screens_seen=dict(self.screens_seen))

    def _seen(self, sid):
        """Log every screen ID seen and whether a PC command led to it (the body's MENU gives 1101, the PC's
        1102; INFO, the pickers and the Fn menu are checked the same way on the camera)."""
        if sid is not None and not self._in_between(sid):
            self.settled = sid
            self.transit = None
        if sid is None or self.last is not None and self.last.get('screen') == sid:
            return
        via = 'pc' if time.monotonic() - self.t_cmd < VIA_PC_S else 'camera'
        row = self.screens_seen.setdefault('%04X' % sid, dict(pc=0, camera=0, first=time.time()))
        row[via] += 1
        if row[via] == 1:
            self._log('screen', 'screen ID %04X first seen, opened from the %s' % (sid, 'PC' if via == 'pc' else
                                                                                   'camera body'))

    def _log(self, kind, text):
        entry = dict(time=time.time(), kind=kind, text=text)
        self.log.append(entry)
        if self.log_path is not None:
            try:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, 'a', encoding='utf-8') as f:
                    f.write('%s  %-6s %s\n' % (datetime.now().strftime('%H:%M:%S.%f')[:-3], kind, text))
            except OSError:
                pass

    def set_on(self, on):
        self.on = bool(on)
        self.kicked = True
        self._log('switch', 'live mirror %s' % ('on' if self.on else 'off'))

    def set_lv(self, on):
        """live view on or off (only where the build has 'frame'). Off also ends watch mode."""
        self.lv_on = bool(on) and self.e.has('frame')
        if not self.lv_on and self.watch_on:
            self.watch_on, self.watch_state = False, 'off'
            self._log('switch', 'watch off (live view off)')
        self.lv_note, self.lv_fail_at, self.lv_img, self.lv_miss_run = None, None, None, 0
        self._epoch += 1                          # a frame still being drawn is not shown
        self.lv_state = 'starting' if self.lv_on else 'off'
        self.kicked = True
        self._log('switch', 'live view %s' % ('on' if self.lv_on else 'off'))

    def set_watch(self, on, seconds=None):
        """Watch mode on or off (only where the build has 'stream'); on also turns live view on. A chunk already
        running on the camera runs to its end (the helper has no early end); its pictures are no longer shown."""
        if seconds is not None:
            self.watch_seconds = max(1, min(self.WATCH_MAX, int(seconds)))
        on = bool(on) and self.e.has('stream')
        if on and not self.lv_on:
            self.set_lv(True)
        self.watch_on = on
        self.watch_state = 'starting' if on else 'off'
        self._epoch += 1
        self.lv_fail_at, self.lv_note = None, None
        self.kicked = True
        self._log('switch', 'watch %s (%d s streams)' % ('on' if on else 'off', self.watch_seconds))

    def kick(self, cmd=None):
        """After a PC command (cmd: its name; 'status' for a status read): take a fresh frame at the next step.
        Live view on the shooting screen: a fresh OSD overlay snap only after a command that may change the OSD
        (a key, dial, set, mode...), not after a status read or a get."""
        self.kicked = True
        self.halted = None
        if cmd not in ('status', 'get', 'screen_id', 'caps', None):
            self.t_cmd = time.monotonic()
        self.lv_fail_at = None                    # a PC command may have cleared what refused the last frame
        self.watch_end_t = None                   # watch: the pause for a PC command is not a chunk gap
        self.t_active = time.monotonic()
        if cmd not in OSD_QUIET:
            self.osd_kick = True
            self.osd_every = self.OVERLAY_EVERY   # and may have changed the OSD
            self.ask_due = time.monotonic() + self.ASK_SETTLE   # Watch with asks: the settled overlay, in-stream

    # -- one step of the loop
    def why_waiting(self):
        e = self.e
        if getattr(e, 'letting_go', 0):              # first: a key is being released, and nothing may get in its way
            return LETTING_GO
        if not self.on and not self.lv_on:           # live mirror off: live view (if on) still runs, without OSD reads
            return 'mirror off'
        if not e.has('snap'):
            return 'this build has no screen read'
        st = e.last_status
        if st is None or not st.held:
            return 'not held'
        if self.paused and e.hold_key() != self.paused_hold:
            # a new hold since the STOP (Status, then Release or Recover, then Hold): the pause belonged to the old

            self._log('resume', 'a new hold since the stop (%s); mirror resumed' % self.paused)
            self._reset_hold()
        if self.paused:
            return 'paused after a helper stop'
        if st.fault or st.stopped:
            return 'camera reports a stop'
        if self.halted:
            return 'helper session stopped'
        if e.keys_down and not (set(e.keys_down) == {'S1'}):   # a half press keeps live view, so focus shows
            return 'a PC key is down'
        return self.busy() or e.busy_reason or None

    def _reset_hold(self):
        """The hold ended (or a new one began): forget its frames and its STOP."""
        self.last, self.trailing, self.paused, self.kicked, self.nopic = None, False, None, True, None
        self.paused_hold = self.body_cache = None
        self.transit = self.settled = None
        self._reset_pause()
        if self.lv_img is not None or self.lv_osd is not None:
            self._epoch += 1                      # a frame still being drawn is not shown over the status card
        self.lv_osd = self.lv_mask = self.lv_img = None
        self.osd_kick = True
        self.ask_due, self.ask_known, self.ask_osd_pending = None, {}, False
        self.osd_due, self.osd_tries, self.body_now = None, 0, (False, False, False)
        self.focus, self.redrawn = [], False
        self.hold_pictures = self.hold_misses = 0
        self.lv_stuck = None
        self.t_session = 0.0
        self.menu_open = False
        self.saving_active = False
        self.saving_text = ''
        self.blocked_screen = None

    def _session_tick(self, step_name='mirror'):
        """Protocol 2 (~1 Hz selector-16 session poll): renews watchdog, updates new_photos & saving state,
        pauses live view cleanly on menu/saving/blocked, and resumes immediately on first picture_running status."""
        now = time.monotonic()
        interval = self.SAVING_POLL if self.saving_active else self.SESSION_POLL
        need = (self.t_session == 0.0 or now - self.t_session >= interval
                or self.kicked or self.menu_open or self.saving_active or self.blocked_screen is not None)
        if not need:
            return None
        r = self.e.session_poll(step=step_name)
        self.t_session = time.monotonic()
        if r.lost:
            self.counts['lost'] += 1
            self._log('lost', r.reason)
            self.state = self.lv_state = 'camera session lost'
            return 'lost'
        if not r.ok:
            if any(m in (r.reason or '') for m in HALT_MARKS):
                self.halted = r.reason.strip()
                self.state = 'helper session stopped'
            return 'skip'
        sess = self.e.session or {}
        if not sess.get('session_on'):
            self._reset_hold()
            self.state = 'not held'
            return 'wait'
        sid = sess.get('screen')
        saving = bool(sess.get('saving'))
        pic_running = bool(sess.get('picture_running'))
        if saving and not (pic_running and sid == SHOOTING and self.lv_on and self.watch_on and self.e.has('stream')):
            self.saving_active = True
            self.saving_text = self.e.saving_text or 'Saving\u2026'
            self.menu_open = False
            self.blocked_screen = None
            self.state = self.lv_state = self.watch_state = 'saving'
            time.sleep(self.SAVING_POLL)
            return 'idle'
        self.saving_active = False
        self.saving_text = ''
        if sid is not None and is_blocked(sid):
            self.blocked_screen = sid
            self.menu_open = False
            self.lv_osd = self.lv_mask = None
            self._epoch += 1
            self.lv_state = self.watch_state = 'blocked screen'
            out = self._no_picture(sid, 'blocked screen')
            time.sleep(self.NOPIC_POLL)
            return out
        self.blocked_screen = None
        over = live_over(sid) and self.lv_on and self.watch_on and self.e.has('stream')
        if over and self.kicked:                      # a PC key on an arrow screen: its new look, inside the stream
            self.kicked = self.osd_kick = False
            self.osd_due, self.osd_tries = time.monotonic(), 3
        if sid is not None and sid != SHOOTING and not over:
            was_menu = self.menu_open and self.last is not None and self.last.get('screen') == sid
            self.menu_open = True
            # Never composite an old menu OSD over live view later.
            self.lv_osd = self.lv_mask = None
            self._epoch += 1
            self.nopic = None
            self.lv_state = self.watch_state = 'menu open'
            if not was_menu or self.kicked or (time.monotonic() - self.t_frame >= self.NOPIC_POLL):
                self.kicked = False
                self.osd_kick = False
                if self.last is None or self.last.get('screen') != sid:
                    self.last = dict(screen=sid, page=self.e.last_page, key=None, image=None)
                if self.on:
                    out = self._snap('menu screen')
                    if out == 'frame':
                        return 'frame'
            time.sleep(0.15)
            return 'idle'
        # Back on shooting screen (0108): clear menu flag and NEVER reuse an old menu image as overlay!
        if self.menu_open or (self.last is not None and self.last.get('screen') != SHOOTING):
            self.menu_open = False
            self.lv_osd = self.lv_mask = None
            self.nopic = None
            self.transit = None
            self.rel_pause = None
            self.last = dict(screen=SHOOTING, page=self.e.last_page, key=None, image=None)
            self.ask_due = time.monotonic()
            self.t_osd = 0.0
            self.kicked = False
            self.osd_kick = False
        if not pic_running and not over:
            self.lv_state = 'waiting for live view'
            time.sleep(0.08)
            return 'idle'
        return None

    def step(self):
        """-> 'wait' (nothing to do now), 'frame', 'idle', 'skip', 'miss' (live view: pull again at once), 'stopped'
        or 'lost'."""
        if self.notice_hold is not None and self.notice_hold != self.e.hold_key():
            self._reset_hold()
        why = self.why_waiting()
        if why:
            if why == 'not held':
                self._reset_hold()
            self.state = why
            if why == LETTING_GO:
                time.sleep(.03)
                return 'idle'
            return self._script_view() if why == SCRIPT_RUNS else 'wait'
        if self.e.has('session'):
            done = self._session_tick('mirror')
            if done is not None:
                return done
        quiet = (self.kicked and not self.osd_kick and self.lv_on and self.last is not None
                 and self.last.get('screen') == SHOOTING and (self.lv_osd is not None or self.osd_fail is not None)
                 and self.nopic is None and self.lv_fail_at is None)
        if quiet:                                     # live view: a status read or a get leaves the OSD alone
            self.kicked = False
        if self.last is None or self.kicked:
            self.kicked = False
            self.osd_kick = False
            st = self.e.last_status
            if (self.last is None and self.lv_on and self.watch_on and self.e.has('stream')
                    and self.e.stream_ask_ok and st is not None and st.screen == SHOOTING and not st.fault):
                # Start live view immediately on a fresh 0108 hold; fetch initial OSD and mode inside the stream.
                self.last = dict(screen=SHOOTING, page=self.e.last_page, key=None, image=None)
                self.ask_due = time.monotonic()
            else:
                if not self.on or (self.lv_on and self.osd_fail is not None and time.monotonic() < self.osd_next):
                    # mirror off, or the OSD snap refused on 0108 lately: the screen ID from status, no OSD read; on 0108
                    # live view takes the next tick (the first-frame snap after a Hold STOPped the helper)
                    out = self._screen_only('first frame' if self.last is None else 'after a PC command')
                    if not self.on or out != 'idle' or self.last.get('screen') == SHOOTING:
                        return out
                if self.last is None and self.e.frame_key() is not None:
                    self.last = dict(screen=self.e.last_screen, page=self.e.last_page, key=None, image=None)
                    return self._careful_snap('first frame')
                if self.last is None:                     # camera route: the hold has just begun; let the screen settle
                    self.last = dict(screen=self.e.last_screen, page=self.e.last_page, key=None, image=None)
                    self.first = True
                return self._careful_snap('first frame' if self.first else 'after a PC command')
        if self.nopic is not None:                     # no OSD reads here: the screen ID only
            return self._poll_nopic()
        if self.transit is not None:                   # an in-between screen: what follows it, at once
            return self._careful_snap('screen changing')
        if self.last and self.last.get('screen') in (0x109, 0x201, 0x401, 0x403, 0x405, 0x41d, 0x1101, 0x1102):
            # A full wait_change read is not permitted on every body panel.
            time.sleep(self.NOPIC_POLL)
            return self._careful_snap('body panel refresh')
        if self.lv_on:
            out = self._live_step()
            if out is not None:
                return out
        changed = self.e.mirror_wait(self.WAIT, since=self.last.get('key'))
        if changed is None:
            self.counts['refused'] += 1
            why = getattr(self.e, 'mirror_wait_reason', '') or 'no reason given'
            if any(m in why for m in HALT_MARKS):
                self.halted = why.strip()
                self._log('halt', 'wait_change refused (%s); nothing retried. The helper session has no held leg: '
                          'the mirror sends nothing more until a PC command or a status read.' % why.strip())
                self.state = 'helper session stopped'
                return 'skip'
            self._log('skip', 'wait_change refused or unreadable (%s); tick skipped' % why.strip())
            self.state = 'skipped a tick'
            return 'skip'
        camera_route = self.e.frame_key() is None
        if changed:
            self.t_active = time.monotonic()
            out = self._careful_snap('screen changed')
            if out == 'frame' and camera_route:
                self.trailing = True                  # camera route: a flip between two commands is not seen
            return out
        if self.trailing:
            self.trailing = False
            return self._careful_snap('trailing check')
        now = time.monotonic()
        if camera_route and torn_safe(self.last['screen'], self.last.get('page')):
            every = self.REFRESH_ACTIVE if now - self.t_active < self.ACTIVE_FOR else self.REFRESH_IDLE
            if now - self.t_frame >= every:
                return self._careful_snap('refresh')
        if now - self.t_id >= self.IDCHECK_EVERY:
            self.t_id = now
            self.counts['idchecks'] += 1
            sid = self.e.mirror_screen_id()
            if sid is not None and sid != self.last['screen']:
                self.t_active = time.monotonic()
                return self._careful_snap('screen ID now %04X' % sid)
        if self._mode_due():
            self._read_mode()
        self.counts['unchanged'] += 1
        self.state = 'screen unchanged'
        return 'idle'

    def _script_view(self):
        """While a script drives the camera: its screen, about twice a second, between the script's own commands. Read only, and only
        where a failed read can do no harm. Live view rests until the script ends. -> 'wait', 'idle', 'frame' or 'skip'."""
        e = self.e
        if not self.on or not e.has('snap'):
            return 'wait'
        if time.monotonic() - self.t_script < self.SCRIPT_EVERY:
            time.sleep(.1)
            return 'idle'
        with e.lock:
            if e.keys_down or (self.busy() != SCRIPT_RUNS):
                return 'wait'
            sid, readable = self._fresh_screen()
            out = 'wait'
            if sid is not None and readable and torn_safe(sid, e.last_cursor):
                if self.last is None:
                    self.last = dict(screen=sid, page=e.last_page, key=None, image=None)
                out = self._snap('during a script')
        self.t_script = time.monotonic()
        return out if out in ('frame', 'lost', 'stopped') else 'idle'

    # -- live view
    def _live_step(self):
        """-> a step result, or None to let the OSD mirror take this tick (off 0108, or waiting to try again)."""
        if not self.e.has('frame'):
            self.lv_state = 'this build has no live view'
            return None
        if self.lv_stuck:
            return 'wait'
        now = time.monotonic()
        if self.rel_pause is not None:
            return 'idle'  # step() polls status before reaching this path
        if self.last is None or self.last.get('screen') != SHOOTING:
            if self.last is not None and self.last.get('screen') is not None:
                return self._button_pause()
            self.lv_state = 'waiting for the shooting screen'
            return None
        if self.cam_screen_t is not None and now - self.cam_screen_t < self.CAMERA_SETTLE:
            self.lv_state = "the camera's own screen"   # the OSD mirror follows it this tick
            return None
        if self.lv_fail_at is not None and now - self.lv_fail_at < self.LV_RETRY:
            self.lv_state = 'refused'
            return None
        osd_every = self.osd_every
        fast_watch = self.watch_on and self.e.has('stream') and self.e.stream_ask_ok
        if self.watch_on and self.e.has('stream') and self.lv_osd is not None:
            osd_every = max(osd_every, self.WATCH_OSD_EVERY)   # Watch: the cached overlay, no snap before each chunk
        if fast_watch and self.lv_osd is None:
            if self.on and self.ask_due is None:
                self.ask_due = now
            return self._watch()
        if self.on and (self.lv_osd is None or now - self.t_osd >= osd_every) and now >= self.osd_next:
            self.t_osd = now
            if (self.lv_osd is not None and now - self.lv_fetch_t < self.LV_PROVEN and not self.kicked
                    and torn_safe(SHOOTING, self.e.last_cursor)):
                self.counts['idskips'] += 1
                out = self._snap('overlay refresh')
            else:
                out = self._careful_snap('overlay refresh')
            refused_here = (out == 'skip' and self.osd_fail is not None and self.osd_next > now and not self.halted
                            and not self.paused and self.last is not None and self.last.get('screen') == SHOOTING)
            if not refused_here:
                return out
            # the overlay snap was refused on 0108: this tick still pulls a frame, without the overlay
        if self._mode_due() and not fast_watch:
            self._read_mode()
        if self.watch_on and self.e.has('stream'):
            return self._watch()

        # 16.7 ms after its 36 ms fetch, and Windows rounds such a sleep up to about 31 ms: frames alone ran at about
        # 15 a second. Counted from the start of the last pull, a fetch longer than LV_GAP is followed at once.
        wait = self.LV_GAP - (now - self.lv_pull_t)
        if wait > 0.002:
            time.sleep(wait)
        return self._live()

    def _live(self):
        t0 = self.lv_pull_t = time.monotonic()
        frame, r = self.e.live_frame(decode=False)
        ms = (time.monotonic() - t0) * 1000
        if frame is None:
            return self._lv_failed(r, ms)
        now = time.monotonic()
        self.lv_fetch_t = now
        self.lv_fetch_times.append(now)
        self.lv_fetch_ms.append(ms)
        self.lv_ms.append(ms)
        self.lv_id = frame['id']
        self.lv_note, self.lv_fail_at, self.lv_miss_run = None, None, 0
        self._busy_over()
        self.counts['lv_fetched'] += 1
        self.hold_pictures += 1
        self.state = self.lv_state = 'live view'
        item = dict(frame, epoch=self._epoch, fetch_ms=ms, t=now, page=self.last.get('page') if self.last else None)
        if self.pipeline:
            self._hand_off(item)
        else:
            self._render(item)
        return 'frame'

    def count_picture(self, pixels, t=None):
        """One decoded camera frame: a new picture counts towards the fps, the same picture again is a repeat."""
        if not pixels:
            return
        if pixels == self._lv_px:
            self.counts['lv_repeats'] += 1
            return
        self._lv_px = pixels
        self.counts['lv_distinct'] += 1
        self.lv_distinct.append(t if t is not None else time.monotonic())

    def _busy_over(self):
        if self.lv_busy_t0 is not None:
            self._log('busy', 'frames again after %d busy refusals in %.0f ms'
                      % (self.lv_busy_run, (time.monotonic() - self.lv_busy_t0) * 1000))
            self.lv_busy_t0, self.lv_busy_run = None, 0

    def _stop_card(self, text, returned):
        self.halted = text
        self.lv_osd = self.lv_mask = self.lv_img = self.body_cache = None
        self._epoch += 1
        img = placeholder(['Live view stopped', 'Back in MTP. Check Status before Hold.' if returned
                           else 'Check Status. Recover after saving finishes.'], title=20)
        self.publish(img, dict(screen=0x105 if returned else SHOOTING, page=None, known=True,
                               live=False, no_picture=True, note=text, reason=text))

    def _lv_failed(self, r, ms):
        """A frame (or a watch chunk) the helper refused, lost or stopped on -> a step result. Never retried."""
        if r.lost:
            self.counts['lost'] += 1
            self._log('lost', r.reason)
            self.state = self.lv_state = 'camera session lost'
            return 'lost'
        if r.refused and r.cmd in ('frame', 'stream') and HELPER_STUCK in (r.reason or ''):

            self.counts['lv_refused'] += 1
            self._set_stuck(STUCK_NOTE, 'the helper refused %s as stuck (%s)' % (r.cmd, r.reason.strip()))
            return 'idle'
        if r.refused and any(m in r.reason for m in HALT_MARKS):
            self.counts['lv_refused'] += 1
            self.halted = r.reason.strip()
            self._log('halt', 'frame refused (%s); nothing retried. The helper session has no held leg: the '
                      'mirror sends nothing more until a PC command or a status read.' % r.reason.strip())
            self.state = self.lv_state = 'helper session stopped'
            return 'skip'
        if r.refused:
            # Protocol 2: menu open, saving, or no new frame yet — inspect session block immediately, never halt.
            self.t_session = 0.0
            if r.screen not in (None, SHOOTING):
                self.lv_osd = self.lv_mask = None
            self.lv_note = None
            return 'idle'
        if (r.refused and r.cmd in ('frame', 'stream')
                and (BUTTON_NOTE in r.reason or r.extra.get('gate') == 73 or '(gate 73,' in r.reason)):
            return self._button_pause()
        if r.refused and r.screen not in (None, SHOOTING):
            # The U3b helper positively identifies safe pauses. Never turn an ownership or fault refusal
            # on another screen into an automatic restart.
            self.halted = self.lv_state = 'Hold not confirmed. Check Status before continuing.'
            self._log('halt', r.reason)
            return 'wait'
        if r.refused and BOTH_MARK in (r.reason or '') and r.cmd in ('frame', 'stream'):
            key = self.e.hold_key()
            self.e.lv_bind(key, False)
            self._log('lvmode', '%s refused (%s): this hold already shows both displays, so it stays at 15 fps; pulling '
                      'again without --fast. PC only applies from the next Hold.' % (r.cmd, r.reason.strip()))
            self.lv_state = 'live view'
            return 'miss'
        if (r.refused and BUSY_MARK in (r.reason or '') and r.screen in (None, SHOOTING) and r.cmd in ('frame', 'stream')
                and self.cam_screen_t is not None and time.monotonic() - self.cam_screen_t < self.CAMERA_QUIET):
            # just after the camera's own buttons: 0108 with word 38 still 0 (the menu opening or closing). The OSD
            # mirror follows the screen for CAMERA_SETTLE, then one more try; not a refusal, nothing else sent.
            self.cam_screen_t = time.monotonic()
            self.counts['lv_busy'] += 1
            self.lv_state = "the camera's own screen"
            if self.watch_on:
                self.watch_state = 'camera screen %s' % (self.cam_screen or '0108')
            return 'idle'
        if (r.refused and BUSY_MARK in (r.reason or '') and r.screen in (None, SHOOTING)
                and r.cmd in ('frame', 'stream')):
            now = time.monotonic()
            if self.lv_busy_t0 is None:
                self.lv_busy_t0, self.lv_busy_run = now, 0
                self._log('busy', '%s refused: the camera set a busy word for a moment (%s); pulling again every '
                          '%.0f ms for up to %.1f s, not counted as a refusal'
                          % (r.cmd, r.reason.strip(), self.BUSY_PAUSE * 1000, self.BUSY_BURST))
            if now - self.lv_busy_t0 < self.BUSY_BURST:
                self.lv_busy_run += 1
                self.counts['lv_busy'] += 1
                self.lv_state = 'live view (camera busy for a moment)'
                time.sleep(self.BUSY_PAUSE)
                return 'miss'
            r.reason = 'busy for %.1f s (%d refusals in a row). %s' % (now - self.lv_busy_t0, self.lv_busy_run,
                                                                      r.reason.strip())
            self.lv_busy_t0 = None                # a longer run: the ordinary refusal below (back off, OSD mirror)
        if r.refused and MISS_MARK in r.reason and 'Screen read failed' in r.reason:
            self.counts['lv_misses'] += 1
            self.lv_miss_run += 1
            self.hold_misses += 1
            if self._stuck_check(self.hold_misses):
                return 'idle'
            self.lv_miss_ms.append(ms)
            if self.lv_miss_run < self.MISS_RUN_MAX:
                self._log('miss', 'frame missed, %.0f ms (%d in a row): %s; next frame pulled at once'
                          % (ms, self.lv_miss_run, r.reason.strip()))
                self.lv_state = 'live view'
                return 'miss'
            r.reason = '%d misses in a row. %s' % (self.lv_miss_run, r.reason.strip())
        self.lv_img = None                        # the fallback shows the OSD alone, not a stale picture
        self._epoch += 1                          # ...and no frame still being drawn either
        self.lv_miss_run = 0
        if r.refused and any(m in (r.reason or '') for m in HALT_MARKS):
            self.counts['refused'] += 1
            self.halted = r.reason.strip()
            self._log('halt', '%s refused (%s); nothing retried. The helper session has no held leg: the mirror sends '
                      'nothing more until a PC command or a status read.' % (r.cmd, self.halted))
            self.state = self.lv_state = 'helper session stopped'
            if r.cmd == 'stream':
                self.watch_state = 'helper session stopped (Status)'
            return 'skip'
        if r.refused:
            self.counts['lv_refused'] += 1
            self.lv_note = r.reason.strip()
            self.lv_fail_at = time.monotonic()
            self.lv_state = 'refused'
            self._log('lvskip', 'live view refused (%s); the OSD mirror shows the screen, one more try in %.0f s '
                      'or after a PC command; no JPEG retried' % (self.lv_note, self.LV_RETRY))
            return self._careful_snap('live view refused')     # the camera may have left the shooting screen
        self.counts['stops'] += 1
        self.paused, self.paused_hold = r.reason, self.e.hold_key()
        reason = r.reason
        tried = False
        if r.cmd == 'stream' and self.e.auto_armed:
            tried = True
            why = self._auto_recover(r.reason.strip())
            self.e.auto_armed = False
            if why is None:
                self.state = self.lv_state = 'live view'
                self.watch_state = 'recovered'
                return 'recovered'
            self._log('stop', 'watch: no automatic recover: %s' % why)
            reason = '%s Tried once by itself: %s.' % (r.reason.strip(), why)
            st = self.e.last_status
            if st is not None and not st.held:        # recovered but not held again (or handed back meanwhile):
                self.e.mirror_stop = None             # no banner for a hold that is gone; Hold starts Watch again
                self.e.emit('note', text='Watch stopped: %s Press Hold to watch again.' % reason)
                self._reset_hold()
                self.state = self.lv_state = 'not held'
                self.watch_state = 'stopped (Hold)'
                return 'stopped'
        elif (r.cmd == 'stream' and self.auto_recover and self.auto_t is not None
              and time.monotonic() - self.auto_t < AUTO_RECOVER_GAP):
            why = 'Watch stopped again %.1f s after the last automatic recover' % (time.monotonic() - self.auto_t)
            self._log('stop', 'watch: no automatic recover: %s' % why)
            reason = '%s Not recovered by itself: %s.' % (r.reason.strip(), why)
        self.e.auto_armed = False
        self.e.mirror_stopped(reason, watch=r.cmd == 'stream')
        st = self.e.last_status
        if tried and st is not None:                  # the page had the quiet 'recovering' note: send it the banner
            self.e.emit('status', status=st.to_dict(), snapshot=self.e.snapshot())
        self._log('stop', '%s: %s. Mirror paused; nothing retried.' % ('watch' if r.cmd == 'stream' else 'live view',
                                                                     r.reason))
        self.state = self.lv_state = 'paused after a helper stop'
        if r.cmd == 'stream':
            self.watch_state = 'stopped (Recover)'
        return 'stopped'

    def _auto_recover(self, reason):
        """the recovery rules for Watch: after a STOP read status; if the camera is held and safe (the same hold, on the
        shooting screen, no fault, no key down, no camera photo, no PC command waiting), Recover, Hold again and carry
        on. Once per STOP, never within AUTO_RECOVER_GAP of the last. -> None when done, else why not (the caller then
        shows the banner). The steps go to the command log like any other; this logs the outcome."""
        from engine import gate96
        e = self.e
        now = time.monotonic()
        if self.auto_t is not None and now - self.auto_t < AUTO_RECOVER_GAP:
            return 'Watch stopped again %.1f s after the last automatic recover' % (now - self.auto_t)
        self.auto_t = now
        steps = []

        def waiting():
            return self.busy()
        if waiting():
            return 'a PC command was waiting'
        r = e.status()
        steps.append('status')
        st = e.last_status
        if not r.ok or st is None:
            return 'the status read failed (%s)' % (r.reason or 'no status').strip()
        if not st.held:
            return 'the camera is no longer held'
        if e.hold_key() != self.watch_key0:
            return 'the hold changed (generation, nonce or leg), so it is not the same hold'
        if st.screen != SHOOTING:
            return 'the camera is on %s, not the shooting screen' % screen_label(st.screen)
        if st.fault or st.keys_held or gate96(st) or 'Camera shutter activity.' in (st.text or ''):
            return 'the camera reports a fault, a held key or a camera photo'
        if 'Shutter down.' in (st.text or ''):
            return 'the camera reports a fault, a held key or a camera photo'
        if waiting():
            return 'a PC command was waiting'
        r = e.recover()
        steps.append('Recover')
        if not r.ok:
            return 'Recover was refused (%s)' % (r.reason or '').strip()
        if e.last_status is None or not e.last_status.held:
            if waiting():
                return 'a PC command was waiting (the camera is handed back; press Hold)'
            r = e.enter()
            steps.append('Hold')
            if not r.ok:
                return 'Hold was refused (%s)' % (r.reason or '').strip()
        self._reset_hold()
        self.counts['auto_recovers'] += 1
        self._log('recover', 'watch: %s; recovered by itself (%s); watch carries on' % (reason, ', '.join(steps)))
        e.emit('note', text='Watch stopped (%s). Recovered by itself: %s. Watch carries on.'
               % (reason, ' → '.join(steps)))
        return None

    # -- watch mode (the helper's timed stream, in chunks)
    def _watch(self):
        """One chunk: 'stream N' (N = watch_seconds). The call holds the camera link for N s; WatchTail shows the
        frames as the helper writes them. -> a step result."""
        root = self.e.watch_root()
        epoch = self._epoch
        try:
            before = {d.name for d in os.scandir(root) if d.name.startswith('frames-')} if root else set()
        except OSError:
            before = set()
        tail = WatchTail(self, Path(root) if root else None, before, epoch)
        tail.start()
        t0 = time.monotonic()
        self.watch_key0 = self.e.hold_key()
        self.e.auto_armed = (self.auto_recover
                             and (self.auto_t is None or t0 - self.auto_t >= AUTO_RECOVER_GAP))
        self.watch_serial += 1
        self.cancel_asked = None
        self.watch_until = t0 + self.watch_seconds
        if self.busy():                               # a PC command came in after this tick's busy check: it goes first
            self.watch_until = None                   # (set before this check, so a command after it sees the chunk
            tail.finish(None)                         # and cancels it)
            self.e.auto_armed = False
            return 'wait'
        self.watch_state = 'streaming'
        try:
            got, r = self.e.watch_stream(self.watch_seconds)
        finally:
            self.watch_until = None
            tail.finish(None)
        ms = (time.monotonic() - t0) * 1000
        if got is None:
            if r.refused and not r.lost:
                self.watch_state = 'refused' if not (r.screen is not None and r.screen != SHOOTING) else 'waiting for 0108'
            return self._lv_failed(r, ms)
        tail.finish(got['folder'])                    # anything the follower had not reached yet: the newest row
        summary = got.get('summary') or {}
        if self.watch_key0 != self.e.hold_key():
            self._reset_hold()
            return 'wait'
        self.watch_last = summary
        if summary.get('cancelled'):                  # ended early for a PC command (the helper's stream cancel)
            self.counts['watch_cancels'] += 1
            if self.cancel_asked is not None:
                self.watch_cancel_ms.append((time.monotonic() - self.cancel_asked) * 1000)
            self._log('watch', 'chunk ended early for a PC command after %.2f s (%d pictures)'
                      % (summary.get('elapsed') or 0, summary.get('frames') or 0))
        self.cancel_asked = None
        self.counts['watch_chunks'] += 1
        self.counts['watch_misses'] += int(summary.get('misses') or 0)
        self.counts['watch_pulls'] += int(summary.get('attempts') or 0)
        self.hold_misses += int(summary.get('misses') or 0)
        self.lv_note, self.lv_fail_at, self.lv_miss_run = None, None, 0
        if self.lv_stuck:
            self.watch_state = 'live view stuck'
            self.lv_state = 'stuck'
            return 'idle'
        self._busy_over()
        self.state = self.lv_state = 'live view'
        self.watch_state = 'watching'
        moved = summary.get('screen_changed')
        if moved:
            self.lv_osd = self.lv_mask = None
        if not tail.shown and not summary.get('cancelled') and not moved:
            self._log('skip', 'watch: a %d s stream showed no picture (%s)' % (self.watch_seconds, got.get('line')))
        self._spool_later(got['folder'], tail.noted)
        if moved or summary.get('saving'):
            self.counts['watch_screen_ends'] += 1
            self.lv_osd = self.lv_mask = None
            self.t_session = 0.0                  # immediately inspect session block on next tick
            return 'idle'
        if 'frames' not in summary or (not summary.get('completed', True) and not summary.get('cancelled')):
            self.halted = self.lv_state = 'Stream receipt unavailable. Check Status before continuing.'
            self._log('halt', self.halted)
            return 'wait'
        self.cam_screen_t = self.cam_screen = None
        return 'frame'

    def _reset_pause(self):
        self.rel_pause = self.ready_since = self.ready_last = None
        self.last_resume = self.notice_hold = self.paused_screen = None
        self.quiet_seconds = self.READY_SECONDS

    def _button_pause(self):
        now = time.monotonic()
        self.notice_hold = self.e.hold_key()
        if self.rel_pause is None:
            self.counts['rel_pauses'] += 1
            self.rel_pause = now
            repeated = self.last_resume is not None and now - self.last_resume < self.REPEAT_WINDOW
            self.quiet_seconds = self.REPEAT_QUIET if repeated else self.READY_SECONDS
            self._log('watch', BUTTON_NOTE)
        self.ready_since = self.ready_last = None
        self.lv_note = self.lv_fail_at = None
        self.paused_screen = None
        self.state = self.watch_state = self.lv_state = 'live view paused'
        return 'idle'

    def _release_wait(self):
        """Status only. Never count unread, stale or busy time towards readiness."""
        got = self.e.mirror_release()
        now = time.monotonic()
        key = self.e.hold_key()
        if (not got or not got['held'] or got['fault'] or key is None or key != self.notice_hold
                or (got['generation'], got['nonce'], got['leg']) != key):
            self.ready_since = self.ready_last = None
            self.halted = 'Hold not confirmed. Check Status before continuing.'
            self.state = self.watch_state = self.lv_state = self.halted
            self._log('watch', self.halted)
            return 'wait'
        if (got['screen'], got['release'], got['selector']) != (SHOOTING, 1, 2):
            if self.ready_since is not None:
                self.quiet_seconds = self.REPEAT_QUIET
            self.ready_since = self.ready_last = None
            # Keep the existing guarded overlay path for panels, never pull live JPEGs there.
            if got['screen'] != self.paused_screen:
                self.paused_screen = got['screen']
                if self.on and self.paused_screen != SHOOTING:
                    return self._careful_snap('camera panel during live pause')
        else:
            if self.ready_last is None or now - self.ready_last > 0.6:
                self.ready_since = now
            self.ready_last = now
            if now - self.ready_since >= self.quiet_seconds:
                self.rel_ms.append((now - self.rel_pause) * 1000)
                self.rel_pause = self.ready_since = self.ready_last = None
                self.cam_screen_t = self.cam_screen = None
                self.last_resume = now
                if self.last is not None and self.last.get('screen') != SHOOTING:
                    self.kicked = self.osd_kick = True
                self.paused_screen = None
                self.watch_state = 'watching'
                self.lv_state = 'live view'
                self.ask_due = now
                self.t_osd = 0.0
                self._log('watch', 'shooting screen ready for %.1f s' % self.quiet_seconds)
                return None
        time.sleep(self.REL_POLL)
        return 'idle'

    def _stuck_check(self, misses):
        """True (and the stuck note shown) when this hold has had no picture in STUCK_PULLS pulls."""
        return False

    def _set_stuck(self, text, why):
        """This hold's live view is stuck: the note shown, nothing more pulled in this hold;
        a new hold tries again."""
        if self.lv_stuck:
            return
        self.notice_hold = self.e.hold_key()
        self.lv_stuck = text
        self.state = 'live view stuck'
        self.lv_state = 'stuck'
        if self.watch_on:
            self.watch_state = 'live view stuck'
        self.lv_img = None
        self._epoch += 1
        self.counts['lv_stuck'] += 1
        self._log('stuck', '%s: %s Nothing more is pulled in this hold.' % (why, text))
        emit = getattr(self.e, 'emit', None)
        if emit is not None:
            emit('note', text=text)

    def watch_misses(self, tail):
        """WatchTail, every poll: this chunk's misses so far (misses.jsonl). A hold with no picture yet and
        STUCK_PULLS misses is stuck: the chunk is cancelled (a file; nothing else sent) and Watch does not start
        again in this hold."""
        if self.lv_stuck or self.hold_pictures or tail.shown:
            return
        path = tail.folder / 'misses.jsonl'
        try:
            size = path.stat().st_size
        except OSError:
            return
        if size == tail.miss_size:
            return
        with open(path, 'rb') as f:
            f.seek(tail.miss_size)
            data = f.read()
        complete = data.rfind(b'\n') + 1
        tail.miss_size += complete
        tail.misses += data[:complete].count(b'\n')
        if self._stuck_check(self.hold_misses + tail.misses):
            self.e.cancel_stream()

    def watch_asks(self, tail):
        """WatchTail, a chunk showing pictures, a helper with in-stream asks: take what the stream served
        (reads.jsonl), then maybe ask again. A settle ask (the overlay plus 3/4/6) when ask_due has come; otherwise one
        read every ASK_EVERY in turn. Asks are files only: nothing here talks to the camera."""
        if not getattr(self.e, 'stream_ask_ok', False):
            return
        self._ask_results(tail)
        if (tail.folder / 'ask').exists():
            return                                    # one slot: a second ask would replace the one still waiting in it
        now = time.monotonic()
        over = live_over(getattr(self.e, 'last_screen', None))      # an arrow screen: its own graphics, no settings reads
        if self.ask_osd_pending and now - self.t_osd_ask >= self.OSD_LATE:
            self.ask_osd_pending, self.redrawn = False, True
        if (self.redrawn and self.on and self.osd_due is None and not self.ask_osd_pending and not any(self.body_now)
                and now - self.t_osd >= (self.REDRAW_OVER if over else self.REDRAW_EVERY)):
            self.osd_due, self.osd_tries = now, 3
        both = not over and self.ask_due is not None and now >= self.ask_due and not any(self.body_now)      # one ask covers the two
        if self.osd_due is not None and now >= self.osd_due and not self.ask_osd_pending and not both:
            self.osd_due = None
            items = ['osd']                           # half press or let go: the AF point as the camera draws it
        elif any(self.body_now):
            return                                    # the camera refuses setting reads while its buttons are in use
        elif over:
            if self.lv_osd is not None or self.ask_osd_pending or now - self.t_ask < 0.5:
                return
            items = ['osd']                           # a run that starts on an arrow screen
        elif self.ask_due is not None and now >= self.ask_due:
            if self.lv_osd is None:
                # Fresh hold: fetch OSD first so the overlay lands on frame 2, then mode + exposure.
                items = (['osd'] if self.on and not self.ask_osd_pending else []) + ['read 24'] + ['read %d' % sid for sid in self.ASK_READS]
                self.mode_dirty = False
                self.t_mode = now
            else:
                # the reads first, the overlay last: it then shows at least what they read
                items = ([] if self.ask_osd_pending else ['read %d' % sid for sid in self.ASK_READS]) + (['osd'] if self.on else [])
            self.ask_due = None
            if not items or (self.ask_osd_pending and items == ['osd']):
                return
        elif now - self.t_ask >= self.ASK_EVERY:
            items = ['read %d' % self.ASK_READS[self.ask_rot % len(self.ASK_READS)]]
            self.ask_rot += 1
        else:
            return
        self.t_ask = now
        out = self.e.stream_ask(items)
        self.counts['asks'] += 1
        if out is not None and out[0] == 0 and 'osd' in items:
            self.ask_osd_pending, self.redrawn, self.t_osd_ask = True, False, now
            if self.osd_due is not None and self.osd_due <= now:
                self.osd_due = None
        if out is None or out[0] != 0:
            self.counts['ask_refused'] += 1
            self._log('skip', 'watch ask %s not made (%s)' % (', '.join(items), out[1] if out else 'no asks'))

    def _body_state(self, sess):
        """The camera's own buttons, from the stream's session rows. Half press: the overlay is read once focus has
        settled, so the AF point shows; again when the button is let go or the save ends. Recording: no overlay reads,
        and the old overlay goes (the page shows its own REC sign)."""
        body = (bool(sess.get('half_down')), bool(sess.get('recording')), bool(sess.get('saving') or sess.get('exposing')))
        if body == self.body_now:
            return
        was, self.body_now, now = self.body_now, body, time.monotonic()
        self.osd_tries = 3
        if body[1]:
            self.osd_due = None
            self.lv_osd = self.lv_mask = None
        elif was[1]:
            self.ask_due = now + 0.3
        elif body[2]:
            self.osd_due = None
        elif self.on:
            self.osd_due = now + (0.35 if body[0] else 0.1)

    def _ask_results(self, tail):
        """New reads.jsonl rows of this chunk: a read updates the readout (and a changed value asks for the overlay
        at once); an OSD picture becomes the overlay, as an OSD snap does."""
        path = tail.folder / 'reads.jsonl'
        try:
            if tail.ask_fh is None:
                if not path.exists():
                    return
                tail.ask_fh = open(path, 'rb', buffering=0)
            chunk = tail.ask_fh.read()
        except OSError:
            return
        if not chunk:
            return
        lines = (tail.ask_buf + chunk).split(b'\n')
        tail.ask_buf = lines.pop()
        for line in lines:
            try:
                row = json.loads(line) if line.strip() else None
            except ValueError:
                row = None
            if not row:
                continue
            if row.get('item') == 'session' and isinstance(row.get('session'), dict):
                prev = (self.e.new_photos, self.e.last_screen, self.e.saving_text, self.body_now[1])
                self.e._apply_session(row['session'])
                self._body_state(row['session'])
                self.focus = row['session'].get('focus') or []
                cur = (self.e.new_photos, self.e.last_screen, self.e.saving_text, self.body_now[1])
                if self.e.last_screen != prev[1]:     # an arrow screen opened or closed while live view runs
                    self.osd_due, self.osd_tries = time.monotonic(), 3
                if cur != prev:
                    self.e.emit('settings', snapshot=self.e.snapshot())
                continue
            if row.get('item') == 'redraw':
                self.redrawn = True
                continue
            if row.get('item') == 'osd':
                self.ask_osd_pending = False
            if row.get('refused'):
                if row.get('item') == 'osd':
                    if self.osd_tries > 0 and not self.body_now[1] and not self.body_now[2]:
                        self.osd_tries -= 1           # torn because the camera was redrawing: soon again
                        self.osd_due = time.monotonic() + (0.3 if self.lv_osd is not None and not live_over(getattr(self.e, 'last_screen', None)) else 0.05)
                    elif not self.body_now[2]:
                        self.redrawn = True            # and again; the last good one stays up meanwhile
                        if time.monotonic() - self.t_osd >= self.OSD_KEEP:
                            self.lv_osd = self.lv_mask = None
                self.counts['ask_refused'] += 1
                self._log('skip', 'watch ask %s refused by the helper (%s); the stream went on'
                          % (row.get('item') or row.get('ask'), row['refused']))
            elif row.get('item') == 'osd' and row.get('file'):
                with Image.open(tail.folder / row['file']) as im:
                    img = im.convert('RGB')
                self.lv_osd, self.lv_mask, self.t_osd = img, osd_mask(img), time.monotonic()
                self.osd_tries, self.osd_fail = 3, None
                self.counts['ask_osd'] += 1
                if live_over(getattr(self.e, 'last_screen', None)) and self.lv_img is not None and time.monotonic() - self.lv_t > 0.2:
                    # the camera rests its picture: the last one, under what the arrow screen shows now
                    self.publish(draw_boxes(overlay(self.lv_img, self.lv_osd, self.lv_mask), self.focus),
                                 dict(screen=SHOOTING, page=self.last.get('page') if self.last else None, known=True, live=True,
                                      watch=True, lv_id=self.lv_id, overlay=True, reason='watch', path=str(tail.folder / row['file'])))
                self._log('overlay', 'watch: the overlay read inside the stream (%s ms on the camera)'
                          % row.get('read_ms'))
            elif str(row.get('item', '')).startswith('read ') and 'value' in row:
                sid, value = int(row['sid']), row['value']
                old = self.ask_known.get(sid)
                self.ask_known[sid] = value
                self.counts['ask_reads'] += 1
                self.e.watch_read(sid, value)
                if old is not None and old != value:
                    self._log('readout', 'SID %d (%s) now %s, was %s: the overlay is read again'
                              % (sid, row.get('name'), value, old))
                    if self.ask_due is None and not self.ask_osd_pending:
                        self.ask_due = time.monotonic()

    def _spool_later(self, folder, keep=False):
        """Move a finished chunk's folder to the D: spool on a background thread (a C: to D: move is a copy)."""
        if self._spool_q is None:
            self._spool_q = queue.Queue()
            self._spool_thread = threading.Thread(target=self._spool_loop, name='watch-spool', daemon=True)
            self._spool_thread.start()
        self._spool_q.put((folder, keep))

    def _spool_loop(self):
        while True:
            folder, keep = self._spool_q.get()
            try:
                self.e.watch_spool(folder, keep)
            except Exception as exc:                  # left in place; never deleted
                self._log('skip', 'watch: %s not moved to the spool (%s); left in place' % (folder, exc))

    def watch_show(self, path, row, epoch, first):
        """WatchTail's drawing: the newest stream JPEG under the last OSD snap, published like a live frame."""
        if epoch != self._epoch:
            self.counts['lv_dropped'] += 1
            return False
        t0 = time.monotonic()
        data = Path(path).read_bytes()
        with Image.open(io.BytesIO(data)) as pic:
            img = twin_common.fit_live(pic.convert('RGB'))
        lv = img.resize(SIZE)
        osd, mask = self.lv_osd, self.lv_mask
        shown = draw_boxes(overlay(lv, osd, mask), self.focus)
        if epoch != self._epoch:
            self.counts['lv_dropped'] += 1
            return False
        now = time.monotonic()
        if first and self.watch_end_t is not None and now - self.watch_end_t < 30:
            self.watch_gap_ms.append((now - self.watch_end_t) * 1000)
        if self.lv_img is None:
            self._log('live', 'watch: frame %d%s' % (row.get('id', 0), ', OSD overlay' if osd is not None else ''))
        held = self.e.hold_key()
        self.body_cache = (held, lv.copy()) if held and all(held) else None
        self.lv_img, self.lv_t = lv, now
        self.lv_id = row.get('id')
        self.hold_pictures += 1
        if self.lv_state != 'live view':
            self.lv_state = 'live view'           # the page's watch readout from the first picture, not chunk end (30 s)
        self.publish(shown, dict(screen=SHOOTING, page=self.last.get('page') if self.last else None, known=True,
                                 live=True, watch=True, lv_id=row.get('id'), overlay=osd is not None, reason='watch',
                                 path=str(path)))
        self.lv_render_ms.append((time.monotonic() - t0) * 1000)
        self.lv_times.append(now)
        self.times.append(now)
        self.watch_end_t = now
        self.counts['lv_frames'] += 1
        self.counts['watch_frames'] += 1
        return True

    # -- live view drawing (the render thread when pipelined)
    def _hand_off(self, item):
        """The fetch thread's only drawing work: put the frame in the slot. A frame not yet drawn is dropped (its
        file is still moved to the spool by the render thread). Never waits."""
        with self._cv:
            if self._slot is not None:
                self._stale.append(self._slot)
                self.counts['lv_dropped'] += 1
            self._slot = item
            if self._render_thread is None:
                self._render_thread = threading.Thread(target=self._render_loop, name='live-render', daemon=True)
                self._render_thread.start()
            self._cv.notify()

    def _render_loop(self):
        while True:
            with self._cv:
                while self._slot is None and not self._stale:
                    self._cv.wait()
                item, self._slot = self._slot, None
                stale, self._stale = self._stale, []
            for old in stale:                         # moved, never deleted; not decoded, not shown
                try:
                    out = self.e.live_decode(old, decode=False)
                    self.count_picture(out.get('pixels'), old.get('t'))   # still a camera frame: counted
                except Exception:                     # the spool move falls back to leaving it in place
                    pass
            if item is not None:
                try:
                    self._render(item)
                except Exception as exc:              # keep drawing; say what happened
                    self.counts['lv_bad'] += 1
                    self._log('skip', 'live frame %s not drawn: %s' % (item.get('id'), exc))

    def _render(self, item):
        """Read, decode, resize, lay the last OSD snap over it, publish. No helper call: the camera link is free."""
        t0 = time.monotonic()
        stale = item['epoch'] != self._epoch
        frame = item if 'image' in item else self.e.live_decode(item, decode=not stale)
        self.count_picture(frame.get('pixels'), item.get('t'))
        if stale or item['epoch'] != self._epoch:     # the hold ended or live view stopped meanwhile: not shown
            self.counts['lv_dropped'] += 1
            return
        lv = frame['image'].resize(SIZE)
        osd, mask = self.lv_osd, self.lv_mask
        shown = draw_boxes(overlay(lv, osd, mask), self.focus)
        if item['epoch'] != self._epoch:              # checked again just before it goes to the page
            self.counts['lv_dropped'] += 1
            return
        if self.lv_img is None:
            self._log('live', 'live view: frame %d, %.0f ms%s' % (frame['id'], item['fetch_ms'],
                                                                  ', OSD overlay' if osd is not None else ''))
        now = time.monotonic()
        held = self.e.hold_key()
        self.body_cache = (held, lv.copy()) if held and all(held) else None
        self.lv_img, self.lv_t = lv, now
        self.publish(shown, dict(screen=SHOOTING, page=item.get('page'), known=True, live=True, lv_id=frame['id'],
                                 lv_ms=round(item['fetch_ms']), overlay=osd is not None, reason='live view',
                                 path=frame.get('path')))
        self.lv_render_ms.append((time.monotonic() - t0) * 1000)
        self.lv_times.append(now)
        self.times.append(now)
        self.counts['lv_frames'] += 1

    def _fresh_screen(self):
        """A fresh screen ID (status only, never an OSD read) -> (sid, readable) or (None, False)."""
        sid = self.e.mirror_screen_id()
        if sid is None:
            return None, False
        self._seen(sid)
        if self.snap_failed is not None and self.snap_failed[0] != sid:
            self.snap_failed = None               # left that screen: its picture is tried again next time
        return sid, self.e.mirror_snap_safe(sid) and self.snap_failed is None

    def _in_between(self, sid):
        """1101 (the body's MENU drawing its menu, before 1102), or 0104 straight after 1102 (the menu closing, before
        0108; a 0104 from anywhere else is playback and is not one)."""
        return sid == 0x1101 or sid == 0x0104 and self.settled == 0x1102

    def _passing(self, sid, reason):
        """True while sid is an in-between screen seen for less than TRANSIT_MAX: no card, the last picture stays on
        the page, and the next tick (after TRANSIT_POLL) reads the screen ID again and snaps what follows."""
        if sid is None or not self._in_between(sid):
            return False
        now = time.monotonic()
        if self.transit is None or self.transit[0] != sid:
            self.transit = (sid, now)
            self.counts['transit'] += 1
            self._log('transit', 'screen %04X in between (%s): the last picture stays; tried again every %.0f ms, '
                      'shown as its own screen after %.0f s' % (sid, reason, self.TRANSIT_POLL * 1000,
                                                                 self.TRANSIT_MAX))
        if now - self.transit[1] >= self.TRANSIT_MAX:
            self._log('transit', 'still on %04X after %.1f s: shown as a screen of its own' % (sid, now - self.transit[1]))
            return False
        self.nopic = None
        if self.snap_failed is not None and self.snap_failed[0] == sid:
            self.snap_failed = None               # tried again on the next tick
        self.state = 'camera screen changing (%04X)' % sid
        time.sleep(self.TRANSIT_POLL)
        return True

    def _body_view(self, sid, osd=None):
        # Never borrow a frame from another hold. Keep paused pixels out
        # of the live statistics, helper files and OSD change detector.
        if sid not in (0x109, 0x201, 0x202, 0x401, 0x403, 0x405, 0x406, 0x41d, 0x1101, 0x1102):
            return None
        held = self.e.hold_key()
        if not held or not all(held) or not self.body_cache or held != self.body_cache[0]:
            return None
        from PIL import ImageDraw
        image = self.body_cache[1].copy()
        if osd is not None:
            image = overlay(image, osd)
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, image.width, 24), fill=(17, 23, 31))
        draw.text((9, 6), 'PAUSED  %04X   %s' % (sid, 'Current camera overlay / last live frame' if osd is not None
                  else 'Last live frame / current screen unavailable'), fill='white')
        return image

    def _no_picture(self, sid, reason):
        """The camera is on a screen whose picture the helper can't read: show its ID, read nothing more."""
        self.lv_osd = self.lv_mask = None
        if self.nopic != sid and self._passing(sid, reason):
            return 'idle'                             # 'idle': the server loop goes on at once (it waits 0.2 s on 'skip')
        self.transit = None
        if self.nopic != sid:
            self.nopic = sid
            self.trailing = False
            self.t_active = time.monotonic()
            self.last = dict(screen=sid, page=None, key=None, image=None)
            failed = self.snap_failed[1] if self.snap_failed is not None and self.snap_failed[0] == sid else None
            self.note = GEOMETRY_NOTE.format(why=failed) if failed else NO_PICTURE_NOTE

            # card as well, behind the banner, and the big title was clipped at both edges)
            name = screen_info(sid)[0] if screen_info(sid)[1] not in ('unknown', 'unread') else None
            img = placeholder(['Camera screen %04X%s \u00b7 no picture' % (sid, ' \u00b7 %s' % name if name else '')],
                              title=20)
            cached = None if failed else self._body_view(sid)
            if cached is not None:
                img = cached
                self.note = 'Last frame from this hold. ' + NO_PICTURE_NOTE
            self.publish(img, dict(screen=sid, page=None, known=False, label=no_picture(sid), note=self.note,
                                   reason=reason, no_picture=True))
            self._log('nopic', '%s: %s; screen ID polling only, no snap' % (reason, no_picture(sid)))
        self.state = 'no picture on %04X' % sid
        return 'idle'

    def _poll_nopic(self):
        time.sleep(self.NOPIC_POLL)
        if self.why_waiting() or self.kicked:
            return 'idle'
        sid, readable = self._fresh_screen()
        self.counts['idchecks'] += 1
        if sid is None:
            self.state = 'screen ID unread'
            return 'skip'
        if not readable:
            return self._no_picture(sid, 'screen ID now %04X' % sid)
        time.sleep(self.STABLE)
        again, readable = self._fresh_screen()
        if again != sid or not readable:
            self._log('skip', 'screen ID %04X then %s: not settled; polling again' % (sid, '%04X' % again if again
                                                                                      is not None else 'unread'))
            return 'skip'
        self.nopic = None
        return self._careful_snap('screen ID now %04X' % sid)

    def _careful_snap(self, reason):
        """Before any snap, a fresh screen ID (status only): on a screen whose picture the helper can't read, show the
        ID and poll it (no OSD read). Where a torn read would stop the helper session (MENU not permitted on this
        screen and page), snap only after the screen has been quiet for SETTLE, then check the screen ID again; if it
        keeps changing for SETTLE_MAX, skip and say why (the next step tries again). Elsewhere snap at once."""
        if not self.on:                               # live mirror off: no OSD read, the screen ID only
            return self._screen_only(reason)
        sid, readable = self._fresh_screen()
        if sid is None:
            self.counts['refused'] += 1
            self._log('skip', 'screen ID unread before a snap; tick skipped, nothing retried')
            self.state = 'skipped a tick'
            return 'skip'
        if not readable:
            return self._no_picture(sid, reason)
        self.nopic = None
        if sid != SHOOTING:
            self.lv_osd = self.lv_mask = None
        if self.last is not None and self.last.get('screen') != sid:
            self.last = dict(self.last, screen=sid)
        if not torn_safe(sid, self.e.last_cursor) and not (self.e.snap_refuses and sid in OSD_BODY):
            if not self._settle():
                self.counts['skipped'] += 1
                self._log('skip', 'screen %s still changing: a snap now could stop the helper session; waiting'
                          % screen_label(sid))
                self.state = 'waiting for the screen to settle'
                return 'skip'
            sid2, readable = self._fresh_screen()
            if sid2 != sid:
                return self._no_picture(sid2, reason) if sid2 is not None and not readable else 'skip'
        return self._snap(reason)

    def _screen_only(self, reason):
        """The screen ID from a status read, never an OSD read (live mirror off, or the OSD snap refused on 0108):
        live view runs on 0108; elsewhere the page shows the screen ID."""
        sid = self.e.mirror_screen_id()
        if sid is None:
            self.counts['refused'] += 1
            self._log('skip', 'screen ID unread (%s); tick skipped, nothing retried' % reason)
            self.state = 'skipped a tick'
            return 'skip'
        self.nopic = None
        if self.last is None or self.last.get('screen') != sid:
            self.last = dict(screen=sid, page=self.e.last_page, key=None, image=None)
        self.state = ('live view only (mirror off)' if not self.on else 'live view without the OSD overlay') \
            if sid == SHOOTING else 'screen %s (no OSD read)' % screen_label(sid)
        return 'idle'

    def _overlay_refused(self, reason):
        """An OSD snap on 0108 refused while live view is on (camera: "Screen read failed (unrecognized OSD
        geometry). Same idle hold verified. The session continues."): frames go on without the overlay; one more snap
        after OVERLAY_RETRY, doubling to OVERLAY_RETRY_MAX while refused."""
        if (self.watch_on and self.e.has('stream') and getattr(self.e, 'stream_ask_ok', False)
                and any(x in reason for x in ('Saving in progress', 'Camera busy', 'display flipped'))):
            self.ask_due = time.monotonic() + 0.3     # a photo is saving or the screen is redrawing: the stream asks again
            self._log('overlay', 'OSD snap refused (%s): asked again inside the stream' % reason.strip())
            return
        now = time.monotonic()
        again = self.osd_fail is not None
        self.lv_osd = self.lv_mask = None
        self.osd_fail = reason.strip()
        self.osd_next = now + self.osd_retry
        # U5: the helper reads every OSD page with 896-byte rows, so the old 'unverified LCD overlay stride' refusal is gone.
        self._log('overlay', 'OSD snap refused on 0108 (%s)%s: live view goes on without the overlay; one more snap in '
                  '%.0f s' % (self.osd_fail, ' again' if again else '', self.osd_retry))
        self.osd_retry = min(self.OVERLAY_RETRY_MAX, self.osd_retry * 2)

    def _settle(self):
        end = time.monotonic() + self.SETTLE_MAX
        while time.monotonic() < end:
            if self.why_waiting():
                return False
            c = self.e.mirror_wait(self.SETTLE, since=None)
            if c is None:
                return False
            if not c:
                return True
        return False

    def _snap(self, reason):
        t0 = time.monotonic()
        frame, r = self.e.mirror_frame()
        ms = (time.monotonic() - t0) * 1000
        if frame is None:
            if r.refused and any(m in r.reason for m in HALT_MARKS):
                self.counts['refused'] += 1
                self.halted = r.reason.strip()
                self._log('halt', 'snap refused (%s); nothing retried. The helper session has no held leg: the '
                          'mirror sends nothing more until a PC command or a status read.' % r.reason.strip())
                self.state = 'helper session stopped'
                return 'skip'
            if r.refused:
                self.counts['refused'] += 1
                if (self.lv_on and self.last is not None and self.last.get('screen') == SHOOTING
                        and r.screen in (None, SHOOTING)):
                    self._overlay_refused(r.reason)
                    self.state = 'live view without the OSD overlay'
                    return 'skip'
                sid = r.screen if r.screen is not None else (self.last or {}).get('screen')
                tried = (self.last or {}).get('screen')
                if self._in_between(tried) and ('Screen read failed' in r.reason or 'Display changed' in r.reason):
                    if self._passing(tried, 'snap refused: %s' % r.reason.strip()):
                        return 'idle'
                if sid in OSD_BODY and 'Screen read failed' in r.reason:
                    why = re.search(r'Screen read failed \(([^)]*)\)', r.reason)
                    self.snap_failed = (sid, why.group(1) if why else r.reason.strip())
                    self._log('nopic', 'snap of %s refused (%s); the session goes on, screen ID polling only until '
                              'the camera leaves it' % (screen_label(sid), r.reason.strip()))
                    self.nopic = None
                    return self._no_picture(sid, 'snap refused')
                self._log('skip', 'snap refused (%s); tick skipped, nothing retried' % r.reason)
                self.state = 'skipped a tick'
                return 'skip'
            if r.lost:
                self.counts['lost'] += 1
                self._log('lost', r.reason)
                self.state = 'camera session lost'
                return 'lost'
            self.counts['stops'] += 1
            self.paused, self.paused_hold = r.reason, self.e.hold_key()
            self.e.mirror_stopped(r.reason)
            self._log('stop', '%s: %s. Mirror paused; nothing retried.' % (reason, r.reason))
            self.state = 'paused after a helper stop'
            return 'stopped'
        self.snap_ms.append(ms)
        if frame.get('read_ms') is not None:
            self.usb_ms.append(frame['read_ms'])
        screen, page, img = frame.get('screen'), frame.get('page'), frame['image']
        known = screen_info(screen)[1] not in ('unknown', 'unread')
        self.t_frame = time.monotonic()
        if self.last is not None and self.last.get('image') is not None and (
                self.last.get('screen') != screen or not same_picture(img, self.last['image'])):
            self.t_active = self.t_frame              # the camera is being used: keep refreshing often
        note = None
        if not known:
            if blank(img):
                note = NOT_CAPTURED
            elif (self.last is not None and self.last.get('screen') != screen and self.last.get('image') is not None
                  and same_picture(img, self.last['image'])):
                note = STALE_CAPTURE
        self.first = False
        shown, live = img, False
        same_osd = screen == SHOOTING and same_picture(img, self.lv_osd)
        if screen == SHOOTING and self.lv_on:
            self.lv_overlay_ms.append(ms)             # the page's "overlay N ms": one OSD snap, end to end
        if screen == SHOOTING and self.osd_fail is not None:
            self._log('overlay', 'OSD snap on 0108 read again: the overlay is back')
        if screen == SHOOTING:
            self.osd_fail, self.osd_next, self.osd_retry = None, 0.0, self.OVERLAY_RETRY
        if screen == SHOOTING:                        # live view: this OSD snap is the overlay layer
            self.osd_every = min(self.OVERLAY_IDLE, self.osd_every * 2) if same_osd else self.OVERLAY_EVERY
            self.lv_osd, self.lv_mask, self.t_osd = img, osd_mask(img), time.monotonic()
            if self.lv_on and self.lv_img is not None and time.monotonic() - self.lv_t < self.LV_FRESH:
                shown, live = overlay(self.lv_img, img, self.lv_mask), True
        if screen != SHOOTING:
            self.lv_osd = self.lv_mask = None
        self.last = dict(screen=screen, page=page, key=frame.get('frame') or (time.monotonic(),), image=img)
        self.note = note
        if not (self.lv_on and same_osd):             # live view: the mode is read again only after an OSD change
            self.mode_dirty = True
        self.times.append(time.monotonic())
        self.counts['frames'] += 1
        self.state = 'live'
        self.publish(shown, dict(screen=screen, page=page, known=known, label=None if known else CAMERA_SCREEN,
                                 note=note, reason=reason, snap_ms=round(ms), usb_ms=frame.get('read_ms'),
                                 path=frame.get('path'), live=live, overlay=live))
        self._log('frame', '%s: %s, %.0f ms' % (reason, screen_label(screen, page), ms))
        if self._mode_due():
            self._read_mode()
        return 'frame'

    def _mode_due(self):
        return (self.last is not None and self.last.get('screen') == SHOOTING and self.mode_dirty
                and self.e.has('get') and time.monotonic() - self.t_mode >= self.MODE_EVERY and not self.why_waiting())

    def _read_mode(self):
        self.t_mode, self.mode_dirty = time.monotonic(), False
        before = self.e.settings.get(24)
        r = self.e.mirror_get(24)
        self.counts['modes'] += 1
        if r.ok:
            if str(r.value) != str(before):
                self._log('mode', 'mode now %s (get 24 = %s)' % (MODE_NAMES.get(int(r.value), r.value), r.value))
        else:
            self._log('skip', 'get 24 not read (%s); nothing retried' % r.reason)


class WatchTail(threading.Thread):
    """Follows one stream chunk: finds the helper's new frames-<32 hex>/ folder in its run folder, reads frames.jsonl as
    it grows (complete lines only) and shows the newest frame a row names; older rows that arrived in the same read are
    counted as skipped. Reads only; the helper writes each JPEG and closes it before its row. finish() ends it after
    one last read."""
    POLL = 0.008            # frames.jsonl, once the folder is found
    FIND_POLL = 0.02        # the run folder listing, until the new frames- folder appears

    def __init__(self, mirror, root, before, epoch):
        super().__init__(name='watch-tail', daemon=True)
        self.m, self.root, self.before, self.epoch = mirror, root, before, epoch
        self.folder, self.pos, self.buf = None, 0, b''
        self.done = threading.Event()
        self.final = None
        self.shown = self.rows = 0
        self.noted = False                        # detailed notes were on at some point: this run's pictures are kept
        # the painter. The follower hands it the newest row; it draws back to back.
        self._cv = threading.Condition()
        self._pending, self._closing = deque(), False
        self._painter = threading.Thread(target=self._paint_loop, name='watch-paint', daemon=True)
        self._fh = None                           # frames.jsonl, kept open: a fresh open per poll cost ~7 ms here
        self.ask_fh, self.ask_buf = None, b''     # reads.jsonl (in-stream asks), the same way
        self.misses, self.miss_size = 0, 0        # misses.jsonl rows read so far (the stuck check)

    def start(self):
        self._painter.start()
        super().start()

    def finish(self, folder=None, timeout=5.0):
        if folder is not None:
            self.final = Path(folder)
        self.done.set()
        if self.is_alive() and threading.current_thread() is not self:
            self.join(timeout)
        self._close(timeout)                      # the last row handed over is drawn before the chunk counts end
        if folder is not None and self.folder is None and self.final is not None:
            self.folder = self.final              # the follower never saw it: one read now, drawn on this thread
            self._read()
        if self._fh is not None and not self.is_alive():
            self._fh.close()
            self._fh = None
        if self.ask_fh is not None and not self.is_alive():
            if self.folder is not None:
                try:
                    self.m._ask_results(self)     # the chunk's last served reads
                except Exception:
                    pass
            self.ask_fh.close()
            self.ask_fh = None
        if self.m is not None and getattr(self.m, 'ask_osd_pending', False):
            self.m.ask_osd_pending = False        # the chunk ended before its asked overlay: ask in the next one
            self.m.ask_due = time.monotonic()

    PENDING = 2             # rows waiting for the painter: drawn in order; an older one beyond this is skipped

    def _offer(self, path, row):
        """A row to the painter, drawn in order. More than PENDING waiting: the oldest is skipped (counted), so
        the picture is never more than about two frames behind. After the chunk ended (painter closed), drawn here."""
        with self._cv:
            if not self._closing:
                self._pending.append((path, row))
                while len(self._pending) > self.PENDING:
                    self._pending.popleft()
                    self.m.counts['watch_skipped'] += 1
                self._cv.notify()
                return
        self._paint(path, row)

    def _close(self, timeout):
        with self._cv:
            self._closing = True
            self._cv.notify()
        if self._painter.is_alive() and threading.current_thread() is not self._painter:
            self._painter.join(timeout)

    def _paint_loop(self):
        while True:
            with self._cv:
                while not self._pending and not self._closing:
                    self._cv.wait()
                if not self._pending:
                    return
                item = self._pending.popleft()
            self._paint(*item)

    def _paint(self, path, row):
        try:
            if self.m.watch_show(path, row, self.epoch, first=self.shown == 0):
                self.shown += 1
        except Exception as exc:                  # keep following; say what happened
            self.m._log('skip', 'watch: %s' % exc)

    def run(self):
        while True:
            last = self.done.is_set()
            self.noted = self.noted or notes.on()
            try:
                if self.folder is None:
                    self._find()
                if self.folder is not None:
                    self._read()
                    if not last and (self.shown or live_over(getattr(self.m.e, 'last_screen', None))):
                        # an arrow screen can be without pictures (a fixed ISO is marked): its graphics are read all the same
                        self.m.watch_asks(self)
                    elif not last and hasattr(self.m, 'watch_misses'):
                        self.m.watch_misses(self)
            except Exception as exc:              # keep following; say what happened
                self.m._log('skip', 'watch: %s' % exc)
            if last:
                return
            self.done.wait(self.POLL if self.folder is not None else self.FIND_POLL)

    def _find(self):
        if self.root is None:
            return
        try:
            for d in os.scandir(self.root):
                if d.name.startswith('frames-') and d.name not in self.before and d.is_dir():
                    if os.path.exists(os.path.join(d.path, 'frames.jsonl')):
                        self.folder = Path(d.path)
                        return
        except OSError:
            return

    def _read(self):
        try:
            if self._fh is None:
                self._fh = open(self.folder / 'frames.jsonl', 'rb', buffering=0)
                self._fh.seek(self.pos)
            chunk = self._fh.read()
        except OSError:
            return
        if not chunk:
            return
        self.pos += len(chunk)
        lines = (self.buf + chunk).split(b'\n')
        self.buf = lines.pop()                    # an unfinished line waits for the next read
        rows = []
        for line in lines:
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
        if not rows:
            return
        now = time.monotonic()
        key = self.m.e.hold_key()
        for r in rows:
            self.m.watch_rows.append(now)
            self.m.count_picture(r.get('pixels'), now)
            self.m.e.lv_observe(r, key)
        self.rows += len(rows)
        for row in rows:                          # in order; the painter keeps the newest PENDING
            name = str(row.get('file') or '')
            if not (len(name) == 14 and name.endswith('.jpg') and name[:10].isdigit()):
                raise RuntimeError('unexpected frame row %r' % name)
            self._offer(self.folder / name, row)

