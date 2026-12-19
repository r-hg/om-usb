"""U5 mock-camera tests: the real helper (ep7live1.py) run in-process over the protocol-2 mock camera
(twin/mockcam.py, no photo records by default). Offline only: no device, card or network is touched.

Everything here is MOCK evidence. It shows the helper keeps the design's promises against the mock; it says nothing
about how the real camera firmware behaves."""
import json, re, sys, tempfile, time, unittest
from pathlib import Path
from PIL import Image

HERE = Path(__file__).resolve().parent
BODY = HERE.parent
sys.path[:0] = [str(BODY / 'twin'), str(BODY / 'pc')]
from mockcam import MockCamera  # noqa: E402
from sim import SimHelper  # noqa: E402
import ep7live1 as live  # noqa: E402


class VClock:
    """One virtual clock for the helper and the mock camera: sleeps advance it, nothing really waits."""
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def sleep(self, d):
        self.t += max(0.0, d)

    def __getattr__(self, name):
        return getattr(time, name)


class Base(unittest.TestCase):
    virtual = False

    def make(self, **cam_kw):
        self.clock = VClock() if self.virtual else None
        if self.clock:
            cam_kw['clock'] = self.clock.monotonic
        self.cam = MockCamera(**cam_kw)
        self.home = Path(tempfile.mkdtemp(prefix='u5mock-'))
        self.h = SimHelper(self.cam, BODY / 'pc' / 'ep7live1.py', self.home, fast=True)
        if self.clock:
            self.h.mod.time = self.clock
        return self.cam, self.h

    def setUp(self):
        self.make()

    def run_ok(self, *cmd):
        rc, out = self.h.run(*cmd)
        self.assertEqual(0, rc, out[-400:])
        return out

    def run_rc(self, *cmd):
        return self.h.run(*cmd)

    def raw(self):
        return (self.h.folder / 'raw.log').read_bytes()

    def a_count(self, op):
        return sum(1 for x in self.cam.sent if x.startswith('A %d ' % op))

    def events(self):
        p = self.h.folder / 'events.jsonl'
        return [json.loads(l)['kind'] for l in p.read_text(encoding='utf-8').splitlines()] if p.exists() else []

    def session(self):
        out = self.run_ok('session')
        return json.loads(re.search(r'^SESSION (.*)$', out, re.M).group(1))

    def got(self, out):
        return json.loads(re.search(r'^GOT_PHOTOS (.*)$', out, re.M).group(1))

    def stream(self, seconds=1):
        out = self.run_ok('stream', str(seconds))
        m = re.search(r'(\d+) decoded, (\d+) unique images', out)
        return int(m.group(1)), out


class FullTrip(Base):
    def test_connect_live_shoot_menu_get_photos_handback(self):
        cam = self.cam
        self.assertEqual(0, cam.w[9])
        self.run_ok('connect')
        self.assertEqual(1, cam.w[9])
        frames, _ = self.stream(1)
        self.assertGreater(frames, 5)                      # live view runs from the connect
        out = self.run_ok('shoot')
        self.assertIn('Photo saved (session total 1)', out)
        self.assertEqual(2, cam.w[4])                      # phase 3 -> 2
        cam.body_shoot()                                   # a photo from the camera's own button
        cam.body_menu()                                    # a menu opened on the camera
        info = self.session()
        self.assertEqual((2, 0x1102), (info['files_saved'], info['screen']))
        frames, out = self.stream(1)
        self.assertEqual(0, frames)                        # "no new frame" while the menu is open is not an error
        self.assertIn('Menu open on the camera. Live view returns when it closes.', out)
        self.run_ok('key', 'MENU')                         # the PC closes it
        self.assertTrue(self.session()['picture_running'])
        self.run_ok('key', 'MENU')                         # and opens it again from the PC side
        self.assertEqual(0x1102, self.session()['screen'])
        self.run_ok('key', 'MENU')
        out = self.run_ok('get-photos')
        m = self.got(out)
        self.assertEqual((2, 2), (m['expected'], m['observed']))
        self.assertEqual(1, cam.w[9])                      # reconnected by itself
        self.assertNotIn(b' > X 17 ', self.raw())          # the photo records were never needed
        out = self.run_ok('handback')
        self.assertEqual(0, cam.w[9])
        self.assertIn('Screen 0105', self.run_ok('status'))   # back on MTP, an ordinary camera again


class Photos(Base):
    def test_twenty_mixed_photos_in_one_session(self):
        cam = self.cam
        self.run_ok('connect')
        for i in range(20):
            if i % 2:
                cam.body_shoot()
            else:
                self.run_ok('shoot')
            self.assertEqual(i + 1, self.session()['files_saved'])
        m = self.got(self.run_ok('get-photos'))
        self.assertEqual((20, 20), (m['expected'], m['observed']))
        for f in m['files']:
            self.assertEqual([320, 213], f['dimensions'])
        self.assertEqual(1, cam.w[9])
        self.assertNotIn(b' > X 17 ', self.raw())
        self.assertNotIn('photo_records_overflow', self.events())

    def test_records_default_off_and_on(self):
        self.assertEqual(0, self.session_after_connect()['photo_records_avail'])
        out = self.run_ok('photos')
        self.assertIn('"records_avail": 0', out)
        # records on: 10 photos but the camera keeps 8 records; the file lists still find all 10
        cam, h = self.make(records=True)
        self.run_ok('connect')
        for i in range(10):
            self.run_ok('shoot') if i % 2 == 0 else cam.body_shoot()
        out = self.run_ok('photos')
        payload = json.loads(re.search(r'^PHOTOS (.*)$', out, re.M).group(1))
        self.assertEqual((10, 8, True), (payload['total_saved'], payload['records_avail'], payload['overflow']))
        m = self.got(self.run_ok('get-photos'))
        self.assertEqual(10, m['observed'])
        self.assertIn('photo_records_overflow', self.events())

    def session_after_connect(self):
        self.run_ok('connect')
        return self.session()

    def test_not_available_words_never_stop(self):
        cam, h = self.make(na_words=(5, 6, 7, 8, 10, 12, 13, 14, 15, 16, 19, 20))
        self.run_ok('connect')
        out = self.run_ok('shoot')
        self.assertIn('Photo saved.', out)
        info = self.session()
        self.assertIsNone(info['files_saved'])
        self.assertIsNone(info['frames_published'])
        cam.body_shoot()
        m = self.got(self.run_ok('get-photos'))
        self.assertEqual(2, m['observed'])                  # found by comparing file lists, no counters used


class ButtonsAndMenus(Base):
    def test_half_press_during_live_view(self):
        cam = self.cam
        self.run_ok('connect')
        cam.body_half_press(True)
        self.assertTrue(self.session()['half_down'])
        frames, out = self.stream(1)
        self.assertGreater(frames, 5)                       # the picture carries on
        self.assertEqual(1, cam.w[9])
        cam.body_half_press(False)
        self.assertFalse(self.session()['half_down'])
        self.run_ok('shoot')

    def test_menus_opened_from_each_side(self):
        cam = self.cam
        self.run_ok('connect')
        for side in ('body', 'pc'):
            if side == 'body':
                cam.body_menu()
            else:
                self.run_ok('key', 'MENU')
            self.assertEqual(0x1102, self.session()['screen'])
            frames, out = self.stream(1)
            self.assertEqual(0, frames)
            self.assertIn('Menu open on the camera', out)
            self.assertIn('Menu open on the camera', self.run_ok('status'))
            self.run_ok('key', 'DOWN')                      # PC keys walk a menu opened from either side
            rc, _ = self.run_rc('shoot')
            self.assertEqual(1, rc)                         # refused politely: the shutter is for the shooting screen
            self.run_ok('key', 'MENU')
            info = self.session()
            self.assertEqual((0x108, True), (info['screen'], info['picture_running']))
            self.assertGreater(self.stream(1)[0], 5)        # the picture comes back by itself
        self.assertEqual(0, self.a_count(3))

    def test_pc_menu_walk_saves_clean_screens(self):
        cam = self.cam
        self.run_ok('connect')
        self.run_ok('key', 'MENU')
        shots = []
        for step in ('', 'DOWN', 'DOWN', 'UP', 'UP'):
            if step:
                self.run_ok('key', step)
            out = self.run_ok('snap')
            png = Path(re.search(r'Saved (.*screen\.png)', out).group(1))
            with Image.open(png) as im:
                self.assertEqual((720, 480), im.size)
            shots.append(png)
        self.assertEqual(5, len(shots))
        self.run_ok('key', 'MENU')
        self.assertEqual(0x108, self.session()['screen'])
        self.assertNotIn(b'unverified LCD overlay stride', self.raw())

    def test_blocked_screen_waits_for_the_camera(self):
        cam = self.cam
        self.run_ok('connect')
        cam.body_blocked('card_setup')
        n = len(cam.actions())
        for cmd in (('key', 'DOWN'), ('key', 'OK'), ('shoot',)):
            rc, out = self.run_rc(*cmd)
            self.assertEqual(1, rc, out)
        self.assertEqual(n, len(cam.actions()))             # nothing was sent while a blocked screen is up
        self.assertIn('Blocked screen', self.run_ok('status'))
        self.assertEqual(1, cam.w[9])                       # and the session carries on

    def test_pc_keys_play_and_modes_stay_off(self):
        self.run_ok('connect')
        n = len(self.cam.actions())
        for cmd in (('key', 'PLAY'), ('mode', 'A'), ('down', 'PLAY')):
            self.assertEqual(1, self.run_rc(*cmd)[0])
        self.assertEqual(n, len(self.cam.actions()))


class Saving(Base):
    virtual = True

    def test_save_that_takes_40_seconds(self):
        cam, h = self.cam, self.h
        cam.inj['save_duration'] = 40
        self.run_ok('connect')
        out = self.run_ok('shoot')
        self.assertIn('Saving\u2026', out)
        self.assertRegex(out, r"Still saving \(\d+ s\)\. Don't switch off\.")
        self.assertIn('Photo saved', out)
        self.assertEqual(1, self.a_count(3))

    def test_save_that_never_finishes(self):
        cam = self.cam
        cam.inj['save_stuck'] = True
        self.run_ok('connect')
        rc, out = self.run_rc('shoot', '--save-timeout', '30')
        self.assertEqual(1, rc)
        self.assertIn('Still saving', out)
        self.assertEqual(1, self.a_count(3))
        for cmd in (('shoot',), ('handback',), ('recover',), ('key', 'MENU'), ('get-photos',)):
            self.assertEqual(1, self.run_rc(*cmd)[0], cmd)
        self.assertEqual(1, self.a_count(3))                # the shutter is never sent twice
        self.assertEqual(0, self.a_count(4) + self.a_count(5))
        self.assertEqual(3, cam.w[4])                       # the session is still up and still saving
        self.assertTrue(self.session()['saving'])

    def test_lost_reply_to_shoot_never_resends(self):
        cam = self.cam
        cam.inj['lose_shoot_reply'] = True
        self.run_ok('connect')
        rc, out = self.run_rc('shoot')
        self.assertEqual(1, self.a_count(3))
        self.assertIn(rc, (0, 1), out)
        self.run_ok('status')
        self.assertEqual(1, self.a_count(3))
        self.assertEqual(1, self.session()['files_saved'])  # the one photo was taken and is counted


class Unplug(Base):
    def test_unplug_in_each_state(self):
        for state in ('idle', 'menu', 'saving', 'half', 'live'):
            cam, h = self.make()
            if state == 'saving':
                cam.inj['save_stuck'] = True
            self.run_ok('connect')
            if state == 'menu':
                cam.body_menu()
            elif state == 'saving':
                cam.body_shoot()
            elif state == 'half':
                cam.body_half_press(True)
            actions = len(cam.actions())
            cam.unplug()
            rc, out = self.run_rc('stream', '2') if state == 'live' else self.run_rc('session')
            self.assertEqual(2, rc, (state, out))
            self.assertIn('STOP', out)
            self.assertEqual(actions, len(cam.actions()), state)   # nothing was resent after the cable went
            cam.replug()
            rc, out = self.run_rc('status')
            self.assertEqual(0, rc, (state, out))
            self.assertEqual(0, cam.w[9], state)
            self.run_ok('connect')                           # a new session starts cleanly
            self.assertEqual(1, cam.w[9])


class SessionLog(Base):
    def test_session_table_returns_to_baseline(self):
        cam = self.cam
        self.run_ok('connect')
        self.run_ok('shoot')
        cam.body_shoot()
        self.run_ok('session')
        table = live.format_session_table(self.h.folder)
        self.assertIn('RETURNED TO BASELINE', table)
        self.assertGreaterEqual(len((self.h.folder / 'session.jsonl').read_text().splitlines()), 3)

    def test_session_table_flags_a_leak(self):
        cam = self.cam
        cam.inj['mem_leak'] = True
        self.run_ok('connect')
        self.run_ok('shoot')
        self.run_ok('session')
        self.assertIn('DID NOT RETURN TO BASELINE', live.format_session_table(self.h.folder))


    def test_one_failed_session_read_is_retried_not_a_stop(self):
        cam = self.cam
        self.run_ok('connect')
        orig, state = cam.request, {'n': 0}

        def flaky(line, folder=None):
            if line.startswith('X 16 ') and state['n'] == 0:
                state['n'] = 1
                raise RuntimeError('ERROR transient read failure')
            return orig(line, folder)
        cam.request = flaky
        self.run_ok('session')
        self.assertIn('session_block_read_retry', self.events())
        self.assertEqual(1, sum(1 for x in cam.sent if x.startswith('A 257 ')))   # nothing sent but the one connect (op 1, body keys live)


class TwinEngine(unittest.TestCase):
    """The twin's engine over the same mock: the page's Shoot returns at once and Saving follows the camera."""
    def test_shoot_returns_at_once_and_saving_follows_the_session_block(self):
        import engine as E
        from sim import SimBackend
        cfg = E.load_config()
        cam = MockCamera()
        cam.inj['save_duration'] = 2.0
        home = Path(tempfile.mkdtemp(prefix='u5eng-'))
        be = SimBackend(cam, BODY / 'pc' / 'ep7live1.py', home, fast=False, verify=False)
        e = E.Engine(be)
        self.assertTrue(e.connect().ok)
        t0 = time.monotonic()
        r = e.shot(wait=False)
        self.assertTrue(r.ok, r.reason)
        self.assertLess(time.monotonic() - t0, 1.5)             # did not wait for the save
        self.assertEqual(1, sum(1 for x in cam.sent if x.startswith('A 3 ')))
        e.session_poll()
        self.assertTrue(e.snapshot()['saving'])
        self.assertEqual('Saving\u2026', e.snapshot()['saving_text'])
        time.sleep(2.3)
        e.session_poll()
        snap = e.snapshot()
        self.assertFalse(snap['saving'])                         # not stuck on an old status
        self.assertEqual(1, snap['new_photos'])
        self.assertEqual(1, sum(1 for x in cam.sent if x.startswith('A 3 ')))
        e.close()

    def test_not_available_photo_count_changes_nothing(self):
        import engine as E
        e = E.Engine.__new__(E.Engine)
        e.new_photos, e.last_screen, e.saving_text, e.session = 4, 0x108, '', None
        e._apply_session(dict(files_saved=None, screen=0x108, saving=False))
        self.assertEqual(4, e.new_photos)


class Versions(unittest.TestCase):
    def test_version_file_drives_acceptance(self):
        self.assertEqual(2, live.PROTOCOL)
        self.assertIn(0x5535, live.ACCEPTED_MARKERS)
        self.assertIn(0x5534, live.OLDER_MARKERS)
        self.assertRegex(json.loads((BODY / 'firmware-versions.json').read_text())['firmware_hashes']['U5'], '^[0-9a-f]{64}$')
        import struct
        data = [0] * 56
        data[0], data[39] = live.MAGIC, 0x5534 << 16 | 2
        with self.assertRaisesRegex(ValueError, 'older om-usb firmware'):
            live.decode(struct.pack('<56I', *data))


class FirmwareContract(Base):
    """Blocks made by the real U5 camera code (main c1513abc) in the simulator, read by the real helper."""
    STATUS = '45504c3109000000020000006f00000003000000000000000000000008000000030000000100000000607001002070010040700109000000000000000f0000000000000000000000000000000000000001000000010000000000000000000000120000000000000000000000000000000000000000000000020000006500000000000000000000000000000000000000000000000801000001000000020035550000000000000000000000000000000009000008fe01000001000000000000000000000000510000000000000000000000000000010101000000000000000000'
    BLOCK = '45504c32090000000f000000080101003c3c0000aa0100000000000000000000b10dec00e082ec0001000000517936000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000'

    def test_firmware_blocks_decode(self):
        raw = bytearray.fromhex(self.STATUS)
        raw[158:160] = min(live.ACCEPTED_MARKERS).to_bytes(2, 'little')      # the same number on the E-P7; a port has its own
        v = live.decode(bytes(raw))
        self.assertEqual((3, 3, 1), (v[4], v[8], v[9]))          # saving, leg 3, session on
        info = live.decode_session_block(bytes.fromhex(self.BLOCK))
        self.assertTrue(info['session_on'] and info['saving'] and info['picture_running'])
        self.assertAlmostEqual(11.93, info['save_elapsed_s'], places=2)   # the clock is microseconds
        self.assertEqual((1, 0x108), (info['files_saved'], info['screen']))

    def test_clock_wraps(self):
        w = list(__import__('struct').unpack('<32I', bytes.fromhex(self.BLOCK)))
        w[9], w[11] = 1000000, 0x40000000 - 2000000
        self.assertEqual(3.0, live.decode_session_block(__import__('struct').pack('<32I', *w))['save_elapsed_s'])

    def test_mock_clock_matches_the_camera(self):
        self.run_ok('connect')
        a = self.session()['tick_now']
        time.sleep(.3)
        b = self.session()['tick_now']
        self.assertTrue(250000 < b - a < 3000000, b - a)

    def test_held_button_has_words(self):
        self.assertIn('camera button is being held', live.explain(129, 1))

    def test_refused_pictures_do_not_stop_the_session(self):
        self.run_ok('connect')
        real, left = self.cam.request, [4]

        def flaky(line, *rest):
            if line.startswith('X 14 ') and left[0]:
                left[0] -= 1
                return ['ERROR screen read failed']
            return real(line, *rest)
        self.cam.request = flaky
        frames, out = self.stream(1)
        self.assertGreater(frames, 3)
        self.assertEqual(0, left[0])
        self.assertIn('frame_refused', self.events())
        self.run_ok('shoot')
        self.cam.request = lambda line, *r: ['ERROR WPD device lost'] if line.startswith('X 14 ') else real(line, *r)
        rc, _ = self.run_rc('stream', '1')
        self.assertEqual(2, rc)                                  # a lost link still stops


if __name__ == '__main__':
    unittest.main()
