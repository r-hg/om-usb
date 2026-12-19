"""The live view run has one slot for requests and empties it between pictures (about every 35 ms). The app looks every
8 ms, so two requests close together must not overwrite each other: a lost overlay request left the page without the
camera's own graphics for the rest of the run."""
import json,sys,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'twin'),str(ROOT/'pc')]
import mirror
class Stream:
    """The camera side: takes the slot every few looks and answers in reads.jsonl, as ep7live1.py does."""
    stream_ask_ok=True
    def __init__(self,folder):self.folder,self.made,self.served,self.queue,self.deaf,self.torn=folder,[],[],[],False,0
    def stream_ask(self,items):
        self.made.append(list(items));(self.folder/'ask').write_text(json.dumps(items),encoding='utf-8');return 0,'Asked'
    def pull(self):
        if not self.queue and (self.folder/'ask').exists():
            self.queue=json.loads((self.folder/'ask').read_text(encoding='utf-8'));(self.folder/'ask').unlink()
        if not self.queue:return
        item=self.queue.pop(0)
        if self.deaf and item=='osd':return
        row=dict(item=item)
        if item=='osd' and self.torn:self.torn-=1;row['refused']='display flipped during capture'
        elif item=='osd':Image.new('RGB',(640,480)).save(self.folder/'screen.png');row.update(file='screen.png',read_ms=1)
        else:row.update(sid=int(item[5:]),name='x',value=1)
        with (self.folder/'reads.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(row)+'\n')
        self.served.append(item)
    def has(self,name):return True
    def watch_read(self,sid,value):pass
    def emit(self,*a,**k):pass
class Asks(unittest.TestCase):
    def run_for(self,seconds,deaf_until=0,**due):
        with tempfile.TemporaryDirectory() as d:
            e=Stream(Path(d));m=mirror.LiveMirror(e);now=time.monotonic();m.on=True
            for k in due:setattr(m,k,now if due[k] is True else due[k])
            tail=SimpleNamespace(folder=Path(d),ask_fh=None,ask_buf=b'');n=0;t0=time.monotonic()
            while time.monotonic()-t0<seconds:
                e.deaf=time.monotonic()-t0<deaf_until
                m.watch_asks(tail);n+=1
                if n%4==0:e.pull()
                time.sleep(.008)
            if tail.ask_fh:tail.ask_fh.close()
            return m,e
    def test_overlay_and_settings_due_together(self):
        m,e=self.run_for(1.5,osd_due=True,ask_due=True)
        self.assertIn('osd',e.served);self.assertIn('read 24',e.served);self.assertIsNotNone(m.lv_osd);self.assertFalse(m.ask_osd_pending)
    def test_nothing_asked_is_lost(self):
        m,e=self.run_for(3,ask_due=True,redrawn=True)
        self.assertEqual([x for r in e.made for x in r][:len(e.served)],e.served);self.assertLessEqual(len([x for r in e.made for x in r])-len(e.served),5)
    def test_an_unanswered_overlay_is_asked_again(self):
        m,e=self.run_for(6,deaf_until=1,ask_due=True)
        self.assertIsNotNone(m.lv_osd)
    def test_arrow_screen_keeps_the_last_picture_while_the_camera_rests_its_own(self):
        for screen,shown in ((0x202,True),(0x108,False)):
            with tempfile.TemporaryDirectory() as d:
                out=[];e=Stream(Path(d));e.last_screen=screen;m=mirror.LiveMirror(e,publish=lambda im,meta:out.append((im,meta)));m.on=True
                m.lv_img=Image.new('RGB',mirror.SIZE,(90,20,20));m.lv_t=time.monotonic()-1;m.osd_due=time.monotonic()
                tail=SimpleNamespace(folder=Path(d),ask_fh=None,ask_buf=b'')
                for i in range(40):
                    m.watch_asks(tail)
                    if i%4==3:e.pull()
                    time.sleep(.008)
                if tail.ask_fh:tail.ask_fh.close()
                self.assertEqual(shown,bool(out))
                if out:self.assertEqual((90,20,20),out[0][0].getpixel((300,200)))
    def test_arrow_screen_graphics_are_read_even_when_no_picture_comes(self):
        for screen,asked in ((0x202,True),(0x108,False)):
            with tempfile.TemporaryDirectory() as d:
                run=Path(d)/'frames-x';run.mkdir();(run/'frames.jsonl').write_text('');made=[]
                m=SimpleNamespace(e=SimpleNamespace(last_screen=screen),watch_asks=made.append,watch_misses=lambda t:None,_ask_results=lambda t:None,_log=lambda *a:None,ask_osd_pending=False)
                t=mirror.WatchTail(m,Path(d),set(),0);t.start();time.sleep(.3);t.finish()
                self.assertEqual(asked,bool(made))
    def test_torn_reads_never_blank_the_overlay(self):
        with tempfile.TemporaryDirectory() as d:
            e=Stream(Path(d));m=mirror.LiveMirror(e);m.on=True;m.ask_due=time.monotonic();e.torn=4;seen=[]
            tail=SimpleNamespace(folder=Path(d),ask_fh=None,ask_buf=b'');t0=time.monotonic();n=0;first=None
            while time.monotonic()-t0<5:
                m.watch_asks(tail);n+=1
                if n%4==0:e.pull()
                if m.lv_osd is not None and first is None:first=time.monotonic()-t0;e.torn=6;m.redrawn=True
                if first is not None:seen.append(m.lv_osd is not None)
                time.sleep(.008)
            if tail.ask_fh:tail.ask_fh.close()
            self.assertLess(first,1.5);self.assertTrue(all(seen));self.assertEqual(0,e.torn)
if __name__=='__main__':unittest.main()
