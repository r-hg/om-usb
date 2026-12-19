"""U5 PC acceptance checks through the Twin's simulated helper only (mock camera, no photo records)."""
from pathlib import Path
from types import SimpleNamespace


def run(twin, check):
    import mirror
    import server
    e = twin.make_engine(SimpleNamespace(profile='U5', camera=False, fast=True))
    try:
        check(e.info()['build'] == e.info()['profile'] == 'U5')
        cam = e.b.cam
        check(e.enter().ok)
        check(e.live_frame()[1].ok)                         # live view from the connect, no fallback and no Retry
        check(not e.live_mode_info()['fallback'] and not e.live_mode_info()['retry'])
        # a menu opened on the camera: the PC shows it, "no new frame" is not an error, the picture comes back by itself
        cam.body_menu()
        e.session_poll()
        got, reply = e.live_frame()
        check(not got and reply.refused and 'Menu open on the camera' in reply.reason)
        m = mirror.LiveMirror(e, live_view=True)
        m.step()
        check(m.lv_info()['issue'] == 'menu' and 'Live view returns when it closes' in m.lv_info()['note'])
        cam.body_menu()
        e.session_poll()
        check(e.live_frame()[1].ok)
        # a half press on the body does not stop anything
        cam.body_half_press(True)
        e.session_poll()
        check(e.live_frame()[1].ok and e.session['half_down'])
        cam.body_half_press(False)
        # Shoot: one press, back to live view at once; a photo from the body adds to the same counter
        hub = server.Hub(e, Path(e.b.run_folders[0]).parent / 'hub-check', watch_seconds=1)
        stages = []
        orig = hub.broadcast
        hub.broadcast = lambda ev: (stages.append(ev['stage']) if ev.get('type') == 'shot_stage' else None, orig(ev))
        check(hub.submit('shot', [])['ok'] and stages[0] == 'shooting' and stages[-1] == 'live')
        check(sum(1 for x in cam.sent if x.startswith('A 3 ')) == 1)
        cam.body_shoot()
        cam.body_shoot()
        e.session_poll()
        check(e.new_photos == 3 and not e.snapshot()['saving'])
        # Get photos: copy all three by comparing file lists (no photo records), check them, reconnect by itself
        res = hub.submit('get_photos', [])
        check(res['ok'] and e.new_photos == 0 and e.last_status.held)
        check(not any(x.startswith('X 17 ') for x in cam.sent))
        check(e.handback().ok and not e.last_status.held)
        print('U5 Twin mock passed (connect, live view, menu from the camera, half press, shoot, Get photos, hand back).')
    finally:
        e.close()
