"""Get photos puts the files in a normal folder, never overwrites and says where. MOCK only."""
import contextlib,io,json,re,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_u5_mock import Base,BODY
PC=BODY.parents[1];sys.path.insert(0,str(PC))
import first_run

class Folder(Base):
    def got(self,out):return json.loads(re.search(r'^GOT_PHOTOS (\{.*\})',out,re.M).group(1))
    def test_copies_to_the_photo_folder_without_overwriting(self):
        self.run_ok('connect');self.run_ok('shoot');self.run_ok('shoot')
        m=self.got(self.run_ok('get-photos'));root=self.h.folder/'photos'
        self.assertEqual(root,Path(m['photos_folder']).parent)
        self.assertRegex(Path(m['photos_folder']).name,r'^\d{4}-\d\d-\d\d$')
        self.assertEqual(2,len(m['files']))
        for f in m['files']:self.assertEqual(f['bytes'],Path(f['saved']).stat().st_size)
        first=Path(m['files'][0]['saved']);folder=self.h.folder
        self.h.mod.deliver(folder,m['files'][:1],root);self.assertEqual(2,len(list(first.parent.iterdir())))   # the same file again: nothing new
        data=first.read_bytes();first.unlink();first.write_bytes(b'mine')
        self.h.mod.deliver(folder,m['files'][:1],root);self.assertEqual(b'mine',first.read_bytes())
        self.assertEqual(data,first.with_name(first.stem+'_1'+first.suffix).read_bytes())
    def test_missing_drive_keeps_the_photos_and_reconnects(self):
        self.run_ok('connect');self.run_ok('shoot')
        (self.h.folder/'photos').write_text('a file in the way')
        out=self.run_ok('get-photos');m=self.got(out)
        self.assertIn('Could not use your photo folder',out);self.assertTrue((self.h.folder/m['files'][0]['local']).is_file())
        self.assertEqual(1,self.cam.w[9])
    def test_default_and_chosen_folder(self):
        mod=self.h.mod;was=mod.HOME,mod.BODY_ROOT;home=Path(tempfile.mkdtemp(prefix='u5home-'))
        mod.HOME,mod.BODY_ROOT=home,home/'a'/'b'/'c'
        try:
            self.assertEqual(Path.home()/'Pictures'/'om-usb',mod.photos_root())
            new=home/'my photos'/'E-P7';first_run.choose(home,'"%s"'%new);self.assertEqual(new,mod.photos_root());self.assertEqual([],list(new.iterdir()))
            self.assertEqual((new,True),first_run.photo_folder(home))
        finally:mod.HOME,mod.BODY_ROOT=was

class Setup(unittest.TestCase):
    DEV=dict(vid='07b4',pid='012f')
    def setUp(self):
        self.home=Path(tempfile.mkdtemp(prefix='u5home-'))/'U5';self.was=first_run.serials;first_run.serials=lambda d:['ABC12345']
    def tearDown(self):first_run.serials=self.was
    def go(self,*argv,**k):
        out=io.StringIO()
        with contextlib.redirect_stdout(out):rc=first_run.main(list(argv),self.home,self.DEV,False,**k)
        self.assertEqual(0,rc);return out.getvalue()
    def test_it_asks_where_photos_go_and_pairs(self):
        asked=[];answers=iter([str(self.home.parent/'pics'),''])
        out=self.go(interactive=True,ask=lambda q:(asked.append(q),next(answers))[1])
        self.assertEqual(2,len(asked));self.assertIn('Pictures',asked[0]) if not (PC/'photos-folder.txt').exists() else None
        self.assertEqual(str(self.home.parent/'pics'),(self.home/'photos-folder.txt').read_text(encoding='utf-8').strip())
        self.assertEqual('ABC12345',(self.home/'device.txt').read_text());self.assertNotIn('ABC12345',out)
    def test_without_a_keyboard_it_never_waits(self):
        s=json.loads(self.go(interactive=False,ask=None).splitlines()[-1]);self.assertFalse(s['paired']);self.assertTrue(any('--pair' in x for x in s['next']))
        s=json.loads(self.go('--photos',str(self.home.parent/'p2'),'--pair').splitlines()[-1])
        self.assertTrue(s['paired'] and s['photos_folder_chosen']);self.assertEqual([],s['next'])
    def test_bad_answers_change_nothing(self):
        for args in (['--photos','pics'],['--photos'],['--nope'],['--photos','Q:\\no such drive\\x']):
            with self.assertRaises(ValueError):self.go(*args)
        self.assertFalse((self.home/'photos-folder.txt').exists())
        first_run.serials=lambda d:[]
        with self.assertRaises(ValueError):self.go('--pair')
        first_run.serials=lambda d:['ABC12345','ABC12346']
        with self.assertRaises(ValueError):self.go('--pair')
        self.assertFalse((self.home/'device.txt').exists())

if __name__=='__main__':unittest.main()
