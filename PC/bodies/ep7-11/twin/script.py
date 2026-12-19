"""ep7twin scripts (.ep7): parse, check the camera build can run them, run them under the recovery rules.

Grammar (one step per line, '#' starts a comment):
  key NAME [MS] [xN]        tap a key (hold MS ms, default 100), N times
  keys "MENU 300 DOWN OK"   atx grammar: names are taps, numbers are waits in ms
  down NAME / up NAME       press / release (the PC releases after 10 s anyway)
  half [MS]                 legacy input for mock scripts only
  dial front|rear +N|-N     turn a dial N detents
  wait MS | wait 1.5s       pause
  snap NAME                 save the screen as NAME.png in the run folder (the helper keeps its own copy too)
  expect screen ID [SECS]   wait until the screen ID matches (hex like 0108, or shooting/menu/...)
  expect page N [SECS]      wait until the menu cursor page (receipt word 32) is N
  expect same NAME [TOL]    the screen matches refs/<target>/NAME.png (fraction of pixels allowed to differ)
  get SID [== VALUE]        read a setting, optionally check it (raw value, as the camera reports it)
  set SID VALUE             change a setting; the engine reads it back. SIDs 3/4/6 take the exact
                            property values of the release's tables (set 3 430 = f/4.3, set 4 166 = 1/60)
  mode P|A|S|M              refused on the E-P7: turn the dial, then check it with get 24 == 4
  shot | enter | leave | release | recover | status
                            shot = dry A leg, photo B leg, B hand-back; every JPEG in jpeg.json is graded

Run rules (the recovery rules): a failed or surprising step fails the iteration, then the runner reads
status and, if the camera is held and safe, sends recover and carries on with the next iteration.
It stops only when status goes unanswered, the device identity changes, a blocked or unknown screen
shows, recover is refused or unsafe, the camera restarted, or the JPEG count settles wrong (gate 99:
the camera keeps the hold and the runner neither recovers nor hands back). Every run folder is kept.
If a panel is open, wait for the shooting screen. Hand back before changing modes.
"""
from __future__ import annotations

import html
import json
import re
import shlex
import time
from datetime import datetime
from pathlib import Path

from PIL import Image

from compose import compare
from engine import current_gates
from twin_common import DIALS, MODES, is_blocked, key_name, parse_screen, screen_label

WORDS = ('key', 'keys', 'down', 'up', 'half', 'dial', 'wait', 'snap', 'expect', 'get', 'set', 'mode',
         'shot', 'connect', 'handback', 'get_photos', 'enter', 'leave', 'release', 'recover', 'status', 'tab', 'walk')
NEEDS = {'key': {'key'}, 'keys': {'key'}, 'down': {'down', 'up'}, 'up': {'up'}, 'half': {'down', 'up'},
         'dial': {'dial'}, 'get': {'get'}, 'set': {'set', 'get'}, 'mode': {'mode'},
         'shot': {'status', 'shoot'}, 'connect': {'connect'}, 'handback': {'handback'},
         'get_photos': {'get-photos'}, 'enter': {'connect'}, 'leave': {'handback'},
         'release': {'handback'}, 'recover': {'recover'}, 'status': {'status'},
         'tab': {'key', 'status'}, 'walk': {'key', 'status', 'snap'}}
HOLD_WORDS = {'key', 'keys', 'down', 'up', 'half', 'dial', 'set', 'mode', 'snap', 'expect', 'tab', 'walk'}


class ScriptError(ValueError):
    pass


class Stop(Exception):
    """A §5 stop: the run ends here and keeps everything."""


class Step:
    def __init__(self, n, raw, word, args):
        self.n, self.raw, self.word, self.args = n, raw, word, args

    @property
    def needs(self):
        if self.word == 'expect':
            return {'snap'} if self.args[0] == 'same' else {'status'} if self.args[0] == 'page' else set()
        return NEEDS.get(self.word, set())

    def __repr__(self):
        return 'Step(%d, %r)' % (self.n, self.raw)


def _ms(tok):
    t = tok.lower()
    if t.endswith('ms'):
        return float(t[:-2])
    if t.endswith('s'):
        return float(t[:-1]) * 1000
    return float(t)


def parse(text, name='script'):
    """Parse every line first; an unknown word refuses the whole script before anything is sent."""
    steps = []
    for n, line in enumerate(text.splitlines(), 1):
        raw = line.split('#', 1)[0].strip()
        if not raw:
            continue
        try:
            toks = shlex.split(raw)
        except ValueError as exc:
            raise ScriptError('%s line %d: %s' % (name, n, exc))
        word, args = toks[0].lower(), toks[1:]
        where = '%s line %d (%s)' % (name, n, raw)
        if word not in WORDS:
            raise ScriptError('%s: unknown word %r. Known words: %s.' % (where, word, ', '.join(WORDS)))
        try:
            steps.append(Step(n, raw, word, _check(word, args)))
        except (ValueError, IndexError) as exc:
            raise ScriptError('%s: %s' % (where, exc))
    if not steps:
        raise ScriptError('%s has no steps' % name)
    return steps


def _check(word, a):
    if word == 'key':
        name, why = key_name(a[0])
        if why:
            raise ValueError(why)
        ms, times = 100, 1
        for t in a[1:]:
            if re.fullmatch(r'[xX]\d+', t):
                times = int(t[1:])
            else:
                ms = _ms(t)
        if not 1 <= times <= 50:
            raise ValueError('repeat must be x1..x50')
        return [name, ms, times]
    if word == 'keys':
        seq = ' '.join(a).split()
        for t in seq:
            if not t.isdigit():
                name, why = key_name(t)
                if why:
                    raise ValueError(why)
        return seq
    if word in ('down', 'up'):
        name, why = key_name(a[0])
        if why:
            raise ValueError(why)
        return [name]
    if word == 'half':
        return [_ms(a[0]) if a else 500.0]
    if word == 'dial':
        if a[0].lower() not in DIALS:
            raise ValueError('dial must be front or rear')
        n = int(a[1])
        if not n or abs(n) > 20:
            raise ValueError('dial steps must be -20..-1 or 1..20')
        return [a[0].lower(), n]
    if word == 'wait':
        return [_ms(a[0])]
    if word == 'snap':
        if not re.fullmatch(r'[\w.-]+', a[0]):
            raise ValueError('snap names use letters, digits, - _ .')
        return [a[0]]
    if word == 'expect':
        kind = a[0].lower()
        if kind == 'screen':
            return ['screen', parse_screen(a[1]), float(a[2]) if len(a) > 2 else 3.0]
        if kind == 'same':
            if not re.fullmatch(r'[\w.-]+', a[1]):
                raise ValueError('reference names use letters, digits, - _ .')
            return ['same', a[1], float(a[2]) if len(a) > 2 else 0.02]
        if kind == 'page':
            return ['page', int(a[1]), float(a[2]) if len(a) > 2 else 3.0]
        raise ValueError('expect screen ID | expect page N | expect same NAME [TOL]')
    if word == 'get':
        if len(a) == 3 and a[1] in ('==', 'is'):
            return [a[0], a[2]]
        if len(a) != 1:
            raise ValueError('get SID [== VALUE]')
        return [a[0], None]
    if word == 'set':
        if len(a) != 2:
            raise ValueError('set SID VALUE')
        return a
    if word == 'mode':
        if len(a) != 1 or a[0].upper() not in MODES:
            raise ValueError('mode P, A, S or M')
        return [a[0].upper()]
    if word == 'tab':
        if len(a) != 1:
            raise ValueError('tab PAGE, for example tab 81')
        return [int(a[0])]
    if word == 'walk':
        how = a[0].lower() if a else 'open'
        if how not in ('look', 'open', 'deep'):
            raise ValueError('walk [look|open|deep] [PAGE ...]')
        return [how, [int(x) for x in a[1:]]]
    if a:
        raise ValueError('%s takes no arguments' % word)
    return []


def missing_caps(steps, caps):
    need = set()
    for s in steps:
        need |= s.needs
    return sorted(need - set(caps))


# ---------------------------------------------------------------- the runner
class Runner:
    def __init__(self, engine, steps, script_name, out_root, refs_root, repeat=1, keep_held=False,
                 on_event=None, sleep=time.sleep, learn=True):
        self.e, self.steps, self.name = engine, steps, script_name
        self.out_root, self.refs_root = Path(out_root).resolve(), Path(refs_root).resolve()
        self.repeat, self.keep_held, self.learn = repeat, keep_held, learn
        self.on_event = on_event or (lambda kind, data: None)
        self.sleep = sleep
        self.notes, self.tally, self.auto_entered = [], {}, False
        self.current = 0
        self.needs_hold = any(s.word in HOLD_WORDS for s in steps) and not any(s.word in ('enter', 'connect') for s in steps)
        self.folder = None
        self.records = []
        self.snaps = {}
        self.gen0 = None
        self.restarted0 = None

    # -- logging
    def log(self, text):
        line = '%s  %s' % (datetime.now().strftime('%H:%M:%S.%f')[:-3], text)
        print(line, flush=True)
        with open(self.folder / 'log.txt', 'a', encoding='utf-8') as f:
            f.write(line + '\n')

    def note(self, text):
        self.notes.append(text)
        self.log('NOTE: ' + text)
        self.on_event('note', dict(text=text))

    def record(self, **rec):
        rec['time'] = time.time()
        self.records.append(rec)
        with open(self.folder / 'steps.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, default=str) + '\n')

    # -- run
    def run(self):
        stamp = datetime.now().strftime('%Y-%m-%d_%H%M%S')
        self.folder = self.out_root / ('%s-%s-%s' % (stamp, Path(self.name).stem, self.e.b.kind))
        n = 1
        while self.folder.exists():
            n += 1
            self.folder = self.out_root / ('%s-%s-%s-%d' % (stamp, Path(self.name).stem, self.e.b.kind, n))
        (self.folder / 'snaps').mkdir(parents=True)
        (self.folder / 'diffs').mkdir()
        self.log('ep7twin run %s x%d on %s' % (self.name, self.repeat, self.e.b.label))
        self.log('Run folder %s' % self.folder)
        self.on_event('run', dict(state='start', folder=str(self.folder), script=self.name, repeat=self.repeat,
                                  steps=[s.raw for s in self.steps]))
        stopped = None
        missing = missing_caps(self.steps, self.e.caps)
        try:
            if missing:
                raise Stop('this camera build lacks %s (it offers %s); nothing was sent'
                           % (', '.join(missing), ', '.join(self.e.caps)))
            r = self.e.status()
            if not r.ok:
                raise Stop('status unanswered at the start: %s' % r.reason)
            self.gen0, self.restarted0 = r.value.generation, r.value.restarted
            self.log('Start: %s' % r.value.text.replace('\n', ' | '))
            for it in range(1, self.repeat + 1):
                self.current = it
                ok = self.iteration(it)
                self.tally[it] = 'PASS' if ok else 'FAIL'
                self.log('ITERATION %d %s' % (it, 'PASSED' if ok else 'FAILED (logged, carrying on)'))
                self.on_event('run', dict(state='iteration', iteration=it, ok=ok))
            self.hand_back()
        except Stop as exc:
            stopped = str(exc)
        except KeyboardInterrupt:
            stopped = 'operator interruption'
        finally:
            if stopped and self.current and self.current not in self.tally:
                self.tally[self.current] = 'STOP'          # the stopped iteration counts as run and not passed
                self.on_event('run', dict(state='iteration', iteration=self.current, ok=False))
            for r in self.e.release_all():
                self.log('released %s on exit: %s' % (' '.join(r.args), 'ok' if r.ok else r.reason))
        passed = sum(v == 'PASS' for v in self.tally.values())
        summary = dict(script=self.name, target=self.e.b.label, caps=list(self.e.caps), repeat=self.repeat,
                       passed=passed, ran=len(self.tally), tally=self.tally, stopped=stopped, notes=self.notes,
                       folder=str(self.folder))
        (self.folder / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
        self.write_report(summary)
        self.log('TALLY: %d/%d iterations passed; %d notes' % (passed, len(self.tally), len(self.notes)))
        self.log('STOPPED: ' + stopped if stopped else 'RUN COMPLETE')
        self.on_event('run', dict(state='end', **summary))
        return summary

    def iteration(self, it):
        self.log('-- iteration %d' % it)
        self.snaps = {}
        r = self.e.status()
        if not r.ok:
            raise Stop('status unanswered: %s' % r.reason)
        st = r.value
        self.check_identity(st)
        if st.keys_held and not self.e.keys_down:
            self.note('camera reports %d key(s) held that this PC did not press (leftover); logged' % st.keys_held)
        if self.needs_hold and not st.held:
            self.log('hold: entering (the script presses keys)')
            er = self.e.enter()
            self.record(iteration=it, index=0, line='(auto) enter', ok=er.ok, detail=er.reason, ms=er.ms)
            if not er.ok:
                self.after_failure('auto enter: ' + (er.reason or 'failed'), er)
                return False
            self.auto_entered = True
        for i, step in enumerate(self.steps, 1):
            self.on_event('run', dict(state='step', iteration=it, index=i, line=step.raw))
            t0 = time.monotonic()
            ok, result, detail, files, reply = self.do(step, it, i)
            ms = (time.monotonic() - t0) * 1000
            self.record(iteration=it, index=i, line=step.raw, ok=ok, result=result, detail=detail, ms=round(ms, 1),
                        screen=screen_label(self.e.last_screen), files=files)
            self.log('%s %2d  %-34s %s%s' % ('ok  ' if ok else 'FAIL', i, step.raw, result,
                                            (' - ' + detail) if detail else ''))
            self.on_event('run', dict(state='stepdone', iteration=it, index=i, line=step.raw, ok=ok,
                                      result=result, detail=detail, files=files))
            if not ok:
                self.after_failure('line %d (%s): %s' % (step.n, step.raw, detail), reply)
                return False
        return True

    def check_identity(self, st):
        if self.gen0 is not None and st.generation is not None and st.generation != self.gen0:
            raise Stop('device identity uncertain: generation changed %s -> %s' % (self.gen0, st.generation))
        if st.restarted and st.restarted != self.restarted0:
            raise Stop('the camera restarted: %s' % st.restarted)

    def _gate96_stop(self, detail):
        """A script never recovers a gate-96 photo by itself: the photo is the camera's, not the script's."""
        return ('gate 96 (unexpected JPEG): the camera\'s own shutter was pressed during a dry hold. The script '
                'stops; press Recover on the page to keep that photo and hand back. Keep the run folder. '
                '%s' % detail)

    def after_failure(self, why, reply=None):
        """the recovery rules: fresh status; if held and safe, recover; carry on."""
        self.note('failed: ' + why)
        if reply is not None and reply.lost:
            raise Stop('camera unanswered: %s' % reply.reason)
        if reply is not None and reply.extra.get('gate') == 112 and reply.cmd in ('enter', 'shot'):
            raise Stop('gate 112 at acquire: an old hold, key or release debt blocks a new hold. Not overridden, '
                       'no enter retried (docs/PROTOCOL.md). Keep the run folder. %s' % reply.reason)
        if reply is not None and 96 in current_gates('%s\n%s' % (reply.reason or '', reply.text or '')):
            raise Stop(self._gate96_stop(reply.reason))
        if reply is not None and reply.extra.get('gate') == 99:
            raise Stop('JPEG count settled wrong (gate 99): the camera keeps the hold; no recover, no hand-back. '
                       'Keep the run folder. %s' % reply.reason)
        if reply is not None and reply.extra.get('gate') == 126:
            raise Stop('gate 126: the physical mode dial moved while the PC\'s changes are active. Turn it back on '
                       'the camera; nothing is retried. %s' % reply.reason)
        if reply is not None and ('gate 63,' in reply.reason or 'gate 113,' in reply.reason):
            raise Stop('hand-back stall (gate 63/113): nothing retried; unplug the cable. %s' % reply.reason)
        r = self.e.status()
        if not r.ok:
            raise Stop('status unanswered after a failure: camera crashed, restarted or the device changed')
        st = r.value
        self.check_identity(st)
        if is_blocked(st.screen):
            raise Stop('blocked screen %s: back out on the camera itself' % screen_label(st.screen))
        if st.held and st.fault and 'gate 96,' in st.fault:
            raise Stop(self._gate96_stop(st.fault))
        if st.fault and 'gate 63,' in st.fault:
            raise Stop('hand-back stall (gate 63): nothing retried; unplug the cable. %s' % st.fault)
        if not st.held:
            self.log('camera not held after the failure; carrying on')
            return
        self.e.release_all()
        st = self.guarded_s1(st, 'recover')
        rr = self.e.recover()
        if not rr.ok:
            if rr.extra.get('gate') == 99:
                raise Stop('JPEG count settled wrong (gate 99): recover kept the hold. No shot retried. %s' % rr.reason)
            raise Stop('recover refused or unsafe: %s' % rr.reason)
        r2 = self.e.status()
        if not r2.ok or r2.value.held:
            raise Stop('camera still held after recover')
        self.auto_entered = False
        self.log('RECOVERED over USB; carrying on')
        self.on_event('note', dict(text='recovered over USB'))

    MENU_SCREENS = (0x1102, 0x1101, 0x0301)

    def guarded_s1(self, st, why):
        """Keep simulated menu-exit tests out of live runner recovery."""
        if self.e.b.kind != 'mock':
            if st.screen not in self.MENU_SCREENS:
                return st
            r = self.e.key('S1')                # a half press tap closes any menu [camera, U5f]
            ok = r.ok and self.e.wait_screen(0x0108, 6.0)[0]
            self.log('menu closed with a half press tap before %s: %s' % (why, 'ok' if ok else r.reason or 'still open'))
            r2 = self.e.status()
            if not ok or not r2.ok:
                raise Stop('a menu is still open on the camera: close it there. Nothing more was sent.')
            self.check_identity(r2.value)
            return r2.value
        if st.screen not in self.MENU_SCREENS or st.keys_held or st.manual_key:
            return st
        r = self.e.key('S1')
        self.log('one guarded S1 on %s before %s: %s' % (screen_label(st.screen), why, 'ok' if r.ok else r.reason))
        r2 = self.e.status()
        if not r2.ok:
            raise Stop('status unanswered after the guarded S1')
        self.check_identity(r2.value)
        if is_blocked(r2.value.screen):
            raise Stop('blocked screen %s after the guarded S1' % screen_label(r2.value.screen))
        return r2.value

    def hand_back(self):
        if not self.auto_entered or self.keep_held:
            return
        r = self.e.status()
        if not r.ok:
            raise Stop('status unanswered at the end')
        st = r.value
        if not st.held:
            return
        if st.screen == 0x0403:   # the panel closes by itself within ~9 s (camera)
            ok, cur = self.e.wait_screen(0x0108, 10.0)
            r = self.e.status()
            if not r.ok:
                raise Stop('status unanswered at the end')
            st = r.value
        lr = self.e.handback()
        self.log('hand back (leave): %s' % ('ok' if lr.ok else lr.reason))
        if not lr.ok:
            self.after_failure('hand back: ' + lr.reason, lr)

    # -- one step -> (ok, result, detail, files, reply)
    def do(self, s, it, i):
        e, a, w = self.e, s.args, s.word
        if w == 'key':
            r = None
            for _ in range(a[2]):
                r = e.key(a[0], a[1])
                if not r.ok:
                    return False, 'refused' if r.refused else 'failed', r.reason, [], r
            return True, 'ok', screen_label(r.screen) if r.screen is not None else '', [], r
        if w == 'keys':
            r = None
            for tok in a:
                if tok.isdigit():
                    self.sleep(int(tok) / 1000.0)
                    continue
                r = e.key(tok)
                if not r.ok:
                    return False, 'refused' if r.refused else 'failed', '%s: %s' % (tok, r.reason), [], r
            return True, 'ok', '', [], r
        if w in ('down', 'up'):
            r = getattr(e, w)(a[0])
            return r.ok, 'ok' if r.ok else 'refused', r.reason, [], r
        if w == 'half':
            r = e.down('S1')
            if not r.ok:
                return False, 'refused', r.reason, [], r
            try:
                self.sleep(a[0] / 1000.0)
            finally:
                r = e.up('S1')
            return r.ok, 'ok' if r.ok else 'failed', r.reason, [], r
        if w == 'dial':
            r = e.dial(a[0], a[1])
            return r.ok, 'ok' if r.ok else 'refused', r.reason, [], r
        if w == 'wait':
            self.sleep(a[0] / 1000.0)
            return True, 'ok', '', [], None
        if w == 'snap':
            snap = e.snap()
            p = self.folder / 'snaps' / ('%02d-%02d-%s.png' % (it, i, a[0]))
            snap['image'].save(p)
            self.snaps[a[0]] = snap['image']
            if snap['synthetic']:
                return False, 'no picture', 'placeholder: the screen was not read (not held, or no screen read on this build)', [str(p)], None
            return True, 'saved', 'helper copy %s' % snap.get('path') if snap.get('path') else '', [str(p)], None
        if w == 'expect' and a[0] == 'screen':
            ok, cur = e.wait_screen(a[1], a[2])
            return ok, 'ok' if ok else 'mismatch', '' if ok else 'screen is %s, wanted %s' % (
                screen_label(cur), screen_label(a[1])), [], None
        if w == 'expect' and a[0] == 'same':
            return self.expect_same(a[1], a[2], it, i)
        if w == 'expect' and a[0] == 'page':
            ok, cur = e.wait_page(a[1], a[2])
            return ok, 'ok' if ok else 'mismatch', '' if ok else 'cursor page is %s, wanted %s' % (cur, a[1]), [], None
        if w == 'get':
            r = e.get(a[0])
            if not r.ok:
                return False, 'refused' if r.refused else 'failed', r.reason, [], r
            if a[1] is not None and str(r.value).upper() != str(a[1]).upper():
                return False, 'mismatch', '%s is %s, wanted %s' % (a[0], r.value, a[1]), [], r
            return True, 'ok', '%s = %s' % (a[0], r.value), [], r
        if w == 'set':
            r = e.set(a[0], a[1])
            return r.ok, 'ok' if r.ok else 'refused' if r.refused else 'failed', r.reason or 'read back %s' % r.value, [], r
        if w == 'mode':
            r = e.mode(a[0])
            return r.ok, 'ok' if r.ok else 'refused', r.reason, [], r
        if w in ('tab', 'walk'):
            return self.menus(w, a, it, i)
        if w == 'status':
            r = e.status()
            if r.ok:
                self.check_identity(r.value)
            return r.ok, 'ok' if r.ok else 'lost', '' if r.ok else r.reason, [], r
        r = getattr(e, w)()                         # shot, connect, handback, get_photos, enter, leave, release, recover
        if w in ('enter', 'connect') and r.ok:
            self.auto_entered = False
        grade = r.extra.get('jpeg')
        if grade and grade.get('files'):
            detail = '%d of %d JPEGs graded (%s)%s' % (sum(f['ok'] for f in grade['files']), grade['expected'],
                                                       'steps: ' + ', '.join(r.extra.get('steps', [w])),
                                                       '' if grade['ok'] else ': ' + grade['reason'])
            return r.ok, 'ok' if r.ok else 'failed', detail, [f['local'] for f in grade['files']], r
        return r.ok, 'ok' if r.ok else 'refused' if r.refused else 'failed', r.reason, [], r

    def menus(self, w, a, it, i):
        from walk import Walk, WalkError
        files = []

        def snap(name):
            got = self.e.snap()
            p = self.folder / 'snaps' / ('%02d-%02d-%s.png' % (it, i, name))
            got['image'].save(p)
            files.append(str(p))
            return None if got['synthetic'] else got['image']
        walk = Walk(self.e, lambda text: self.log('        ' + text))
        try:
            if w == 'tab':
                walk.tab(a[0])
                return True, 'ok', 'menu tab %d' % a[0], [], None
            ok = walk.all(a[1] or None, a[0] != 'look', a[0] == 'deep', snap)
        except WalkError as exc:
            return False, 'failed', str(exc), files, None
        finally:
            if w == 'walk':
                (self.folder / ('walk-%02d-%02d.json' % (it, i))).write_text(
                    json.dumps(dict(walk.summary(), detail=walk.opened, blocked_rows=walk.blocked, closed_by_hand_rows=walk.stuck,
                                    for_custom_menus_json={str(p): [r for q, r in walk.new if q == p] for p, _ in walk.new}), indent=1), encoding='utf-8')
        s = walk.summary()
        detail = '%d rows seen, %d opened and closed, %d passed over on purpose, %d more seen inside them' % (
            s['rows'], s['opened'], s['blocked'], s['under'])
        if walk.new:
            detail += ', %d new rows not opened (see the walk file)' % len(walk.new)
        if walk.stuck:
            detail += ', %d closed by hand: %s' % (len(walk.stuck), ', '.join('page %d row %d' % x[:2] for x in walk.stuck))
        return ok, 'ok' if ok else 'differs', '; '.join([detail] + s['problems'] + s['changed']), files, None

    def expect_same(self, name, tol, it, i):
        ref_dir = self.refs_root / self.e.b.ref_key
        ref_path = ref_dir / ('%s.png' % name)
        mask_path = ref_dir / ('%s.mask.png' % name)
        if not ref_path.exists():
            if not self.learn:
                return False, 'no reference', 'missing %s' % ref_path, [], None
            img = self.snaps.get(name) or self.e.snap(record=False)['image']
            ref_dir.mkdir(parents=True, exist_ok=True)
            img.save(ref_path)
            self.note('learned reference %s from this run: check it by eye' % ref_path)
            return True, 'LEARNED', str(ref_path), [str(ref_path)], None
        ref = Image.open(ref_path)
        mask = Image.open(mask_path) if mask_path.exists() else None
        deadline = time.monotonic() + 3.0
        while True:
            snap = self.e.snap(record=False)
            ok, score, diff = compare(snap['image'], ref, mask, tol)
            if ok or time.monotonic() >= deadline:
                break
            self.e.wait_change(.5)
        detail = 'differs %.2f%% (allowed %.2f%%)' % (score * 100, tol * 100)
        files = []
        if not ok:
            got = self.folder / 'diffs' / ('%02d-%02d-%s-got.png' % (it, i, name))
            dif = self.folder / 'diffs' / ('%02d-%02d-%s-diff.png' % (it, i, name))
            snap['image'].save(got)
            diff.save(dif)
            files = [str(got), str(dif)]
        return ok, 'same' if ok else 'different', detail, files, None


    def write_report(self, summary):
        rows = []
        for rec in self.records:
            thumbs = ''
            for f in rec.get('files') or []:
                try:
                    href = Path(f).resolve().relative_to(self.folder.resolve()).as_posix()
                except ValueError:
                    href = Path(f).resolve().as_uri()
                thumbs += '<a href="%s"><img src="%s"></a>' % (html.escape(href), html.escape(href))
            rows.append('<tr class="%s"><td>%s</td><td>%s</td><td><code>%s</code></td><td>%s</td><td>%s</td>'
                        '<td>%s</td><td>%s</td></tr>' % (
                            'ok' if rec.get('ok') else 'bad', rec.get('iteration'), rec.get('index'),
                            html.escape(rec.get('line', '')), html.escape(str(rec.get('result', ''))),
                            html.escape(str(rec.get('detail') or '')), html.escape(str(rec.get('screen') or '')), thumbs))
        verdict = ('STOPPED: ' + summary['stopped']) if summary['stopped'] else '%d/%d passed' % (
            summary['passed'], summary['ran'])
        page = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>ep7twin run - %s</title><style>
body{font:14px/1.45 "Segoe UI",sans-serif;background:#0f1115;color:#e6e4df;margin:28px}
h1{font-weight:650;margin:0 0 4px}.sub{color:#8f8b82;margin-bottom:18px}
.verdict{display:inline-block;padding:6px 14px;border-radius:999px;font-weight:650;background:%s;color:#111}
table{border-collapse:collapse;width:100%%;margin-top:16px}td,th{padding:6px 10px;border-bottom:1px solid #23262e;text-align:left;vertical-align:top}
tr.bad td{background:#2a1416}code{color:#f0a52c}img{height:72px;border-radius:6px;margin-right:6px;border:1px solid #333}
ul{color:#c9c5bc}</style></head><body><h1>%s</h1><div class="sub">%s &middot; %s &middot; %s</div>
<span class="verdict">%s</span><ul>%s</ul><table><tr><th>Run</th><th>#</th><th>Step</th><th>Result</th><th>Detail</th>
<th>Screen after</th><th>Pictures</th></tr>%s</table></body></html>""" % (
            html.escape(self.name), '#5bd47a' if summary['passed'] == summary['ran'] and not summary['stopped'] else '#ff7a6b',
            html.escape(self.name), html.escape(summary['target']), html.escape(', '.join(summary['caps'])),
            html.escape(str(self.folder)), html.escape(verdict),
            ''.join('<li>%s</li>' % html.escape(n) for n in self.notes), ''.join(rows))
        (self.folder / 'report.html').write_text(page, encoding='utf-8')
