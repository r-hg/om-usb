"""Tests for load_order.py on a made-up camera program. No firmware needed.

  python -B checks/test_load_order.py                  the made-up program
  python -B checks/test_load_order.py OFFICIAL.BIN     also builds U5f from the maker's E-P7 1.1 download and checks that
"""
import contextlib,io,json,struct,sys,tempfile,unittest
from pathlib import Path
import load_order as o

BASE=0x60020020;SIZE=0x180000;COUNT=6;WORD=0xa2100000;DONE=0xa2100010
START={n:BASE+0x20000*n+0xe0 for n in range(1,COUNT+1)};END={n:START[n]+0x10000 for n in START}
SITE,LATER,OURS=START[2]+0x400,START[5]+0x8000,START[1]+0x8000                         # an Olympus routine, our code (loads later), our guard (loads early)
w=lambda v:struct.pack('<I',v)

def official(packed=()):
    """Six sections. Task A loads 1, waits for 4 and loads 5. Task B loads 2, 3 and 4, waits for 5 and loads 6."""
    m=bytearray(b'\xff'*SIZE);at=lambda a:a-BASE
    def put(a,*parts):
        for p in parts:m[at(a):at(a)+len(p)]=p;a+=len(p)
        return a
    call=lambda a,to:b'\xcd'+struct.pack('<h',to-a)+b'\0\0';loader,ends,table,a=BASE+0x1000,BASE+0x1200,BASE+0x2000,BASE+0x400
    sleep=b'\x80\x02\xdd'+struct.pack('<i',0x100)+b'\0\0';wait=lambda v:b'\xfc\xa4'+w(DONE)+b'\xf8\xec'+bytes([v])+b'\xc9\x0d'+sleep+b'\xca\xec'
    load=lambda a,n:(b'\x80'+bytes([n])+call(a+2,loader)+b'\xfc\xa4'+w(DONE)+b'\xf8\xe4'+bytes([1<<n])+b'\xfc\x81'+w(DONE))
    for step in ('1','w4','5','ret','w1','2','3','4','w5','6','ret'):
        a=put(a,b'\xf0\xfc' if step=='ret' else wait(1<<int(step[1])) if step[0]=='w' else load(a,int(step)))
    a=put(loader,b'\x83\x2b\xff');a=put(a,call(a,ends),b'\xfc\xd3'+w(table),b'\x80\x01\xf2\x9c\xfc\xa5'+w(WORD)+b'\xf2\x14\xfc\x81'+w(WORD)+b'\xdf\0\0')
    put(a,b'\xfc\xa4'+w(WORD)+b'\xf2\x08\xc9\x0d'+sleep+b'\xca\xee\xf0\xfc')
    put(ends,*[b'\xfc\xcc'+w(END[n])+b'\xf0\xfc' for n in START])
    put(table,*[w(START[n])+w(START[n]-0x20000000)+w(1 if n in packed else 0 if packed else START[n]) for n in START])
    for n in START:put(START[n],*[b'\x80\x01\xfc\xa4'+w(0xa2200000+k*4)+b'\xa0\x05\xc8\x04\xf8\xe0\x0f\xcb\xcb\xf0\xfc' for k in range(120)])
    put(BASE+0x3000,*[w(START[2]+0x400) for _ in range(8)])
    put(END[1]+0x1000,bytes(range(1,200)))                                              # starting values between two sections
    return bytes(m)

def jump(a,to):return b'\xdc'+struct.pack('<i',to-a)

class LoadOrder(unittest.TestCase):
    def setUp(self):self.old=official();self.new=bytearray(self.old)
    def put(self,a,*parts):
        for p in parts:self.new[a-BASE:a-BASE+len(p)]=p;a+=len(p)
        return a
    def asked(self):
        rows,loose=o.Check(bytes(self.new),self.old).findings();return sorted({(r['site'],r['later']) for r in rows}),loose
    def hook(self,*guard):
        """A jump in section 2 to our guard in section 1, which goes on to our code in section 5."""
        site=SITE+2;self.put(site,jump(site,OURS));a=self.put(OURS,*guard);self.put(a,jump(a,LATER));self.put(LATER,b'\x80\x07\xf0\xfc');return site
    def test_order_comes_from_the_waits_not_from_the_calls(self):
        L=o.Layout(self.old);self.assertEqual((BASE,WORD,list(range(COUNT+1))),(L.base,L.word,[p[0] for p in L.parts]))
        self.assertEqual([(START[n],END[n]) for n in START],[p[1:3] for p in L.parts[1:]]);self.assertEqual(0b11110,L.before[5]);self.assertEqual(0b111110,L.before[6])
    def test_nothing_changed(self):self.assertEqual(([],[]),self.asked())
    def test_jump_into_a_later_section(self):
        self.put(SITE+2,jump(SITE+2,LATER));self.put(LATER,b'\xf0\xfc');self.assertEqual(([(SITE+2,5)],[]),self.asked())
    def test_jump_into_an_earlier_section(self):
        self.put(LATER-0x7c00+2,jump(LATER-0x7c00+2,OURS));self.put(OURS,b'\x80\x07\xf0\xfc');self.assertEqual(([],[]),self.asked())
    def test_through_our_own_early_code(self):
        site=self.hook();self.assertEqual(([(site,5)],[]),self.asked())
    def test_guards_that_work(self):
        for g in (b'\xfc\xa4'+w(WORD)+b'\xf8\xec\x10\xc9\x04\xf0\xfc',                  # btst 10,d0 · bne on
                  b'\xfc\xa8'+w(WORD)+b'\xf8\xec\x10\xc9\x04\xf0\xfc',                  # the same on one byte
                  b'\xfc\xa4'+w(WORD)+b'\xfc\xec'+w(0x10)+b'\xc9\x04\xf0\xfc',
                  b'\xfc\xa4'+w(WORD-0x40000000)+b'\xf8\xec\x20\xc9\x04\xf0\xfc',       # section 6 loads after 5, so it proves 5
                  b'\xfc\xa4'+w(WORD)+b'\xf8\xe0\x1f\xa0\x1f\xc8\x04\xf0\xfc'):         # and 1f · cmp 1f · beq on
            self.setUp();self.hook(g);self.assertEqual(([],[]),self.asked(),g.hex())
    def test_guards_that_do_not(self):
        for g in (b'\xfc\xa4'+w(WORD)+b'\xf8\xec\x10\xc8\x04\xf0\xfc',                  # the wrong way round
                  b'\xfc\xa4'+w(WORD)+b'\xf8\xec\x08\xc9\x04\xf0\xfc',                  # tests section 4
                  b'\xfc\xa4'+w(WORD+8)+b'\xf8\xec\x10\xc9\x04\xf0\xfc',                # another word
                  b'\xfc\xa4'+w(WORD)+b'\x80\x10\xf8\xec\x10\xc9\x04\xf0\xfc',          # the register was overwritten
                  b'\xfc\xa4'+w(WORD)+b'\xf8\xec\x30\xc9\x04\xf0\xfc',                  # either of two sections
                  b'\xfc\xa4'+w(WORD)+b'\xf8\xec\x10\xa0\x00\xc9\x04\xf0\xfc'):         # the result was lost before the branch
            self.setUp();site=self.hook(g);self.assertEqual(([(site,5)],[]),self.asked(),g.hex())
    def test_table_entry(self):
        a=BASE+0x3000+8;self.put(a,w(LATER));self.put(LATER,b'\xf0\xfc');self.assertEqual(([(a,5)],[]),self.asked())
    def test_routine_we_also_call_ourselves_is_still_looked_at(self):
        """The added code calls the maker's routine it hooked. The maker calls it too, perhaps before section 5 is there."""
        table=BASE+0x3000+8;self.put(table,w(LATER));a=self.put(LATER,b'\x80\x07'*60);self.put(a,b'\xdd'+struct.pack('<i',SITE-a)+b'\0\0\xf0\xfc')
        self.put(SITE,jump(SITE,LATER));self.assertEqual([(table,5),(SITE,5)],self.asked()[0])
    def test_bytes_that_are_never_loaded(self):
        self.put(END[2]+0x100,b'\x80\x07\xf0\xfc');rows,_=o.Check(bytes(self.new),self.old).findings();self.assertEqual([END[2]+0x100],[r['site'] for r in rows])
    def test_jump_to_a_place_that_is_never_loaded(self):
        self.put(SITE+2,jump(SITE+2,END[1]+0x1000));rows,_=o.Check(bytes(self.new),self.old).findings();self.assertEqual([(SITE+2,'jump to a place that is never loaded')],[(r['site'],r['what']) for r in rows])
    def test_starting_values_between_sections_are_data(self):
        self.put(END[1]+0x1010,b'\x55');c=o.Check(bytes(self.new),self.old);self.assertEqual(([],[]),c.findings());self.assertEqual([END[1]+0x1010],c.data)
    def test_replaced_routine_nobody_jumps_to_is_reported(self):
        self.put(START[3],b'\x80\x07'*60+b'\xf0\xfc');c=o.Check(bytes(self.new),self.old);rows,loose=c.findings();self.assertEqual(1,len(rows)+len(loose))
    def test_compressed_section(self):
        self.old=official(packed=(4,));self.new=bytearray(self.old);self.put(START[4]+0x402,b'\x80\x07')
        rows,_=o.Check(bytes(self.new),self.old).findings();self.assertEqual(['change in a compressed section, which this tool cannot read'],[r['what'] for r in rows])
    def test_an_unknown_program_is_refused(self):
        with self.assertRaises(o.Stop):o.Layout(bytes(SIZE))

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            def run(*words):
                with contextlib.redirect_stdout(io.StringIO()) as out:code=o.main([str(w) for w in words])
                return code,out.getvalue()
            old,one,two=(Path(d)/n for n in('old.bin','one.bin','two.bin'));old.write_bytes(self.old)
            self.put(SITE+2,jump(SITE+2,LATER));self.put(LATER,b'\xf0\xfc');one.write_bytes(self.new);self.put(SITE+42,jump(SITE+42,LATER));two.write_bytes(self.new)
            self.assertEqual(0,run('show',old)[0]);self.assertEqual(0,run('check',old,old)[0]);self.assertEqual(1,run('check',one,old)[0]);self.assertEqual(0,run('check',one,old,'--good',one)[0])
            code,text=run('check',two,old,'--good',one,'--json');got=json.loads(text);self.assertEqual((1,False,['%08X'%(SITE+42)]),(code,got['ok'],[r['site'] for r in got['look_at']]))

class Real(unittest.TestCase):
    def test_u5f(self):
        import build as b
        old=o.program(OFFICIAL);new=bytearray(b.patch(old,b.pins()));known=o.settled(old)
        def asked():
            rows,loose=o.Check(bytes(new),old).findings();return sorted({r['site'] for r in rows if (r['site'],r['at'],r['to']) not in known}),loose
        c=o.Check(old,old);self.assertIsNone(c.one(0x100,8));self.assertEqual((c.L.with_section(9),False),c.one(0x100,32))      # section 9 doesn't fit in one byte
        self.assertEqual(([],[]),asked());k=0x60210ea9-0x60020020;self.assertEqual(0xc8,new[k])
        new[k]=0xc9;self.assertEqual(([0x6054d365],[]),asked())                          # the guard turned round: what restarted the camera at every start

if __name__=='__main__':
    OFFICIAL=sys.argv.pop(1) if len(sys.argv)>1 and not sys.argv[1].startswith('-') else None
    if not OFFICIAL:del Real
    unittest.main()
