"""Put om-usb into another E-P7 1.1 firmware (yours, Caduceus, any mix), or say exactly why it cannot go in.

  python -B firmware/merge.py CUSTOM OFFICIAL [--move FROM:TO ...] [--out NEW_FOLDER]

CUSTOM    your firmware: an update file / package, or the decoded MAIN program
OFFICIAL  the maker's untouched E-P7 1.1 download
--move    put the om-usb piece that starts at FROM at TO instead (hex). The two start-up pieces move by themselves when their place is taken
--out     also write the merged file and merge-report.json into a new folder

Works on files only. It never opens a camera and never changes your files. The last line printed is one JSON object.
Exit 0 = fits (and written, with --out), 3 = needs changes first (see "conflicts"), 2 = not based on E-P7 1.1, 1 = bad input.
"""
import argparse,copy,json,struct,sys
from bisect import bisect_right
from pathlib import Path
import build as b

MEMORY=((0xA360FCA0,0xA360FF00,'om-usb session data'),(0xA360EE6C,0xA360EE70,'om-usb menu position'))
GROUPS=(('USB link',('register_live','reset','disconnect','dispatch','vendor','unknown','response','session','cancel','db_open','connect','resume')),
        ('start-up and worker task',('task','app_init','parent','start-up guard')),
        ('buttons',('key_guard','deliver','filter','buttons','button policy data','pc_post','cursor','rebind','tab default','tab selected','menu viewer','cursor cache')),
        ('photos',('done313','err341','record','unmount','qualified JPEG close','JPEG qualification','lever shutdown')),
        ('live view',('adopt','get_slot','publish','joined','movp','movp_set','wifi','wifi_set','wifi_error','picker','live view size','live view choice','borrow the picture memory')),
        ('recovery',('playback recovery event 69',)),
        ('old SDK commands switched off',('SDK isolation',)))
FIX={'code space':'Move your own code out of this range, or build om-usb from its edit list into another free range (docs/PORTING.md, "Moving our code").',
     'hook':'Both firmwares change the same instruction. Chain them: let the om-usb routine run, then jump to yours (docs/FIRMWARE-INTEGRATION.md, "Two changes at one place").',
     'memory':'Both firmwares use this memory. Move your variables; om-usb owns A360FCA0-A360FEFF and A360EE6C-A360EE6F.',
     'pointer':'Your code points into space om-usb fills. Point it somewhere else, or move that piece of your code.'}

def group(role):
    for name,roles in GROUPS:
        if any(role==r or r in('buttons','picker') and role.startswith(r) for r in roles):return name
    return 'code space'

def decoded(raw):
    """(MAIN program, wrapper or None). Accepts a decoded MAIN or anything that starts with a packed E-P7 MAIN component."""
    if len(raw)==b.LEN:return bytes(raw),None
    return b.unpack(raw),raw

def runs(x,y):
    """Ranges where two equal-length images differ."""
    out=[];n=len(x);step=4096
    for k in range(0,n,step):
        if x[k:k+step]==y[k:k+step]:continue
        for i in range(k,min(k+step,n)):
            if x[i]!=y[i]:
                if out and out[-1][1]==i:out[-1][1]=i+1
                else:out.append([i,i+1])
    return out

def compare(custom,stock,d):
    """What happens to every om-usb change on top of this firmware."""
    ours=sorted((int(e['va'],16)-b.BASE,int(e['va'],16)-b.BASE+e['size'],e) for e in d['edits'])
    conflicts,notes,apply,same=[],[],[],0
    hooks={int(h,16) for h in d['hooks']}
    for i,j,e in ours:
        now=custom[i:j]
        if now==stock[i:j]:apply.append(e)
        elif b.sha(now)==e['post_sha256']:same+=1
        else:
            g=group(e['role']);kind='hook' if i+b.BASE in hooks and g!='code space' else 'code space'
            conflicts.append(dict(at=e['va'],bytes=j-i,feature=g,part=e['role'],kind=kind,
                                  yours=now[:12].hex(),stock=stock[i:i+12].hex() if j-i>12 else stock[i:j].hex(),fix=FIX[kind]))
    starts=[i for i,_,_ in ours]
    def inside(x):
        k=bisect_right(starts,x)-1
        return ours[k] if k>=0 and x<ours[k][1] else None
    mine=[r for r in runs(custom,stock)]
    # Numbers in your changed bytes that point at our memory or into the space we fill.
    seen=set()
    for i,j in mine:
        if inside(i) and b.sha(custom[inside(i)[0]:inside(i)[1]])==inside(i)[2]['post_sha256']:continue
        for k in range(max(0,i-3),min(j,b.LEN-4)):
            w=struct.unpack_from('<I',custom,k)[0]
            if w==struct.unpack_from('<I',stock,k)[0]:continue
            for lo,hi,what in MEMORY:
                if lo&0x1fffffff<=w&0x1fffffff<hi&0x1fffffff and w>>28 in(6,9,10) and ('m',w) not in seen:
                    seen.add(('m',w));conflicts.append(dict(at='%08X'%(k+b.BASE),kind='memory',points_to='%08X'%w,feature=what,fix=FIX['memory']))
            hit=inside(w-b.BASE) if b.BASE<=w<b.BASE+b.LEN else None
            if hit is None and k>=1 and custom[k-1] in(0xdc,0xdd):
                t=k-1+struct.unpack_from('<i',custom,k)[0];hit=inside(t);w=t+b.BASE
            if hit and ('p',w) not in seen and group(hit[2]['role'])=='code space':
                seen.add(('p',w));conflicts.append(dict(at='%08X'%(k+b.BASE),kind='pointer',points_to='%08X'%w,feature='code space',fix=FIX['pointer']))
    # Stock routines we call or return to, changed by you: allowed, but worth a look.
    firsts=[r[0] for r in mine]
    for t in sorted(int(x,16)-b.BASE for x in d['external']):
        k=bisect_right(firsts,t+23)-1
        if k>=0 and mine[k][1]>t and not inside(t):
            notes.append(dict(at='%08X'%(t+b.BASE),note='om-usb calls or returns to this stock code and you changed it within 24 bytes. Check the two still agree.',used_by=d['external']['%08X'%(t+b.BASE)][:4]))
    return dict(apply=apply,same=same,conflicts=conflicts,notes=notes,your_ranges=len(mine),your_bytes=sum(j-i for i,j in mine))

def image(e,stock):
    return b''.join(bytes.fromhex(p) if isinstance(p,str) else stock[p[0]:p[0]+p[1]] for p in e['parts'])

def target(m,i):
    """Where the jump, branch or call at address i goes (None for other instructions): (target, field offset, field type)."""
    k=i-b.BASE;op=m[k]
    if op in(0xdc,0xdd):f,t=1,'i'
    elif op in(0xcc,0xcd):f,t=1,'h'
    elif op in(0xfc,0xfa) and m[k+1]==255:f,t=2,'i' if op==0xfc else 'h'
    elif 0xc0<=op<=0xca:f,t=1,'b'
    else:return None
    return i+struct.unpack_from('<'+t,m,k+f)[0],f,t

def move(d,stock,frm,to):
    """The same edit list with one whole piece at another address: every jump, pointer and constant that meets it is rewritten, then re-read and compared."""
    d=copy.deepcopy(d);row=[e for e in d['edits'] if int(e['va'],16)==frm]
    b.need(len(row)==1,'--move FROM must be the start of a piece in firmware/edits.json')
    row=row[0];n=row['size'];end=frm+n;new=lambda x:x-frm+to if frm<=x<end else x
    b.need(stock[frm-b.BASE:end-b.BASE]==b'\xff'*n,'only a piece that sits in empty space can be moved')
    b.need(b.BASE<=to and to+n<=b.BASE+b.LEN and stock[to-b.BASE:to-b.BASE+n]==b'\xff'*n,'the new place is not empty in the stock program')
    others=[(int(e['va'],16),e['size']) for e in d['edits'] if e is not row]
    b.need(all(to+n<=a or a+k<=to for a,k in others),'the new place overlaps another om-usb piece')
    m=bytearray(stock)
    for e in d['edits']:i=int(e['va'],16)-b.BASE;m[i:i+e['size']]=image(e,stock)
    old=bytes(m);m[frm-b.BASE:end-b.BASE]=stock[frm-b.BASE:end-b.BASE];m[to-b.BASE:to-b.BASE+n]=old[frm-b.BASE:end-b.BASE]
    starts=[]
    for a,z in d['code'].items():
        i=int(a,16)
        for k in z:starts.append((i,int(k)));i+=int(k)
    b.need(not any(i<end<i+k or i<frm<i+k for i,k in starts),'the piece would be cut inside an instruction')
    sites=[(i,k) for i,k in starts]+[(int(h,16),k) for h,(k,_,_) in d['hooks'].items() if k!=4]
    for i,k in sites:
        t=target(old,i)
        if t:
            dest,f,kind=t;at=new(i);rel=new(dest)-at
            try:struct.pack_into('<'+kind,m,at-b.BASE+f,rel)
            except struct.error:raise ValueError('a short jump at %08X cannot reach the new place. Move the neighbouring piece with it.'%i)
        elif k==6 and frm<=struct.unpack_from('<I',old,i-b.BASE+2)[0]<end:
            struct.pack_into('<I',m,new(i)-b.BASE+2,new(struct.unpack_from('<I',old,i-b.BASE+2)[0]))
    for h,(k,_,_) in d['hooks'].items():
        if k==4:i=int(h,16)-b.BASE;struct.pack_into('<I',m,i,new(struct.unpack_from('<I',old,i)[0]))
    for i,k in sites:
        t=target(old,i)
        b.need(t is None or target(m,new(i))[0]==new(t[0]),'self-check %08X'%i)
    covered=set()
    for i,k in starts:covered.update(range(i,i+k))
    for a,k in others+[(frm,n)]:
        for x in range(a,a+k-3):
            if x not in covered and frm<=struct.unpack_from('<I',old,x-b.BASE)[0]<end:raise ValueError('a data table at %08X points at this piece. Move it by hand.'%x)
    S=lambda x:'%08X'%x
    for e in d['edits']:
        a=new(int(e['va'],16));now=bytes(m[a-b.BASE:a-b.BASE+e['size']])
        if b.sha(now)!=e['post_sha256']:e.update(parts=[now.hex()],post_sha256=b.sha(now))
        if e is row:e.update(va=S(a),pre_sha256=b.sha(stock[a-b.BASE:a-b.BASE+n]))
    d['edits'].sort(key=lambda e:int(e['va'],16));w=lambda x:S(new(int(x,16)))
    d['code']={w(a):z for a,z in d['code'].items()};d['hooks']={h:[k,w(t),r] for h,(k,t,r) in d['hooks'].items()}
    d['branches']={w(a):w(x) for a,x in d['branches'].items()};d['external']={a:[w(x) for x in v] for a,v in d['external'].items()}
    d['moved']=d.get('moved',[])+[[S(frm),S(to),row['role']]]
    return d

EARLY=(0x60210EA0,0x60210EC0);EARLY_ROOM=(0x602108EC,0x60211000)      # must stay in this room: this part of the program is loaded first at power-on
def place_early(d,custom,stock,frm):
    """Highest free place for a piece that has to be there early (the start-up guard, the picture memory rule), with 4 empty bytes around it."""
    n=[e for e in d['edits'] if int(e['va'],16)==frm][0]['size'];lo,hi=(x-b.BASE for x in EARLY_ROOM)
    ours=[(int(e['va'],16)-b.BASE,int(e['va'],16)-b.BASE+e['size']) for e in d['edits']]
    for i in range((hi-n-4)//4*4,lo+4,-4):
        if custom[i-4:i+n+4]==stock[i-4:i+n+4]==b'\xff'*(n+8) and all(i+n+4<=x or y+4<=i for x,y in ours):return i+b.BASE
    return None

def merge(custom,stock,d,rep):
    b.need(not rep['conflicts'],'conflicts left')
    out=bytearray(custom)
    for e in rep['apply']:
        i=int(e['va'],16)-b.BASE
        new=image(e,stock);b.need(b.sha(new)==e['post_sha256'],'postimage '+e['va']);out[i:i+e['size']]=new
    b.audit(out,d)
    back=bytearray(out)
    for e in rep['apply']:
        i=int(e['va'],16)-b.BASE;back[i:i+e['size']]=stock[i:i+e['size']]
    b.need(back==custom,'taking om-usb out again does not give your firmware back')
    return bytes(out)

def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter,allow_abbrev=False)
    cli.add_argument('custom',type=Path);cli.add_argument('official',type=Path);cli.add_argument('--out',type=Path)
    cli.add_argument('--move',action='append',default=[],metavar='FROM:TO')
    a=cli.parse_args(argv);d=b.pins()
    official=a.official.read_bytes();b.need(b.sha(official)==b.STOCK,'OFFICIAL is not the untouched E-P7 1.1 download')
    stock=bytes(b.unpack(official));raw=a.custom.read_bytes()
    res=dict(om_usb=d['name'],custom_sha256=b.sha(raw),hardware='UNTESTED')
    def done(code,**k):
        res.update(k);print(json.dumps(res));return code
    try:custom,wrap=decoded(raw)
    except ValueError as e:return done(2,verdict='not an E-P7 1.1 firmware file',why=str(e))
    name={**d.get('older',{}),d['main']:d['name']}.get(b.sha(custom))
    if name==d['name']:return done(0,verdict='already om-usb '+name,written=None)
    if name:return done(2,verdict='this is om-usb '+name+' itself',why='Build the current version from the official download with firmware/build.py.')
    if custom!=stock and sum(custom[k:k+4096]==stock[k:k+4096] for k in range(0,b.LEN,4096))<b.LEN//4096//2:
        return done(2,verdict='not based on E-P7 1.1',why='Most of the program differs from stock 1.1. For another model or version see docs/PORTING.md.')
    for x in a.move:d=move(d,stock,*(int(y,16) for y in x.split(':')))
    rep=compare(custom,stock,d)
    for frm in EARLY:
        if any(c['at']=='%08X'%frm and c['kind']=='code space' for c in rep['conflicts']):
            to=place_early(d,custom,stock,frm)
            if to:d=move(d,stock,frm,to);rep=compare(custom,stock,d)
    for x in d.get('moved',[]):print('Moved %s from %s to %s.'%(x[2],x[0],x[1]))
    hit={c['feature'] for c in rep['conflicts']}
    print('Your firmware changes %d bytes in %d places. om-usb %s needs %d places: %d free, %d already the same, %d in conflict.'%(
        rep['your_bytes'],rep['your_ranges'],d['name'],len(d['edits']),len(rep['apply']),rep['same'],sum(c['kind'] in('hook','code space') for c in rep['conflicts'])))
    for c in rep['conflicts']:print('  CONFLICT %s  %-11s %s%s'%(c['at'],c['kind'],c['feature']+(' / '+c['part'] if 'part' in c else ''),' -> '+c['points_to'] if 'points_to' in c else ''))
    for n in rep['notes']:print('  LOOK AT  %s  %s'%(n['at'],n['note']))
    info=dict(moved=d.get('moved',[]),free=len(rep['apply']),same=rep['same'],conflicts=rep['conflicts'],look_at=rep['notes'])
    if rep['conflicts']:return done(3,verdict='needs changes first',features_hit=sorted(hit),written=None,**info)
    out=merge(custom,stock,d,rep);data=out;name='merged-MAIN.bin'
    if wrap is not None:
        data=b.pack(out,wrap)+wrap[b.LEN+64:];name='merged-package.pkg'
        b.need(bytes(b.unpack(data))==out and data[b.LEN+64:]==wrap[b.LEN+64:],'output round trip')
    info.update(merged_main_sha256=b.sha(out),merged_file_sha256=b.sha(data),marker='0x553B',pc_app='works unchanged')
    if a.out:
        a.out.mkdir(parents=True);(a.out/name).write_bytes(data);b.need((a.out/name).read_bytes()==data,'disk readback')
        info['written']=str((a.out/name).resolve());(a.out/'merge-report.json').write_text(json.dumps({**res,'verdict':'fits',**info},indent=1),encoding='utf-8')
    else:info['written']=None
    print('Fits. Taking om-usb out again gives your firmware back byte for byte.')
    return done(0,verdict='fits',**info)

if __name__=='__main__':
    sys.dont_write_bytecode=True
    try:sys.exit(main())
    except (OSError,ValueError) as e:print(json.dumps(dict(verdict='stopped',why=str(e))));sys.exit(1)
