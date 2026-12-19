"""Half press from the PC: live view keeps running while it is held, and every way of letting go cuts in quickly."""
import json,os,re,subprocess,sys,tempfile,time,unittest,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PORT=8841
class LettingGo(unittest.TestCase):
    """No server here: the rules that keep a release from queueing behind the live picture."""
    def setUp(self):sys.path[:0]=[str(ROOT/'twin')]
    def test_picture_waits_while_a_key_is_let_go(self):
        import engine,mirror,threading
        e=engine.Engine.__new__(engine.Engine);e.letting_go=0;e.letting_lock=threading.Lock();e.b=None
        m=mirror.LiveMirror.__new__(mirror.LiveMirror);m.e=e;seen=[]
        e.up=lambda name:seen.append((name,e.letting_go,m.why_waiting()))
        e.let_go('S1');self.assertEqual([('S1',1,mirror.LETTING_GO)],seen);self.assertEqual(0,e.letting_go)
        def broken(name):raise RuntimeError('link lost')
        e.up=broken
        with self.assertRaises(RuntimeError):e.let_go('S1')
        self.assertEqual(0,e.letting_go)                # a failed release must not stop the picture for good
    def test_frame_rate_can_be_read_while_frames_arrive(self):
        import mirror,threading
        from collections import deque
        m=mirror.LiveMirror.__new__(mirror.LiveMirror);m.times=deque((time.monotonic() for _ in range(400)),maxlen=400);stop=threading.Event()
        def add():
            while not stop.is_set():m.times.append(time.monotonic())
        old=sys.getswitchinterval();sys.setswitchinterval(1e-6);t=threading.Thread(target=add,daemon=True);t.start()
        try:
            for _ in range(3000):m.rate()
        finally:stop.set();t.join();sys.setswitchinterval(old)
class HalfPress(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        cls.p=subprocess.Popen([sys.executable,'-B',str(ROOT.parents[1]/'run.py'),'mock','serve','--port',str(PORT)],env=dict(os.environ,LOCALAPPDATA=cls.tmp.name),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        cls.addClassCleanup(cls.stop)               # also when Connect below fails, or the simulator would stay on the port
        for _ in range(100):
            assert cls.p.poll() is None,'the simulator did not start'
            try:cls.state();break
            except OSError:time.sleep(.2)
        assert cls.cmd('connect')['ok'];time.sleep(4)
    @classmethod
    def stop(cls):
        subprocess.run(['taskkill','/F','/T','/PID',str(cls.p.pid)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);cls.p.wait()
        try:cls.tmp.cleanup()
        except OSError:pass
    @classmethod
    def state(cls):return json.load(urllib.request.urlopen('http://127.0.0.1:%d/api/state'%PORT,timeout=20))
    @classmethod
    def cmd(cls,name,*args):
        q=urllib.request.Request('http://127.0.0.1:%d/api/cmd'%PORT,json.dumps(dict(cmd=name,args=args)).encode(),{'Content-Type':'application/json','X-Twin':'1'})
        return json.load(urllib.request.urlopen(q,timeout=60))['reply']
    def frames(self):return self.state()['mirror']['counts']['lv_frames']
    def test_button_straight_after_a_half_press_is_not_lost(self):
        for _ in range(3):
            self.assertTrue(self.cmd('key','S1')['ok']);self.assertTrue(self.cmd('key','MENU')['ok']);t=time.monotonic()
            while self.state()['status']['screen_hex']!='1102' and time.monotonic()-t<5:time.sleep(.1)
            self.assertEqual('1102',self.state()['status']['screen_hex'])
            self.assertTrue(self.cmd('key','S1')['ok']);time.sleep(1)
    def test_picture_runs_and_let_go_is_quick(self):
        self.assertTrue(self.cmd('down','S1')['ok']);time.sleep(1.5);a=self.frames();time.sleep(1.5);b=self.frames()
        self.assertEqual(['S1'],self.state()['keys_down']);self.assertGreater(b-a,15)
        t=time.monotonic();self.assertTrue(self.cmd('up','S1')['ok']);self.assertLess(time.monotonic()-t,2);self.assertEqual([],self.state()['keys_down'])
    def test_lets_go_by_itself(self):
        self.assertTrue(self.cmd('down','S1')['ok']);t=time.monotonic()
        while self.state()['keys_down'] and time.monotonic()-t<20:time.sleep(.2)
        self.assertLess(time.monotonic()-t,12);self.assertEqual(0,self.state()['status']['keys_held'])
    def test_page_closed_lets_go(self):
        import socket
        self.assertTrue(self.cmd('down','S1')['ok']);k=socket.create_connection(('127.0.0.1',PORT));k.sendall(b'GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n\r\n'%PORT);k.recv(99);time.sleep(.5);k.close();t=time.monotonic()
        while self.state()['keys_down'] and time.monotonic()-t<15:time.sleep(.2)
        self.assertLess(time.monotonic()-t,4)
    def test_live_view_runs_on_while_an_arrow_screen_is_open(self):
        def until(test,seconds=8):
            t=time.monotonic()
            while time.monotonic()-t<seconds:
                s=self.state()
                if test(s):return s
                time.sleep(.1)
            self.fail('screen %04X'%(s['screen'] or 0))
        self.assertTrue(self.cmd('key','UP')['ok']);s=until(lambda s:s['screen']==0x202);n=s['mirror']['counts']['ask_osd'];a=self.frames();time.sleep(2);self.assertGreater(self.frames()-a,30)
        self.assertTrue(self.cmd('key','RIGHT')['ok']);until(lambda s:s['mirror']['counts']['ask_osd']>n)
        self.assertTrue(self.cmd('key','S1')['ok']);until(lambda s:s['screen']==0x108);a=self.frames();time.sleep(2);self.assertGreater(self.frames()-a,30)
    def test_connect_works_first_time_after_the_camera_went_away(self):
        sys.path[:0]=[str(ROOT/'twin')]
        import engine
        from types import SimpleNamespace as N
        for first,tries in (('Previous session stopped or ended unexpectedly. Start with a new status.',2),('Saving in progress.',1)):
            made=[];e=N(new_photos=3,_do=lambda *a:(made.append(a),N(ok=len(made)==2,sent=False,reason=first,extra={}))[1])
            self.assertEqual(tries==2,engine.Engine.connect(e).ok);self.assertEqual(tries,len(made))
    def test_simulator_offers_only_what_the_real_helper_has(self):
        text=re.search(r"Usage: python -B PC/run\.py helper ([^']+)'",(ROOT/'pc'/'ep7live1.py').read_text(encoding='utf-8')).group(1)
        real={x.strip().split(' ')[0] for x in text.split('|')}|{'enter','leave','release'}      # older names the helper still takes
        extra=set(self.state()['info']['caps'])-real
        self.assertEqual(set(),extra)
if __name__=='__main__':unittest.main()
