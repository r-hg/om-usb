"""Exercise only the mock transport. Never open the WPD pipe."""
import struct,sys,os,types
from pathlib import Path

def check(x):
    if not x:raise RuntimeError('Profile probe failed: '+str(getattr(x,'reason',x)))

def main(root):
    sys.path[:0]=[str(root),str(root/'twin')]
    from body import P, permitted
    import importlib
    twin=importlib.import_module(Path(P['entrypoints']['twin']).stem)
    from server import Hub
    from twin_common import parse_screen
    check(parse_screen('shooting')==P['shooting'])
    for screen in P['blocked_screen_ids']+[65535]:
        check(not any(permitted(screen,0,k) for k in P['keys'].values()))
    check(not permitted(P['menu'],0,P['keys']['OK']))
    check(not permitted(P['menu'],0,P['keys']['RIGHT']))
    check(permitted(P['menu'],0,P['keys']['S1']))
    from pc.buttons import dial_ok
    check(permitted(0x0202,0,P['keys']['OK']))
    check(not permitted(0x0406,0,P['keys']['OK']))
    for key in ('OK','RIGHT'):
        check(not permitted(P['menu'], (10003<<16)|0x150, P['keys'][key]))
    check(not dial_ok(P['menu'], (10003<<16)|0x150))
    check(not permitted(P['playback'][0],0,P['keys']['OK']))
    for mode in (0,1):

        e=twin.make_engine(types.SimpleNamespace(profile='U5',camera=False,helper=None,manifest=None,helper_dir=None,fast=True))
        try:
            decoder=e.b.sim.mod.decode
            w=[0]*len(P['layout'])
            w[0]=P['magic']
            try:decoder(struct.pack('<56I',*w))
            except ValueError:pass
            else:raise ValueError('wrong marker accepted')
            w[39]=(P['marker']<<16)|2
            check(decoder(struct.pack('<56I',*w))[39]==2)
            check(e.menu_map is not None)
            check('mode' not in e.caps and e.watch_default)
            check(e.lv_target==30 and not e.lv_pc_only)
            check(e.enter().ok)
            from unittest.mock import patch
            with patch.object(e.b,'call',side_effect=AssertionError('forbidden command reached backend')):
                for key in ('PLAY','PLAYBACK'):
                    check(e.key(key).refused)
                for choice in ('P','A','S','M','probe'):
                    check(e.mode(choice).refused)
                for rate in (10,20,25):
                    check(e.set_lv_target(rate)[1] and e.lv_target==30)
                import server
                with patch('threading.Thread.start'):
                    hub=Hub(e,twin.load_config()['runs'])
                state=hub.state()
                controls=state['controls']
                check(not controls['now']['PLAY'] and not controls['modes'] and not controls['mode_ok'])
                check(server.CS_JS.is_file() and server.STATIC['/'].is_file())
            check(e.set(65535,1).refused)
            for rate in P['lv']['rates']:
                e.set_lv_pc_only(mode)
                check(not e.set_lv_target(rate)[1])
                frame,reply=e.live_frame()
                check(reply.ok and frame and e.b.cam.lv_req==mode+2*int(rate if rate!='auto' else 0))
                e.session_poll()   # U5: the decided rate comes from the ~1 Hz session read, not from each frame
                frame,reply=e.live_frame()
                check(e.lv_decision_now()['decided_fps']==(int(rate) if rate!='auto' else (30 if mode else 15)))
                check(not e.lv_decision_now()['fallback'])
            check(e.leave().ok)
        finally:e.close()
    from live_checks import run
    run(twin,check)
    check(P['lv']['rates']==['auto','15','30'])
    print('Mock guard, marker, button policy and all 6 display choices passed.')

if __name__=='__main__':main(Path(sys.argv[1]).resolve())
