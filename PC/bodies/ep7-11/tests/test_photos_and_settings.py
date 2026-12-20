"""What a script or an AI is told after a photo, and after a setting was changed from the PC. Simulator only."""
import importlib.util,os,subprocess,sys,tempfile,types,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'twin')]

class PhotosAndSettings(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old=os.environ.get('LOCALAPPDATA');os.environ['LOCALAPPDATA']=self.tmp.name
        spec=importlib.util.spec_from_file_location('om_usb_app',str(ROOT/'twin/ep7twin.py'));twin=importlib.util.module_from_spec(spec);spec.loader.exec_module(twin)   # pc/ has a file with the same name
        self.e=twin.make_engine(types.SimpleNamespace(profile='U5',camera=False,helper=None,manifest=None,helper_dir=None,fast=True))
        self.cam=self.e.b.cam
        self.assertTrue(self.e.connect().ok)
    def tearDown(self):
        self.e.close()
        if self.old is None:os.environ.pop('LOCALAPPDATA')
        else:os.environ['LOCALAPPDATA']=self.old
        try:self.tmp.cleanup()
        except OSError:pass
    def test_shutter_without_a_photo_is_a_failure(self):
        self.cam.inj['short']=1                     # pressed, but the camera saved nothing (no focus)
        r=self.e.shot();self.assertEqual((False,False),(r.ok,r.refused),r.reason);self.assertIn('no new photo was recorded',r.reason);self.assertNotIn('SESSION',r.reason)
        self.assertEqual(1,self.cam.shoot_actions)  # never pressed again by itself
        r=self.e.shot();self.assertTrue(r.ok,r.reason);self.assertEqual(2,self.cam.shoot_actions)
    def test_a_photo_the_camera_turns_down_gives_its_reason(self):
        for wait in (True,False):                   # a script, then the app's own Shoot button
            self.cam.inj['turn_down']=(128,5);n=self.cam.shoot_actions;saved=len(self.cam.photos_taken)   # as a real camera answered
            r=self.e.shot(wait=wait);self.assertEqual((False,True,True,128),(r.ok,r.refused,r.sent,r.extra.get('gate')),r.reason)
            self.assertIn('turned this photo down',r.reason);self.assertIn('bracketing (BKT)',r.reason);self.assertNotIn('focus',r.reason)
            self.assertEqual((n+1,saved),(self.cam.shoot_actions,len(self.cam.photos_taken)))   # pressed once, nothing saved
            r=self.e.shot(wait=wait);self.assertTrue(r.ok,r.reason)                             # the old reason doesn't stick to the next photo
    def test_any_other_reason_is_named_too(self):
        self.cam.inj['turn_down']=(85,0)
        r=self.e.shot();self.assertTrue(r.refused);self.assertIn('turned this photo down',r.reason);self.assertIn('host deadline (gate 85',r.reason)
    def test_after_set_photos_work_buttons_do_not(self):
        before=self.e.get(6).value
        self.assertTrue(self.e.set(6,400).ok);self.assertEqual('400',str(self.e.get(6).value))
        for r in (self.e.key('MENU'),self.e.dial('front',1)):
            self.assertTrue(r.refused);self.assertEqual(116,r.extra['gate']);self.assertIn('ISO was changed from the PC',r.reason)
        self.assertTrue(self.e.set(6,200).ok);self.assertTrue(self.e.shot().ok)
        self.assertTrue(self.e.handback().ok);self.assertTrue(self.e.connect().ok)
        self.assertEqual(before,self.e.get(6).value);self.assertTrue(self.e.key('MENU').ok)
    def test_your_own_files_are_found_from_your_folder(self):
        run=[sys.executable,'-B',str(ROOT.parents[1]/'run.py'),'mock'];here=Path(self.tmp.name)/'mine';here.mkdir()
        (here/'a.ep7').write_text('connect\nexpect screen shooting\nhandback\n',encoding='utf-8')
        r=subprocess.run(run+['run','a.ep7','--fast','--out','runs'],cwd=str(here),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,universal_newlines=True)
        self.assertEqual(0,r.returncode,r.stdout);self.assertEqual(1,len(list((here/'runs').glob('*-a-mock/summary.json'))))
        self.assertEqual(0,subprocess.call(run+['check','hold.ep7'],cwd=str(here),stdout=subprocess.DEVNULL))
        r=subprocess.run(run+['check','nope.ep7'],cwd=str(here),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,universal_newlines=True)
        self.assertNotEqual(0,r.returncode);self.assertIn('No script called nope.ep7',r.stdout);self.assertNotIn('Traceback',r.stdout)

if __name__=='__main__':unittest.main()
