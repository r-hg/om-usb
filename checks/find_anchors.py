"""Find where om-usb's hooks and stock calls live in another camera's firmware. Needs only two official downloads: no disassembler.

  python -B checks/find_anchors.py EP7_OFFICIAL OTHER_OFFICIAL [--out FILE.json] [--base HEX]

EP7_OFFICIAL    the maker's E-P7 1.1 download
OTHER_OFFICIAL  the other camera's official download, or its decoded MAIN program

How: each E-P7 spot is read as a run of instructions, the parts that always differ between cameras (addresses, jump distances) are
blanked, and the rest is searched for in the whole other program. Grades:
  strong  one place only, 20 or more instructions in a row are the same
  good    one place only, 10 or more
  lead    one place only, shorter, or only the kind of instructions matches. Read the code before you trust it
  several the same code is in 2 to 12 places, listed under "others". Read each one
  none    not found. It may have changed, or sit in a compressed part of that firmware
It also looks for the camera memory our code uses (kind "memory"): it finds E-P7 code that uses the same address, finds that code in the
other camera and reads the address there. "agree" says how many places gave the same answer, "same" how close the code is:
  strong  3 or more places agree    good  2 places    lead  1 place, or worked out from a neighbour up to 64 bytes away ("near")
Even "strong" means the code looks the same. It never proves that a patch is safe. Files only: no camera, no writes except --out.
Keep the output private if you add bytes to it; as written it holds addresses only.
"""
import argparse,json,re,struct,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'firmware'))
import build as b

def size(m,k):
    """Length of the base MN10300 instruction at offset k, or None."""
    o=m[k]
    if o<0x10:return 1 if o&3==0 else 3
    if o<0x20:return 1
    if o<0x30:return 3 if o&0xc in(4,0xc) else 2
    if o<0x3c:return 3
    if o<0x40:return 1
    if o<0x50:return 1 if o&3<2 else 2
    if o<0x58:return 1
    if o<0x60:return 2
    if o<0x80:return 1
    if o<0xc0:return 2 if o&3==o>>2&3 else 1
    if o<0xcb:return 2
    if 0xd0<=o<=0xda or 0xe0<=o<=0xef:return 1
    if 0xf0<=o<=0xf6:return 2
    return {0xcb:1,0xcc:3,0xcd:5,0xce:2,0xcf:2,0xdb:1,0xdc:5,0xdd:7,0xde:3,0xdf:3,0xf8:3,0xfa:4,0xfc:6,0xff:1}.get(o)

def decode_file(raw):
    """(MAIN program, came from a package?). The header gives the length; the maker's checksum must come out as zero."""
    n=struct.unpack_from('<I',raw,12)[0] if len(raw)>64 else 0
    if 1<<20<n<=len(raw)-64 and n%16==0 and struct.unpack_from('<H',raw,20)[0]==256:
        a=b.convert(raw[32:32+n])
        if (b.total(a)+b.total(raw[:32])+b.total(raw[n+32:n+64]))&0xffffffff==0:return a,True
    return bytes(raw),False

def find_base(m):
    """Load address: the one that makes most pointers land on the first letter of a text."""
    import numpy as np
    x=np.frombuffer(m,'u1');w=np.frombuffer(m[:len(m)//4*4],'<u4');w=np.unique(w[(w>=0x60020000)&(w<0x64000000)]).astype('i8');score={}
    text=(x>=32)&(x<127)
    for base in (0x60021020,0x60020020,0x60022020,0x60020000,0x60021000):
        k=w-base;k=k[(k>0)&(k<len(m)-4)];score[base]=int((~text[k-1]&(x[k-1]==0)&text[k]&text[k+1]&text[k+2]&text[k+3]).sum())
    order=sorted(score,key=score.get,reverse=True)
    return order[0] if score[order[0]]>1000 and score[order[0]]>3*score[order[1]] else None

def blank(m,k,n,loose):
    """One instruction as (bytes, mask): 1 = must match, 0 = differs between cameras."""
    o=m[k];x=m[k:k+n];keep=b'\1'*n
    if o==0xdc:keep=b'\1\0\0\0\0'
    elif o==0xdd:keep=b'\1\0\0\0\0\1\1'
    elif o==0xcc:keep=b'\1\0\0'
    elif o==0xcd:keep=b'\1\0\0\1\1'
    elif 0xc0<=o<=0xca:keep=b'\1\0'
    elif o==0xfa and x[1]==255:keep=b'\1\1\0\0'
    elif o==0xfc and (loose or x[1]==255 or struct.unpack_from('<I',x,2)[0]>>28 in(6,9,10)):keep=b'\1\1\0\0\0\0'
    elif loose and n>1:
        c=2 if 0xf0<=o<=0xfa else 1
        keep=b'\1'*c+b'\0'*(n-c)
    return x,keep

def search(o,data,mask,most=2):
    """Up to `most` places in o that match. Looks for the rarest-looking fixed run first, then checks the rest."""
    runs=[(q.start(),q.end()) for q in re.finditer(b'\1+',mask)]
    if not runs:return None
    s,e=max(runs,key=lambda r:(min(r[1]-r[0],12),len(set(data[r[0]:r[1]]))));key=data[s:e]
    if len(key)<4:return None
    pat=re.compile(b''.join(re.escape(data[k:k+1]) if mask[k] else b'[\s\S]' for k in range(len(data))))
    hits=[];k=o.find(key);seen=0
    while k>=0 and len(hits)<most:
        seen+=1
        if seen>20000:return None
        if k>=s and pat.match(o,k-s):hits.append(k-s)
        k=o.find(key,k+1)
    return hits

def align(m,k,back=96):
    """Instruction starts that lead to offset k, chosen by the most start points that agree."""
    best={}
    for s in range(max(0,k-back),k+1):
        i=s;path=[]
        while i<k:
            n=size(m,i)
            if not n:break
            path.append(i);i+=n
        if i==k:
            for p in path:best[p]=best.get(p,0)+1
    path=[];i=k
    if best:
        good=sorted(p for p in best if best[p]>=2);i=min(good) if good else k
        while i<k:
            n=size(m,i)
            if not n or i+n>k:return [k]
            path.append(i);i+=n
    path.append(k)
    return path

def locate(m,o,k,limit=30,strict=False):
    """Best place in o for offset k of m: dict(at=offset, same=instructions in a row, how=...). strict skips the slow, loose search."""
    starts=align(m,k);i=k+size(m,k) if size(m,k) else k+1;after=0
    while after<limit and i<len(m)-8 and size(m,i):starts.append(i);i+=size(m,i);after+=1
    at=starts.index(k);best=None;many=None
    for loose in (False,) if strict else (False,True):
        for n in (30,20,14,10,7):
            if n>len(starts):continue
            votes={}
            for s in range(max(0,at-n+1),min(at,len(starts)-n)+1,1 if n<14 else 3):
                w=starts[s:s+n];fixed=sum(1 for x in w if m[x] not in(0xcb,0xff))
                if fixed<n*2//3 or len({m[x] for x in w})<4:continue
                parts=[blank(m,x,size(m,x),loose) for x in w]
                hits=search(o,b''.join(p[0] for p in parts),b''.join(p[1] for p in parts))
                if hits is None:continue
                if len(hits)==1:votes[hits[0]+k-w[0]]=votes.get(hits[0]+k-w[0],0)+1
                elif len(hits)>1 and not loose and n>=10:
                    if many is None or many['same']<n:many=dict(at=None,same=n,loose=loose,others=[],w=w)
            real=[v for v in votes if v is not None]
            if len(real)==1:
                best=dict(at=real[0],same=n,loose=loose,windows=votes[real[0]]);break
            if len(real)>1:break
        if best:break
    if best and (not best['loose'] or many is None):return best
    if many:
        w=many.pop('w');parts=[blank(m,x,size(m,x),False) for x in w]
        hits=search(o,b''.join(p[0] for p in parts),b''.join(p[1] for p in parts),13)
        if hits and len(hits)<=12:many['others']=[h+k-w[0] for h in hits];return many
    return best

def memory(m,o,wanted,places=8):
    """{address: dict(other, agree, same, near)} for data addresses, read from matching code in the other program."""
    def sites(v):
        key=struct.pack('<I',v);k=m.find(key);out=[]
        while k>=0 and len(out)<places:
            if k>2 and m[k-2]==0xfc and size(m,k-2)==6:out.append(k-2)
            k=m.find(key,k+1)
        return out
    seen={}
    def read(v,most=places):
        votes={};same={}
        for k in sites(v)[:most]:
            if k not in seen:seen[k]=locate(m,o,k,strict=True)
            g=seen[k]
            if not g or g['at'] is None or g['loose'] or o[g['at']:g['at']+2]!=m[k:k+2]:continue
            x=struct.unpack_from('<I',o,g['at']+2)[0]
            if x>>28!=v>>28 or (x-v)%2:continue
            votes[x]=votes.get(x,0)+1;same[x]=max(same.get(x,0),g['same'])
            if votes[x]==3:break
        top=sorted(votes,key=votes.get,reverse=True)
        return dict(other=top[0],agree=votes[top[0]],same=same[top[0]],near=0) if top and (len(top)==1 or votes[top[0]]>votes[top[1]]) else None
    out={}
    for v in wanted:
        got=read(v);start=len(seen)
        for d in (x for n in range(1,65) for x in (n,-n)) if got is None else ():
            if len(seen)-start>=12:break                # the useful neighbours are the close ones, and each look is slow
            got=read(v-d,3) if sites(v-d) else None
            if got and (got['other']+d-v)%4==0:got.update(other=got['other']+d,near=d);break
            got=None
        out[v]=got
    return out

def our_memory(m,d):
    """The camera's own data addresses that om-usb's code uses, from the code itself."""
    a=b.patch(m,d);found=set()
    for start,sizes in d['code'].items():
        i=int(start,16)-b.BASE
        for n in map(int,sizes):
            if n==6 and a[i]==0xfc and a[i+1]!=255:found.add(struct.unpack_from('<I',a,i+2)[0])
            i+=n
    return sorted(v for v in found if (b.BASE+b.LEN<=v<0x63000000 or 0xA0000000<=v<0xB0000000) and not 0xA360EE00<=v<0xA360FF00)

def grade(r):
    if r is None:return 'none'
    if r.get('others'):return 'several'
    if r['loose']:return 'lead'
    return 'strong' if r['same']>=20 else 'good' if r['same']>=10 else 'lead'

def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('ep7',type=Path);cli.add_argument('other',type=Path);cli.add_argument('--out',type=Path);cli.add_argument('--base');cli.add_argument('--name',help='camera name to write in the map')
    a=cli.parse_args(argv);d=b.pins();raw=a.ep7.read_bytes();b.need(b.sha(raw)==b.STOCK,'EP7_OFFICIAL is not the untouched E-P7 1.1 download')
    m=bytes(b.unpack(raw));head=a.other.read_bytes();o,packed=decode_file(head);base=int(a.base,16) if a.base else find_base(o)
    b.need(base is not None,'Cannot tell the load address. Is this an official download or a decoded MAIN? Give --base HEX if you know it.')
    rooms=[(int(e['va'],16),int(e['va'],16)+e['size']) for e in d['edits'] if m[int(e['va'],16)-b.BASE:int(e['va'],16)-b.BASE+4]==b'\xff'*4 or e['size']>12]
    inside=lambda x:any(p<=x<q for p,q in rooms) or 0x607C9000<=x<0x607E6800
    why={};[why.setdefault(int(h,16),('hook',r)) for h,(n,t,r) in d['hooks'].items() if n!=4 and not inside(int(h,16))]
    for x in d['external']:
        if not inside(int(x,16)) and int(x,16) not in why:why[int(x,16)]=('stock code om-usb calls or returns to','')
    rows=[]
    for n,(x,(kind,role)) in enumerate(sorted(why.items(),key=lambda q:(q[1][0]!='hook',q[0]))):
        r=locate(m,o,x-b.BASE);g=grade(r);at='%08X'%(r['at']+base) if r and r['at'] is not None else None
        row=dict(ep7='%08X'%x,kind=kind,role=role,grade=g,other=at,same=r['same'] if r else 0)
        if g=='several':row['others']=['%08X'%(h+base) for h in r['others']]
        rows.append(row);print('%-8s %-10s %-9s %-7s %s'%('%08X'%x,at or ('%d places'%len(r['others']) if g=='several' else '-'),g,'%d same'%r['same'] if r else '','HOOK '+role if kind=='hook' else ''),flush=True)
    for x,r in memory(m,o,our_memory(m,d)).items():
        g='none' if r is None else 'lead' if r['near'] or r['agree']==1 else 'good' if r['agree']==2 else 'strong'
        row=dict(ep7='%08X'%x,kind='memory',role='',grade=g,other='%08X'%r['other'] if r else None,same=r['same'] if r else 0)
        if r:row.update(agree=r['agree'],near=r['near'])
        rows.append(row);print('%-8s %-10s %-9s %-7s %s'%(row['ep7'],row['other'] or '-',g,'%d agree'%r['agree'] if r else '','MEMORY'),flush=True)
    tally={k:{g:sum(r['kind']==k and r['grade']==g for r in rows) for g in('strong','good','lead','several','none')} for k in('hook','stock code om-usb calls or returns to','memory')}
    model='E'+head[2:4].hex()[:3] if packed else None;v=struct.unpack_from('<I',head,16)[0] if packed else 0
    result=dict(om_usb=d['name'],camera=a.name or model,firmware='%x.%x'%(v>>12,v>>8&15) if v else None,other_main_sha256=b.sha(o),other_main_bytes=len(o),base='%08X'%base,tally=tally,rows=rows)
    if a.out:
        with a.out.open('x',encoding='utf-8') as f:json.dump(result,f,indent=1)
    print(json.dumps(dict(base='%08X'%base,tally=tally)))
    return 0

if __name__=='__main__':
    sys.dont_write_bytecode=True
    try:sys.exit(main())
    except (OSError,ValueError) as e:print('STOP. '+str(e));sys.exit(1)
