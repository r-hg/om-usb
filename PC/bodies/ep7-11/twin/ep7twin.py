"""E-P7 U5 Twin (protocol 2). Start with PC/run.py mock, twin or runner."""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from engine import (BOTH_PROVEN, DEFAULT_PROFILE, PROFILE_LIVE_DEFAULT, PROFILE_TARGETS, TARGETS_HIDDEN, TARGETS_V1,
                    TARGETS_V1_NOTE, base_profile, Engine, helper_for, LiveBackend, load_config, manifest_for)  # noqa: E402
from mockcam import MockCamera  # noqa: E402
import script as S  # noqa: E402
from sim import SimBackend  # noqa: E402

SIMPLE = ('status', 'connect', 'enter', 'shot', 'handback', 'leave', 'get_photos', 'session', 'photos', 'release', 'recover', 'stop')


def make_engine(args):
    cfg = load_config()
    base = base_profile(args.profile)
    helper=helper_for(cfg,args.profile)
    manifest=manifest_for(cfg,args.profile)
    pc_fast=False
    picker=True
    if args.camera:
        backend = LiveBackend(helper, inproc=cfg.get('helper_inproc', True),
                              spool=cfg.get('mirror_spool'), manifest=manifest)
    else:
        cam = MockCamera(profile=base)
        cam.lv4 = True                      # a pull waits for a fresh frame
        cam.pc_fast = pc_fast or picker     # offset 1 = PC only (30/s), offset 0 = both displays (15/s)
        cam.pc_picker = picker              # offset = 2 x target + pc, and X15
        backend = SimBackend(cam, helper, cfg['mock_home'], fast=args.fast, manifest=manifest)
    if getattr(backend, 'protocol', 0) != 2:
        sys.exit('This Twin requires a protocol-2 (U5) helper. Nothing was sent.')
    if args.camera:
        print('U5', backend.manifest_note, flush=True)
    e = Engine(backend)
    e.caps=tuple(cap for cap in e.caps if cap!="mode")
    e.lv_fast_ok = pc_fast or picker
    e.lv_picker = e.lv_target_ok = picker
    e.lv_pc_only = (pc_fast or picker) and bool(cfg.get('live_pc_only'))
    e.lv_both_proven = BOTH_PROVEN.get(args.profile, frozenset({30}))
    e.lv_targets = PROFILE_TARGETS.get(args.profile, TARGETS_V1)
    e.lv_targets_note = TARGETS_HIDDEN.get(args.profile) or (TARGETS_V1_NOTE if e.lv_targets == TARGETS_V1 else None)
    e.profile_name = backend.build
    e.watch_default = True
    if picker and cfg.get('live_target') not in (None, 'auto'):
        e.set_lv_target(cfg.get('live_target'))
    elif picker and cfg.get('live_target') is None:
        display, fps = PROFILE_LIVE_DEFAULT.get(args.profile, ('both', 30))
        e.lv_pc_only = bool(cfg.get('live_pc_only')) or display == 'pc'
        e.set_lv_target(fps)
    if getattr(args,'display',None):e.set_lv_pc_only(args.display=='pc')
    if getattr(args,'fps',None):e.set_lv_target(args.fps)
    return e


def show(r):
    state = 'OK' if r.ok else 'REFUSED' if r.refused else 'LOST' if r.lost else 'FAILED'
    print('%s %s %s (%.0f ms)' % (state, r.cmd, ' '.join(map(str, r.args)), r.ms))
    if r.text and r.cmd == 'status':
        print(r.text)
    elif r.value is not None and r.cmd in ('get', 'set', 'mode', 'screen_id'):
        print('value:', r.value)
    if r.reason:
        print(r.reason)
    if r.extra.get('steps'):
        print('steps:', ', '.join(r.extra['steps']))
    return 0 if r.ok else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog='ep7twin', allow_abbrev=False, description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('command')
    p.add_argument('args', nargs='*')
    p.add_argument('--camera', action='store_true', help='use the real camera (default: mock)')
    p.set_defaults(profile=DEFAULT_PROFILE)
    p.add_argument('--display',choices=('both','pc'))
    p.add_argument('--fps',choices=('auto','15','30'))
    p.add_argument('--watch-seconds',type=int,help='Stream batch length in seconds, 1 to 90')
    p.add_argument('--fast', action='store_true', help='mock: the helper\'s waits take no time (tests)')
    p.add_argument('--repeat', type=int, default=1)
    p.add_argument('--keep-held', action='store_true', help='do not hand the camera back at the end of a run')
    p.add_argument('--no-learn', action='store_true', help='a missing reference fails instead of being learned')
    p.add_argument('--out', help='run folder root (default: local U5 runs folder)')
    p.add_argument('--port', type=int)
    p.add_argument('--open', action='store_true', help='open the page in the browser (serve)')
    a = p.parse_args(argv)
    cfg = load_config()
    cmd = a.command.lower()

    if cmd in ('run', 'check'):
        if not a.args:
            sys.exit('Usage: ep7twin.py %s SCRIPT.ep7' % cmd)
        path = Path(a.args[0])
        if not path.exists() and (HERE / 'scripts' / path).exists():
            path = HERE / 'scripts' / path
        if not path.is_file():
            sys.exit('No script called %s here. Nothing sent. Bundled scripts: %s.'
                     % (a.args[0], ', '.join(sorted(f.name for f in (HERE / 'scripts').glob('*.ep7')))))
        try:
            steps = S.parse(path.read_text(encoding='utf-8'), path.name)
        except S.ScriptError as exc:
            sys.exit('Script refused, nothing sent: %s' % exc)
        e = make_engine(a)
        missing = S.missing_caps(steps, e.caps)
        if cmd == 'check':
            print('%d steps parsed. Camera build offers: %s.' % (len(steps), ', '.join(e.caps)))
            print('Missing: %s' % (', '.join(missing) if missing else 'nothing; this build can run it'))
            return 1 if missing else 0
        runner = S.Runner(e, steps, path.name, a.out or cfg['runs'], path.parent / 'refs', repeat=a.repeat,
                          keep_held=a.keep_held, learn=not a.no_learn)
        try:
            summary = runner.run()
        finally:
            e.close()
        return 0 if summary['passed'] == summary['ran'] == a.repeat and not summary['stopped'] else 1

    if cmd == 'serve':
        from server import serve
        e = make_engine(a)
        serve(e, port=a.port or cfg.get('port', 8790), open_browser=a.open, runs=a.out or cfg['runs'],
              watch_seconds=a.watch_seconds or cfg.get('watch_seconds') or 30)
        return 0

    e = make_engine(a)
    try:
        if cmd == 'caps':
            print(json.dumps(e.info(), indent=2))
            return 0
        if cmd == 'get-photos':
            return show(e.get_photos(verify_reread='--verify-reread' in a.args))
        if cmd == 'shot':
            return show(e.shot(fast=bool(a.fast or '--fast' in a.args), verify_reread='--verify-reread' in a.args))
        if cmd in SIMPLE:
            return show(getattr(e, cmd)())
        if cmd == 'key':
            return show(e.key(a.args[0], int(a.args[1]) if len(a.args) > 1 else 100))
        if cmd in ('down', 'up'):
            return show(getattr(e, cmd)(a.args[0]))
        if cmd == 'dial':
            return show(e.dial(a.args[0], int(a.args[1])))
        if cmd == 'get':
            return show(e.get(a.args[0]))
        if cmd == 'set':
            return show(e.set(a.args[0], a.args[1]))
        if cmd == 'mode':
            return show(e.mode(a.args[0]))
        if cmd == 'snap':
            out = Path(a.args[0] if a.args else 'snap.png')
            s = e.snap()
            s['image'].save(out)
            print('Saved %s%s' % (out, ' (placeholder: %s)' % ('not held, or no screen read on this build')
                                  if s['synthetic'] else ' (helper copy: %s)' % s.get('path')))
            return 0
        if cmd == 'screen_id':
            sid = e.screen_id()
            print('%04X' % sid if sid is not None else 'not read (the camera must be held)')
            return 0 if sid is not None else 1
        if cmd == 'page':
            page = e.page()
            print(page if page is not None else 'not read (the camera must be held)')
            return 0 if page is not None else 1
        sys.exit('Unknown command %r. See ep7twin.py --help.' % cmd)
    finally:
        e.close()


if __name__ == '__main__':
    sys.exit(main())
