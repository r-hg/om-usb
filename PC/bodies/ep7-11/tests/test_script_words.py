"""Every script step must be possible on the real camera's helper, not only in the simulator. No camera is touched."""
import os,subprocess,sys,threading,unittest
from pathlib import Path
from unittest import mock
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'twin'))
import engine,script
class ScriptWords(unittest.TestCase):
    def caps(self):
        b=engine.LiveBackend.__new__(engine.LiveBackend);b.python=sys.executable;b.helper=ROOT/'pc'/'ep7live1.py'
        with mock.patch.dict(os.environ,OM_USB_LAUNCHER='U5-pc',CAMERA_USB_ID='no-camera-listing-only'):return set(b._read_caps())
    def test_helper_offers_every_step(self):
        caps=self.caps();self.assertIn('status',caps)
        for word,need in script.NEEDS.items():
            if word!='mode':self.assertLessEqual(need,caps,'%s cannot run on a camera'%word)      # mode is refused on purpose
    def test_example_scripts_run_on_a_camera(self):
        for p in sorted((ROOT/'twin'/'scripts').glob('*.ep7')):
            self.assertEqual([],script.missing_caps(script.parse(p.read_text(encoding='utf-8'),p.name),self.caps()),p.name)
    def test_runner_options(self):
        run=ROOT.parents[1]/'run.py';env=dict(os.environ,LOCALAPPDATA=str(ROOT/'no-such-folder'))
        out=subprocess.run([sys.executable,'-B',str(run),'runner','x.ep7','--repeat','3'],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True).stdout
        self.assertIn('No camera is paired yet',out)
    def test_whole_menu_on_the_simulator(self):
        """Every row of every tab, with the short moment after each press when the camera reports no row."""
        run=ROOT.parents[1]/'run.py'
        out=subprocess.run([sys.executable,'-B',str(run),'mock','run',str(ROOT/'twin'/'scripts'/'menu_rows.ep7'),'--fast'],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=180).stdout
        self.assertIn('43 rows seen, 31 opened and closed, 12 passed over on purpose',out);self.assertIn('TALLY: 1/1',out)
    def test_walk_ignores_only_the_clock(self):
        from PIL import Image
        from compose import compare
        from walk import Walk
        def changed(box,page):
            a=Image.new('RGB',(720,480));b=a.copy();b.paste((255,255,255),box);return not compare(b,a,Walk.moving(page,a.size),.0005)[0]
        self.assertFalse(changed((680,130,702,149),86));self.assertTrue(changed((680,130,702,149),80));self.assertTrue(changed((616,280,703,300),86))
    def test_page_shows_the_screen_while_a_script_runs(self):
        """The picture loop must go on during a script, read only, and never while a key is held."""
        import mirror
        shown=[]
        class E:
            lock=threading.RLock();keys_down=[];last_cursor=80;last_page=80;build_n=301;last_screen=0x1102
            def has(self,name):return True
        m=mirror.LiveMirror.__new__(mirror.LiveMirror);m.e=E();m.on=True;m.t_script=0.0;m.last=None;m.busy=lambda:mirror.SCRIPT_RUNS
        m._fresh_screen=lambda:(0x1102,True);m._snap=lambda why:shown.append(why) or 'frame'
        self.assertEqual('frame',m._script_view());self.assertEqual('idle',m._script_view());self.assertEqual(1,len(shown))
        m.t_script=0.0;m.e.keys_down=['S1'];self.assertEqual('wait',m._script_view());self.assertEqual(1,len(shown))
if __name__=='__main__':unittest.main()
