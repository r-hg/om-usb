"""Video during a session: the camera keeps sending live view in another shape, and state 53xx means a video is recording. MOCK only."""
import hashlib,io,struct,sys,unittest
from pathlib import Path
from PIL import Image
BODY=Path(__file__).resolve().parent.parent
sys.path[:0]=[str(BODY/'pc'),str(BODY/'twin'),str(Path(__file__).resolve().parent)]
import ep7twin,twin_common
from test_u5_mock import Base

def jpeg(w,h,colour=(200,60,20)):
    out=io.BytesIO();Image.new('RGB',(w,h),colour).save(out,'JPEG',quality=95);return out.getvalue()

class Shapes(unittest.TestCase):
    def read(self,w,h):
        data=jpeg(w,h);reply=struct.pack('<4I',0x314a564c,7,5,len(data))+data
        return ep7twin.Twin(7,lambda op,params:reply)
    def test_video_picture_is_accepted_and_kept_as_sent(self):
        f=self.read(640,360).frame()
        self.assertEqual((640,360),f['image'].size)
        self.assertEqual(hashlib.sha256(f['image'].tobytes()).hexdigest(),f['pixel_sha256'])
    def test_photo_picture_is_unchanged(self):
        self.assertEqual((640,480),self.read(640,480).frame()['image'].size)
    def test_wrong_sizes_still_refused_with_the_size(self):
        for w,h in ((720,480),(640,96),(96,96)):
            with self.assertRaisesRegex(ep7twin.ScreenError,'%dx%d'%(w,h)):self.read(w,h).frame()
    def test_centred_on_black(self):
        for fit in (ep7twin.fit_live,twin_common.fit_live):
            im=fit(Image.new('RGB',(640,360),(200,60,20)))
            self.assertEqual((640,480),im.size)
            self.assertEqual([(0,0,0),(200,60,20),(200,60,20),(0,0,0)],[im.getpixel((320,y)) for y in (59,60,419,420)])
            same=Image.new('RGB',(640,480));self.assertIs(same,fit(same))

class Recording(Base):
    virtual=True
    def state(self,value):
        mod=self.h.mod;real=getattr(mod,'_real_decode',mod.decode);mod._real_decode=real
        def decode(data):
            v=list(real(data));v[49]=value;return tuple(v)
        mod.decode=decode
    def test_pc_waits_for_the_video_to_stop(self):
        self.run_ok('connect');self.state(0x5302)
        for cmd in ('shoot','handback'):
            rc,out=self.run_rc(cmd);self.assertIn('A video is recording',out)
        self.assertIn('"recording": true',self.run_ok('status'))
        self.state(0x5100)
        self.assertIn('"recording": false',self.run_ok('status'))
        self.run_ok('shoot');self.run_ok('handback')

if __name__=='__main__':unittest.main()
