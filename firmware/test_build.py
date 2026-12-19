"""Independent decode and corruption tests. Reads a private official download, never writes firmware."""
from pathlib import Path
import copy,sys
import numpy as np
import build as b

def rejects(reason,fn,*args):
    try:fn(*args)
    except ValueError as e:
        b.need(reason in str(e),str(e))
        return 1
    raise AssertionError('accepted a damaged input: '+reason)

def main(path):
    d=b.pins()
    stock=path.read_bytes()
    pkg=b.build(stock,d)
    def independent(block):
        arr=np.frombuffer(block,dtype=np.uint8,offset=32,count=26214336).reshape((-1,16))
        return np.bitwise_not(arr[:,[1,3,0,2,6,4,7,5,11,10,9,8,13,14,12,15]]).tobytes()
    for raw,expected in [(stock,d['stock_main']),(pkg,d['main'])]:
        b.need(b.sha(independent(raw))==expected,'independent decoder')
    s=independent(stock)
    a=bytearray(independent(pkg))
    b.need(pkg[26214400:]==stock[26214400:52428800],'OSD altered')
    b.need(sum(x!=y for x,y in zip(a,s))==15575,'delta')
    b.need(b.reverse(a,s,d)==s,'reverse')
    tested=rejects('official',b.build,stock[:-1],d)
    tested+=rejects('component sum',b.unpack,pkg[:64]+bytes([pkg[64]^1])+pkg[65:])
    bad=copy.deepcopy(d)
    bad['edits'][0]['pre_sha256']=''
    tested+=rejects('preimage',b.patch,s,bad)
    bad=copy.deepcopy(d)
    bad['edits'][0]['post_sha256']=''
    tested+=rejects('postimage',b.patch,s,bad)
    bad=copy.deepcopy(d)
    bad['edits'][0]['parts']=[[-1,1]]
    tested+=rejects('source range',b.patch,s,bad)
    for h,(n,_,_) in d['hooks'].items():
        i=int(h,16)-b.BASE+int(n!=4)
        a[i]^=1
        tested+=rejects('hook',b.audit,a,d)
        a[i]^=1
    for i,why in [(0x607e26c6,'callback'),(0x607e26dc,'callback'),(0x607e65ba,'marker'),(0x611991d7,'recovery index'),(0x60cc96c4,'hold flag')]:
        i-=b.BASE
        a[i]^=1
        tested+=rejects(why,b.audit,a,d)
        a[i]^=1
    for op in [249,251,253,254]:
        i=0x607e2610-b.BASE
        orig=a[i]
        a[i]=op
        tested+=rejects('instruction',b.audit,a,d)
        a[i]=orig
    for e in d['edits']:
        for part in e['parts']:
            if isinstance(part,str):b.need(bytes.fromhex(part) not in s,'use a stock reference')
    b.need(b.sha(a)==d['main'],'test did not restore scratch memory')
    print('PASS. Independent decode, literal scan, reversal and',tested,'negative tests.')
if __name__=='__main__':main(Path(sys.argv[1]))
