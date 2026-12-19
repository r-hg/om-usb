"""An update must not be served by a helper left running from before it: on Connect the old one is asked to end."""
import os,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'pc'))
os.environ.setdefault('CAMERA_USB_ID','test')
import ep7live1 as live
class Swap(unittest.TestCase):
    def serve(self,linked,code):
        """A real helper loop without a camera; returns its folder and thread."""
        d=tempfile.TemporaryDirectory();self.addCleanup(d.cleanup);folder=Path(d.name)
        class NoPipe:
            p=None
            def __init__(self,folder):self.folder=folder
            def close(self):pass
        session=live.Session
        def made(pipe):s=session(pipe);s.linked=linked;return s
        for p in (patch.object(live,'Pipe',NoPipe),patch.object(live,'Session',made)):p.start();self.addCleanup(p.stop)
        with patch.object(live,'code_id',lambda:code):
            t=threading.Thread(target=live.serve_owned,args=(folder,),daemon=True);t.start();end=time.monotonic()+5
            while not (folder/'ready.json').exists() and time.monotonic()<end:time.sleep(.01)
        return folder,t
    def alive(self,t):return patch.object(live,'alive',lambda folder:t.is_alive())
    def test_an_older_helper_with_nothing_open_ends(self):
        folder,t=self.serve(False,'older')
        with self.alive(t):self.assertTrue(live.replace_outdated(folder))
        t.join(2);self.assertTrue((folder/'ended.json').exists());self.assertFalse((folder/'first-fault.json').exists())
    def test_an_open_camera_session_is_never_dropped(self):
        folder,t=self.serve(True,'older')
        with self.alive(t):self.assertFalse(live.replace_outdated(folder,wait=.4))
        self.assertTrue(t.is_alive());self.assertFalse((folder/'ended.json').exists())
    def test_the_same_version_is_kept(self):
        folder,t=self.serve(False,live.code_id())
        with self.alive(t):self.assertFalse(live.replace_outdated(folder))
        self.assertTrue(t.is_alive());self.assertFalse((folder/'retire.json').exists())
if __name__=='__main__':unittest.main()
