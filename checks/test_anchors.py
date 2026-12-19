"""Tests for find_anchors.py on made-up programs. No firmware needed."""
import random,struct,unittest
import find_anchors as f

class Finder(unittest.TestCase):
    def program(self,seed,shift):
        """Plausible instructions; calls and addresses differ with `shift`, the way two cameras differ."""
        r=random.Random(seed);out=bytearray();where=[]
        while len(out)<6000:
            where.append(len(out));k=r.randrange(6)
            if k==0:out+=b'\xdd'+struct.pack('<i',r.randrange(1<<20)+shift)+bytes([r.randrange(4)*16,r.randrange(40)])
            elif k==1:out+=b'\xfc\xa4'+struct.pack('<I',0x61000000+r.randrange(1<<20)+shift)
            elif k==2:out+=bytes([0x2c+r.randrange(4)])+struct.pack('<H',r.randrange(1<<16))
            elif k==3:out+=b'\xf8'+bytes([r.randrange(0,16),r.randrange(256)])
            elif k==4:out+=bytes([0xc8,r.randrange(5,90)])
            else:out+=bytes([0xe0+r.randrange(16)])
        return bytes(out),where
    def test_found_after_everything_moved(self):
        a,where=self.program(1,0);b,_=self.program(1,0x1234);b=bytes(500)+b
        for k in where[60:200:20]:
            r=f.locate(a,b,k);self.assertEqual((k+500,'strong'),(r['at'],f.grade(r)))
    def test_twice_is_several_and_missing_is_none(self):
        a,where=self.program(2,0);k=where[90];r=f.locate(a,a+a,k)
        self.assertEqual(('several',None,[k,k+len(a)]),(f.grade(r),r['at'],r['others']))
        self.assertEqual('none',f.grade(f.locate(a,a*20,k)));self.assertEqual('none',f.grade(f.locate(a,self.program(3,0)[0],k)))
    def test_memory_address_is_read_from_the_same_code(self):
        a,where=self.program(4,0);b,_=self.program(4,0x40);spot=next(k for k in where[60:] if a[k]==0xfc);v=struct.unpack_from('<I',a,spot+2)[0]
        got=f.memory(a,bytes(500)+b,[v,v+8,0x62fffff0]);self.assertEqual((v+0x40,1,0),tuple(got[v][x] for x in('other','agree','near')))
        self.assertEqual((v+0x48,8),(got[v+8]['other'],got[v+8]['near']));self.assertIsNone(got[0x62fffff0])
    def test_sizes(self):
        for raw,n in ((b'\xdd',7),(b'\xdc',5),(b'\xcd',5),(b'\xcc',3),(b'\xfc',6),(b'\xfa',4),(b'\xf8',3),(b'\x80',2),(b'\x81',1),(b'\x2c',3),(b'\x28',2),(b'\xcb',1),(b'\xf9',None)):self.assertEqual(n,f.size(raw+bytes(8),0),raw)
if __name__=='__main__':unittest.main()
