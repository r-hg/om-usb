"""Tests for merge.py on made-up custom firmwares. Reads a private official download, never writes firmware.   test_merge.py OFFICIAL"""
import contextlib,io,json,struct,sys,tempfile
from pathlib import Path
import build as b,merge as m

def main(path):
    d=b.pins();official=path.read_bytes();stock=bytes(b.unpack(official));ours={int(e['va'],16):e for e in d['edits']};n=0
    with tempfile.TemporaryDirectory() as folder:
        f=Path(folder)/'custom.bin'
        def go(*changes,raw=None,args=()):
            nonlocal n;n+=1
            x=bytearray(stock)
            for a,data in changes:x[a-b.BASE:a-b.BASE+len(data)]=data
            f.write_bytes(raw(x) if raw else x);out=io.StringIO()
            with contextlib.redirect_stdout(out):code=m.main([str(f),str(path),*args])
            return code,json.loads(out.getvalue().splitlines()[-1]),bytes(x)
        need=b.need
        c,r,_=go();need(c==0 and r['merged_main_sha256']==d['main'],'stock plus om-usb must be the released build')
        spot=0x61700000;mine=bytes(v^255 for v in stock[spot-b.BASE:spot-b.BASE+20])
        c,r,x=go((spot,mine));need(c==0 and r['free']==len(d['edits']) and not r['moved'],'an unrelated change fits')
        target=Path(folder)/'out';c,r,x=go((spot,mine),(m.EARLY[0],b'\x01'*28),raw=lambda x:b.pack(bytes(x),official)+b'your other parts',args=('--out',str(target)))
        need(c==0 and len(r['moved'])==1,'the guard moves by itself')
        made=Path(r['written']).read_bytes();out=bytes(b.unpack(made));need(made.endswith(b'your other parts'),'other parts of the file are kept')
        need(out[spot-b.BASE:spot-b.BASE+20]==mine and out[m.EARLY[0]-b.BASE:m.EARLY[0]-b.BASE+28]==b'\x01'*28,'your changes are kept')
        new=int(r['moved'][0][1],16);need(m.target(out,0x6054D365)[0]==new and m.target(out,new+11)[0]==m.target(bytes(m.merge(stock,stock,d,m.compare(stock,stock,d))),m.EARLY[0]+11)[0],'the moved guard is wired up')
        taken=(m.EARLY[0]-4,b'\x01'*64);c,r,_=go(taken);need(c==0 and len(r['moved'])==2 and len({x[1] for x in r['moved']})==2,'both early pieces move by themselves')
        full=(0x602108EC,b'\x01'*(0x60211000-0x602108EC));c,r,_=go(full);need(c==3 and r['conflicts'][0]['part']=='start-up guard','no room for the guard')
        hook=next(int(h,16) for h,v in d['hooks'].items() if v[2]=='key_guard');c,r,_=go((hook,b'\xcb'*5));need(c==3 and [k['kind'] for k in r['conflicts']]==['hook'] and r['features_hit']==['buttons'],'same instruction')
        room=0x607E6000;c,r,_=go((room,b'\x01'*8));need(c==3 and r['conflicts'][0]['kind']=='code space','code space')
        c,r,_=go((spot,struct.pack('<I',0x6360FD24)));need(c==3 and r['conflicts'][0]['kind']=='memory','shared memory, cached address')
        c,r,_=go((spot,struct.pack('<I',room)));need(c==3 and r['conflicts'][0]['kind']=='pointer','pointer into our space')
        call=int(next(a for a in sorted(d['external']) if int(a,16)>0x60A00000),16);c,r,_=go((call,bytes([stock[call-b.BASE]^1])));need(c==0 and len(r['look_at'])==1,'a changed stock routine is pointed out')
        c,r,_=go(raw=lambda x:bytes(v^255 for v in x));need(c==2,'another program');c,r,_=go(raw=lambda x:b'not firmware'*99);need(c==2,'not firmware')
        c,r,_=go(raw=lambda x:m.merge(stock,stock,d,m.compare(stock,stock,d)));need(c==0 and 'already' in r['verdict'],'already merged')
        for bad in (['--move','607E6000:61700000'],['--move','60210EA0:6004BE00'],['--move','60210EA4:60210F00']):
            try:go(args=bad)
            except ValueError:continue
            raise AssertionError('accepted a bad move '+bad[1])
    print('PASS.',n,'made-up firmwares.')
if __name__=='__main__':sys.dont_write_bytecode=True;main(Path(sys.argv[1]))
