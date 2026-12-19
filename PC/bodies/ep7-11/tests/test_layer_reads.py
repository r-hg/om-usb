"""Reading the camera's graphics while it keeps redrawing them: each layer is retried on its own."""
import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'pc'))
import ep7twin as t
class Redrawing(t.Twin):
    """Flips the display after the pixel reads listed in flips. steady: both buffers hold the same picture."""
    def __init__(self,flips,steady=True):
        self.flips,self.steady,self.cur,self.n,self.generation,self.chunk,self.calibration=set(flips),steady,0,0,1,262144,{}
    def _metadata(self):return {},{s:dict(y=0,address=0) for s in range(6)}
    def _get(self,i,offset=0,n=None):
        if i==0:return bytes(8)
        if i<8:return b'p'
        self.n+=1;out=(bytes([7]) if self.steady else bytes([self.n&255]))*n
        if self.n in self.flips:self.cur^=1
        return out
class Layers(unittest.TestCase):
    def setUp(self):
        self.keep=t.state,t.layout_of,t.PAGE;twin=self
        t.layout_of=lambda page,layout:(896,0)
    def tearDown(self):t.state,t.layout_of,t.PAGE=self.keep
    def capture(self,r,hidden=0,screens=None):
        screens=screens or (lambda n:0x202);t.state=lambda data:dict(cur=r.cur,hidden=hidden,screen=screens(r.n));return r._capture(False)
    def test_one_redraw_costs_one_layer_only(self):
        r=Redrawing({3},steady=False);raw=self.capture(r);self.assertEqual({'layer0','layer1','layer2'},{k for k in raw if k.startswith('layer')});self.assertEqual(8,r.n)
        self.assertEqual([1,2,4],[raw['slot%d'%i][0] for i in range(3)])
    def test_constant_redraws_of_the_same_picture_are_read(self):
        self.assertEqual(3,sum(k.startswith('layer') for k in self.capture(Redrawing(range(1,200)))))
    def test_constant_changes_are_never_shown(self):
        with self.assertRaises(t.Torn):self.capture(Redrawing(range(1,200),steady=False))
    def test_another_screen_is_never_mixed_in(self):
        with self.assertRaises(t.Torn):self.capture(Redrawing(()),screens=lambda n:0x202 if n<3 else 0x108)
if __name__=='__main__':unittest.main()
