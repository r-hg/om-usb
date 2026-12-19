"""Detailed notes: off keeps commands, status and errors; on keeps everything. MOCK only."""
import re,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from test_u5_mock import Base
import engine
from pc import notes as app

class Notes(Base):
    def setUp(self):
        super().setUp();self.file=Path(tempfile.mkdtemp(prefix='u5notes-'))/'detailed-notes.txt'
        self.was=[(m,m.FILE) for m in (app,self.h.mod.notes)]
        for m,_ in self.was:m.FILE=self.file;m._state[0]=0.0
    def tearDown(self):
        for m,f in self.was:m.FILE=f;m._state[0]=0.0
    def test_off_is_the_default_and_the_switch_sticks(self):
        self.assertFalse(app.on());self.assertTrue(app.switch(True));self.assertEqual('on',self.file.read_text().strip());self.assertFalse(app.switch(False))
    def test_off_shortens_only_pictures(self):
        small=b'PIX '+b'ab'*984+b'\n';big=b'PIX '+b'ab'*20000+b'\n'
        self.assertEqual(small,app.line(small));self.assertEqual(b'STATUS '+b'0'*9000,app.line(b'STATUS '+b'0'*9000))
        self.assertLess(len(app.line(big)),220);self.assertIn(b'20000 bytes, sha256 ',app.line(big));self.assertTrue(app.line(big).endswith(b'\n'))
        app.switch(True);self.assertEqual(big,app.line(big))
    def folder(self):
        d=Path(tempfile.mkdtemp(prefix='u5run-'))/('frames-'+'a'*32);(d/'osd-000001').mkdir(parents=True)
        for n in ('0000000001.jpg','frames.jsonl','reads.jsonl','summary.json','osd-000001/screen.png'):(d/n).write_text('x')
        return d
    def bridge(self):
        b=engine.LiveBackend.__new__(engine.LiveBackend);b.spool=Path(tempfile.mkdtemp(prefix='u5spool-'));return b
    def test_off_keeps_a_stream_summary_but_no_pictures(self):
        d=self.folder();self.assertEqual(d,self.bridge().watch_spool(d))
        self.assertEqual(['reads.jsonl','summary.json'],sorted(x.name for x in d.iterdir()))
    def test_off_clears_the_simulator_too(self):
        d=self.folder();b=self.bridge();b.spool=None;b.watch_spool(d)
        self.assertEqual(['reads.jsonl','summary.json'],sorted(x.name for x in d.iterdir()))
    def test_on_moves_everything_to_the_spool(self):
        app.switch(True);d=self.folder();b=self.bridge();new=b.watch_spool(d)
        self.assertFalse(d.exists());self.assertEqual(5,len(list(new.iterdir())))
    def test_a_run_with_notes_on_is_kept_after_they_go_off(self):
        d=self.folder();b=self.bridge();new=b.watch_spool(d,keep=True);self.assertFalse(app.on());self.assertFalse(d.exists());self.assertEqual(5,len(list(new.iterdir())))
        d=self.folder();b.spool=None;self.assertEqual(d,b.watch_spool(d,keep=True));self.assertEqual(5,len(list(d.iterdir())))
    def test_only_preview_folders_are_ever_cleared(self):
        d=Path(tempfile.mkdtemp(prefix='u5run-'))/'photos';d.mkdir();(d/'P1.JPG').write_text('x')
        new=self.bridge()._spool(d/'P1.JPG');self.assertEqual('x',new.read_text())

if __name__=='__main__':unittest.main()
