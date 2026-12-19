"""The automation client must not act on a real camera unless told to. Uses a stand-in web server, no camera."""
import http.server,json,sys,threading,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'automation'))
from client import Client,main

class Stand(http.server.BaseHTTPRequestHandler):
    kind='camera';posts=[];screen=0x1102
    def log_message(self,*a):pass
    def answer(self,d):
        raw=json.dumps(d).encode();self.send_response(400 if d.get('reason','').startswith('unknown') else 200);self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
    def do_GET(self):self.answer(dict(info=dict(kind=self.kind,label='x'),status=dict(cursor=0),connected=False,screen=Stand.screen,page=93,cursor=17891677,saving=False,new_photos=0,busy=None,keys_down=[]))
    def do_POST(self):
        b=json.loads(self.rfile.read(int(self.headers['Content-Length'])));Stand.posts.append(self.path)
        if b.get('cmd') not in('shoot','get_photos',None):return self.answer(dict(ok=False,reason='unknown command'))
        self.answer(dict(reply=dict(ok=True,cmd='x'),ok=False,reason='x'))

class ClientTests(unittest.TestCase):
    def setUp(self):
        Stand.posts=[];Stand.kind='camera';self.s=http.server.HTTPServer(('127.0.0.1',0),Stand);threading.Thread(target=self.s.serve_forever,daemon=True).start();self.url='http://127.0.0.1:%d'%self.s.server_port
    def tearDown(self):self.s.shutdown();self.s.server_close()
    def test_real_camera_needs_the_flag(self):
        c=Client(self.url);self.assertFalse(c.state()['simulated']);r=c.cmd('shoot');self.assertEqual((False,False),(r['ok'],r['sent']));self.assertFalse(c.run('hold.ep7')['ok'])
        self.assertEqual(1,main(['--url',self.url,'cmd','shoot']));self.assertEqual([],Stand.posts)
    def test_flag_allows_it(self):
        self.assertTrue(Client(self.url,camera=True).cmd('shoot')['ok']);self.assertEqual(0,main(['--url',self.url,'cmd','shoot','--camera']));self.assertEqual(['/api/cmd']*2,Stand.posts)
    def test_both_spellings_and_a_plain_reason(self):
        c=Client(self.url,camera=True);self.assertTrue(c.cmd('get-photos')['ok']);r=c.cmd('nonsense');self.assertEqual((False,'unknown command'),(r['ok'],r['reason']))
    def test_simulator_needs_nothing(self):
        Stand.kind='mock';self.assertTrue(Client(self.url).cmd('shoot')['ok'])
    def test_position_is_the_newest_one(self):
        self.assertEqual(dict(page=93,level=1,item=273),Client(self.url).state()['cursor']);Stand.screen=0x108
        try:self.assertIsNone(Client(self.url).state()['cursor'])
        finally:Stand.screen=0x1102
    def test_unknown_kind_is_treated_as_real(self):
        Stand.kind='';self.assertFalse(Client(self.url).cmd('shoot')['ok']);self.assertEqual([],Stand.posts)
if __name__=='__main__':unittest.main()
