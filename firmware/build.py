"""E-P7 1.1 builder. Supply a local official file or explicitly opt into --fetch."""
import argparse, hashlib, json, os, struct, sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
STOCK='9d1610124ad98f6edae4540182205f06c9c703d9033ef0c4f19847193f95eaeb'
LEDGER='f4df6210be81b55b0093dda5fdf8d57aa1e0d2ac9e2e30ef880133ff4decd76d'
BASE=0x60020020
LEN=26214336
PERM=(1,3,0,2,6,4,7,5,11,10,9,8,13,14,12,15)
INV=bytes(range(255,-1,-1))
def need(ok,why):
    if not ok: raise ValueError(why)
def sha(x): return hashlib.sha256(x).hexdigest()
def pins():
    raw=(HERE/'edits.json').read_bytes()
    need(sha(raw)==LEDGER,'unexpected edit file')
    return json.loads(raw)
def convert(b,encode=False):
    out=bytearray(len(b))
    for x,y in enumerate(PERM):
        if encode: x,y=y,x
        out[x::16]=b[y::16].translate(INV)
    return bytes(out)
def total(b):
    need(sys.byteorder=='little','little-endian host required')
    return sum(memoryview(b).cast('I'))&0xffffffff
def unpack(b):
    need(len(b)>=LEN+64 and struct.unpack_from('<I',b,12)[0]==LEN and
         struct.unpack_from('<H',b,20)[0]==256,'wrong MAIN layout')
    a=convert(b[32:32+LEN])
    need((total(a)+total(b[:32])+total(b[LEN+32:LEN+64]))&0xffffffff==0,'component sum')
    return a
def pack(a,stock):
    head=stock[:32]
    tail=stock[32+LEN:60+LEN]
    check=struct.pack('<I',-(total(head)+total(a)+total(tail))&0xffffffff)
    return head+convert(a,True)+tail+check
def patch(a,d):
    need(sha(a)==d['stock_main'],'wrong decoded MAIN')
    result=bytearray(a)
    end=0
    for row in d['edits']:
        i=int(row['va'],16)-BASE
        n=row['size']
        need(0<=end<=i<i+n<=LEN and sha(a[i:i+n])==row['pre_sha256'],'range or preimage '+row['va'])
        image=bytearray()
        for op in row['parts']:
            if isinstance(op,str): image.extend(bytes.fromhex(op))
            else:
                p,k=op
                need(0<=p<p+k<=LEN,'source range')
                image.extend(a[p:p+k])
        need(len(image)==n and sha(image)==row['post_sha256'],'postimage '+row['va'])
        result[i:i+n]=image
        end=i+n
    need(sha(result)==d['main'],'unexpected patched MAIN')
    return result
def reverse(a,stock,d):
    need(sha(a)==d['main'] and sha(stock)==d['stock_main'],'wrong reversal input')
    back=bytearray(a)
    for e in reversed(d['edits']):
        i=int(e['va'],16)-BASE
        back[i:i+e['size']]=stock[i:i+e['size']]
    need(back==stock,'reverse mismatch')
    return back
def audit(a,d):
    starts=set()
    for addr,sizes in d['code'].items():
        i=int(addr,16)
        for size in sizes:
            n=int(size)
            need(i not in starts and 0<n<=7 and a[i-BASE] not in (249,251,253,254),'instruction '+hex(i))
            starts.add(i)
            i+=n
    def target(i):
        k=i-BASE
        op=a[k]
        if op in (0xdc,0xdd): f,t=1,'i'
        elif op in (0xcc,0xcd): f,t=1,'h'
        elif op in (0xfc,0xfa) and a[k+1]==255: f,t=2,'i' if op==0xfc else 'h'
        elif 0xc0<=op<=0xca: f,t=1,'b'
        else: raise ValueError('unrecognised transfer '+hex(i))
        return i+struct.unpack_from('<'+t,a,k+f)[0]
    for h,(size,t,name) in d['hooks'].items():
        i=int(h,16)
        j=struct.unpack_from('<I',a,i-BASE)[0] if size==4 else target(i)
        need(j==int(t,16) and j in starts,'hook '+name)
        if size!=4:
            need(a[i-BASE] in (0xdc,0xdd),'detour opcode')
            start=7 if a[i-BASE]==0xdd else 5
            need(all(v==203 for v in a[i-BASE+start:i-BASE+size]),'detour tail')
    external={int(k,16) for k in d['external']}
    for src,dest in d['branches'].items():
        i,j=int(src,16),int(dest,16)
        need(i in starts and target(i)==j and (j in starts or j in external),'transfer '+src)
    for site in (0x607e26c4,0x607e26da):
        need(struct.unpack_from('<I',a,site-BASE+2)[0]==0x607e2819 and 0x607e2819 in starts,'TPC callback')
    need(struct.unpack_from('<H',a,0x607e65ba-BASE)[0]==0x553b,'wrong body marker')
    need(a[0x611991d7-BASE]==69 and 0x60cc9692 in starts,'recovery index or body guard')
    need(struct.unpack_from('<I',a,0x60cc96c4-BASE)[0]==0xa360fd24,'hold flag')
    return len(starts)
def build(stock,d):
    need(sha(stock)==STOCK,'need the complete official E-P7 1.1 download')
    a=unpack(stock)
    need(pack(a,stock)==stock[:LEN+64],'stock round trip')
    b=patch(a,d)
    count=audit(b,d)
    package=pack(b,stock)+stock[LEN+64:52428800]
    need(sha(stock[:52428800])=='963f4dfe560e29216862c96284c92225f49977fd831a2ed60fa3ebbddf6d2327','restore package mismatch')
    need(sha(package)==d['package'] and unpack(package)==b,'output round trip')
    need(pack(reverse(b,a,d),stock)==stock[:LEN+64],'package reversal')
    print('Verified',count,'starts,',len(d['branches']),'transfers,',len(d['hooks']),'hooks and pointers')
    print('MAIN',sha(b))
    print('Package',sha(package))
    return package
def main():
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    sources=cli.add_mutually_exclusive_group(required=True)
    sources.add_argument('official',type=Path,nargs='?',help='local complete official E-P7 1.1 file')
    sources.add_argument('--fetch',action='store_true',help='download E-P7 1.1 from the maker over HTTPS')
    cli.add_argument('--restore',action='store_true',help='select unmodified stock MAIN and OSD instead of U5f')
    cli.add_argument('--write',action='store_true',help='write the selected package on a fixed Windows drive')
    args=cli.parse_args()
    ledger=pins()
    if args.fetch:
        from fetch import download
        stock=download(STOCK)
    else:
        need(args.official.stat().st_size==111017984,'wrong download length')
        stock=args.official.read_bytes()
    need(len(stock)==111017984 and sha(stock)==STOCK,'wrong official E-P7 1.1 SHA-256')
    if args.restore:
        package=stock[:52428800]
        need(sha(package)=='963f4dfe560e29216862c96284c92225f49977fd831a2ed60fa3ebbddf6d2327','stock package mismatch')
        print('Stock MAIN and OSD',sha(package))
    else:
        package=build(stock,ledger)
    if args.write:
        import ctypes
        path=Path.cwd().resolve()/('stock-1.1.pkg' if args.restore else 'U5f-main.pkg')
        need(sys.platform=='win32' and ctypes.windll.kernel32.GetDriveTypeW(path.anchor)==3,'use a local fixed disk')
        with path.open('xb') as f:
            f.write(package)
            f.flush()
            os.fsync(f.fileno())
        need(path.read_bytes()==package,'disk readback failed')
        print('Private stock restore' if args.restore else 'Private MAIN plus original OSD package',path)
    else: print('Check only. No file written.')
if __name__=='__main__':
    try: main()
    except (OSError,ValueError) as e: sys.exit('STOP. '+str(e))
