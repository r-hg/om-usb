"""Live view keeps running through photos and saves, and starts again after Get photos. MOCK only."""
import json,sys,threading,time,types,unittest
from collections import Counter
from pathlib import Path
BODY=Path(__file__).resolve().parent.parent
sys.path[:0]=[str(BODY/'pc'),str(BODY/'twin'),str(Path(__file__).resolve().parent)]
import mirror
from test_u5_mock import Base

class Stream(Base):
    def last(self):
        folder=max(self.h.folder.glob('frames-*'),key=lambda p:p.stat().st_mtime)
        rows=[json.loads(x) for x in (folder/'reads.jsonl').read_text().splitlines()] if (folder/'reads.jsonl').exists() else []
        return json.loads((folder/'summary.json').read_text()),[r['session'] for r in rows if r.get('item')=='session']
    def test_quick_photos_do_not_end_the_stream(self):
        self.cam.inj['save_duration']=.5
        self.run_ok('connect')
        def press():
            for _ in range(3):time.sleep(.75);self.cam.body_shoot()
        t=threading.Thread(target=press);t.start();self.run_ok('stream','4');t.join()
        s,rows=self.last()
        self.assertNotIn('screen_changed',s);self.assertNotIn('saving',s);self.assertTrue(s['completed'])
        self.assertLess(s['max_gap'],.6,s)
        self.assertEqual(3,rows[-1]['files_saved']);self.assertTrue(any(r['saving'] for r in rows));self.assertFalse(rows[-1]['saving'])
    def test_stream_starts_during_a_save(self):
        self.cam.inj['save_duration']=5
        self.run_ok('connect');self.cam.body_shoot();self.run_ok('stream','1')
        self.assertGreater(self.last()[0]['frames'],5)
    def test_a_screen_read_refused_as_a_photo_fires_keeps_the_session(self):
        self.run_ok('connect');pipe=self.h.session.p;real=pipe.request
        def request(line,*a,**k):
            if line.startswith('X 1 '):raise RuntimeError('ERROR screen read failed')
            return real(line,*a,**k)
        pipe.request=request
        rc,out=self.h.run('snap')[:2];self.assertEqual(1,rc,out);self.assertIn('Camera busy',out)
        pipe.request=real
        self.run_ok('snap');self.run_ok('shoot')
    def test_pictures_are_taken_again_after_a_new_session(self):
        self.run_ok('connect');self.run_ok('stream','1')
        s=self.h.session;s.last_publication=10**6;s.publication_nonce=s.nonce      # a long first session
        self.run_ok('handback');self.run_ok('connect')
        self.run_ok('stream','1');self.assertGreater(self.last()[0]['frames'],5)

class FocusBoxes(Base):
    """U5e: request 7 is the camera's own list of focus boxes."""
    def block(self,*boxes,kind=3):
        import struct
        data=bytearray(984);data[0]=kind;data[980]=len(boxes)
        for i,b in enumerate(boxes):struct.pack_into('<4h',data,12+8*i,*b)
        return bytes(data)
    def test_centre_and_size_become_corners(self):
        import importlib.util
        spec=importlib.util.spec_from_file_location('pc_ep7twin',str(BODY/'pc/ep7twin.py'))
        ep7twin=importlib.util.module_from_spec(spec);spec.loader.exec_module(ep7twin)
        self.assertEqual([[301,226,340,255]],ep7twin.focus_boxes(self.block((320,240,40,30))))
        self.assertEqual([],ep7twin.focus_boxes(self.block((320,240,40,30),kind=0)))
        self.assertEqual([],ep7twin.focus_boxes(self.block()))
        self.assertEqual(121,len(ep7twin.focus_boxes(self.block(*[(320,240,40,30)]*121))))
    def test_the_page_draws_them_over_the_picture(self):
        from PIL import Image
        im=mirror.draw_boxes(Image.new('RGB',(720,480)),[[320,240,359,269]])
        self.assertEqual((0,255,0),im.getpixel((360,250)));self.assertEqual((0,0,0),im.getpixel((380,255)))
    def stream(self,firmware):
        ep7live1=self.h.mod
        self.run_ok('connect');pipe=self.h.session.p;real=pipe.request;asked=[]
        def request(line,*a,**k):
            if line.startswith('X 7 '):
                asked.append(line)
                if line.endswith(' 984'):return ['PIX '+self.block((320,240,40,30)).hex()]
            return real(line,*a,**k)
        pipe.request=request;was=ep7live1.ACCEPTED_MARKERS
        ep7live1.ACCEPTED_MARKERS={k:dict(v,focus_boxes=firmware) for k,v in was.items()}
        block=ep7live1.decode_session_block
        ep7live1.decode_session_block=lambda d:dict(block(d),half_down=time.monotonic()-self.t>.6)
        self.t=time.monotonic()
        try:self.run_ok('stream','2')
        finally:ep7live1.ACCEPTED_MARKERS,ep7live1.decode_session_block=was,block
        folder=max(self.h.folder.glob('frames-*'),key=lambda p:p.stat().st_mtime)
        return asked,[json.loads(x)['session'] for x in (folder/'reads.jsonl').read_text().splitlines() if '"session"' in x]
    def test_a_half_press_in_the_stream_lists_them(self):
        asked,rows=self.stream(True)
        self.assertTrue(asked and all(a.endswith(' 984') for a in asked),asked)
        self.assertEqual([],rows[0]['focus']);self.assertEqual([[301,226,340,255]],rows[-1]['focus'])
    def test_older_firmware_is_never_asked(self):
        asked,rows=self.stream(False)
        self.assertEqual([],asked);self.assertEqual([],rows[-1]['focus'])

class Redraw(Base):
    """The camera swaps screen buffers when it redraws (a touched focus point): the overlay is read again."""
    def test_a_swap_in_the_stream_is_noted_once(self):
        self.run_ok('connect');pipe=self.h.session.p;real=pipe.request;t=time.monotonic()
        def request(line,*a,**k):
            out=real(line,*a,**k)
            if line.startswith('X 0 ') and time.monotonic()-t>.7:
                out=['PIX '+bytes([bytes.fromhex(out[0][4:])[0]^1]).hex()+out[0][6:]]
            return out
        pipe.request=request;self.run_ok('stream','2')
        folder=max(self.h.folder.glob('frames-*'),key=lambda p:p.stat().st_mtime)
        rows=[json.loads(x) for x in (folder/'reads.jsonl').read_text().splitlines()]
        self.assertEqual([1],[r['redraws'] for r in rows if r.get('item')=='redraw'])
    def test_the_camera_is_not_asked_while_it_saves(self):
        ep7live1=self.h.mod;self.run_ok('connect');pipe=self.h.session.p;real=pipe.request;asked=[]
        pipe.request=lambda line,*a,**k:(asked.append(line),real(line,*a,**k))[1]
        block=ep7live1.decode_session_block;ep7live1.decode_session_block=lambda d:dict(block(d),saving=True)
        try:self.run_ok('stream','1')
        finally:ep7live1.decode_session_block=block
        self.assertEqual([],[a for a in asked if a.startswith('X 0 ')])
    def page(self,**k):
        asked=[]
        m=types.SimpleNamespace(**dict(dict(e=types.SimpleNamespace(stream_ask_ok=True,stream_ask=lambda i:(asked.append(i),(0,''))[1]),
            _ask_results=lambda tail:None,_log=lambda *a:None,counts=dict(asks=0,ask_refused=0),on=True,redrawn=True,osd_due=None,osd_tries=0,
            ask_osd_pending=False,body_now=(False,)*3,ask_due=None,t_osd=0.0,t_ask=time.monotonic(),lv_osd='old',ask_rot=0,
            REDRAW_EVERY=1.0,ASK_EVERY=1.0,ASK_READS=(3,4,6)),**k))
        mirror.LiveMirror.watch_asks(m,types.SimpleNamespace(folder=Path('no-such-stream')));return m,asked
    def test_a_redraw_reads_the_overlay(self):
        m,asked=self.page();self.assertEqual([['osd']],asked);self.assertFalse(m.redrawn)
    def test_but_not_more_than_once_a_second_or_during_a_press(self):
        m,asked=self.page(t_osd=time.monotonic());self.assertEqual([],asked);self.assertTrue(m.redrawn)
        m,asked=self.page(body_now=(True,False,False));self.assertEqual([],asked);self.assertTrue(m.redrawn)
        m,asked=self.page(redrawn=False);self.assertEqual([],asked)

class Overlay(unittest.TestCase):
    def make(self):
        m=types.SimpleNamespace(body_now=(False,)*3,osd_tries=0,osd_due=None,ask_due=None,lv_osd='old',lv_mask='old',on=True)
        return m,lambda **k:mirror.LiveMirror._body_state(m,k)
    def test_half_press_reads_the_overlay_then_again_on_release(self):
        m,go=self.make();t=time.monotonic();go(half_down=True)
        self.assertGreater(m.osd_due,t+.3);m.osd_due=None
        go(half_down=True);self.assertIsNone(m.osd_due)
        go(half_down=False);self.assertIsNotNone(m.osd_due)
    def test_no_overlay_reads_while_saving_or_recording(self):
        m,go=self.make();go(half_down=True);go(saving=True);self.assertIsNone(m.osd_due);self.assertEqual('old',m.lv_osd)
        go();self.assertIsNotNone(m.osd_due)
        go(recording=True);self.assertIsNone(m.osd_due);self.assertIsNone(m.lv_osd);self.assertIsNone(m.ask_due)
        go();self.assertIsNotNone(m.ask_due)

if __name__=='__main__':unittest.main()
