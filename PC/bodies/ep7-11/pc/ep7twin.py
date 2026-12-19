"""Read-only E-P7 screen client. Twin(generation, read) accepts a single-owner data-in callback.
The result of snap() is a dict suitable for the twin engine, with additional raw and diagnostic keys.
"""
import argparse
from contextlib import nullcontext
from datetime import datetime
import hashlib
import io
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
try:
    from PIL import Image
except ModuleNotFoundError as missing:
    if missing.name != 'PIL' or not sys.flags.isolated:raise
    import site, importlib.util, importlib.machinery
    _pil = importlib.machinery.PathFinder.find_spec('PIL', [site.getusersitepackages()])
    if _pil is None or not _pil.loader:raise
    _pkg = importlib.util.module_from_spec(_pil)
    sys.modules['PIL'] = _pkg
    _pil.loader.exec_module(_pkg)
    from PIL import Image

MAGIC, OP, TAG = 0x314C5045, 0x94BC, 0x53430000
PAGE, LIMIT, CHUNK = 537600, 0xAFFFA000, 262144
ROW_STRIDE = 896
PAGES = tuple(0xAFCEC800+i*PAGE for i in range(6))
SIZES = (8, 492, 24, 96, 128, 1024, 128, 12)
FOCUS_BYTES = 984   # request 7 on U5e: the camera's own list of focus boxes
VRAM = 0x622F826C
MASKS = (1, 16, 256)
PLANES = (1, 2, 0)
HELPER_HASH = json.loads((Path(__file__).resolve().parents[1]/'manifest.json').read_text(encoding='utf-8'))['files']['pc/live1-wpd.exe']
HERE = Path(__file__).resolve().parent

class ScreenError(RuntimeError):
    pass

class Torn(ScreenError):
    pass

class BusyScreen(ScreenError):
    """Camera returned 2019 (busy during exposure or save); retry later."""
    pass

def need(ok, message):
    if not ok:
        raise ScreenError(message)

def validate(op, params):
    need(op == OP and len(params)==5 and all(type(x) is int and 0<=x<=0xffffffff for x in params), 'bad screen command')
    magic, selector, gen, offset, n = params
    i = selector-TAG
    need(magic==MAGIC and gen and 0<=i<=17 and i!=14, 'invalid identity or selector')
    if i<8:
        need(offset==0 and (n==SIZES[i] or i==7 and n==FOCUS_BYTES), 'wrong fixed size')
    elif i==15:
        need(offset==0 and n==4, 'wrong fixed size')
    elif i==16:
        need(offset==0 and n==128, 'wrong fixed size')
    elif i==17:
        need(offset==0 and n==256, 'wrong fixed size')
    else:
        need(4<=n<=CHUNK and not ((n|offset)&3) and offset+n<=PAGE, 'invalid pixel window')
    return i

class WPD:
    """Dedicated helper only. Never use concurrently with a control owner."""
    def __init__(self, timeout=8):
        exe=HERE/'screen-wpd.exe'
        need(hashlib.sha256(exe.read_bytes()).hexdigest()==HELPER_HASH, 'unverified WPD helper')
        self.timeout=timeout
        self.p=subprocess.Popen([str(exe),'--pipe'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    def __enter__(self):
        return self
    def __exit__(self,*args):
        try:
            self.p.stdin.close()
        except OSError:
            pass
        try:
            self.p.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.p.kill()
            self.p.wait()
        self.p.stdout.close()
    def __call__(self,op,params):
        validate(op,params)
        p=self.p
        timer=threading.Timer(self.timeout,p.kill)
        timer.daemon=True
        timer.start()
        try:
            p.stdin.write(struct.pack('<4I',*params[1:]))
            p.stdin.flush()
            buf=p.stdout.read(params[4])
            need(len(buf)==params[4], 'screen transport closed or request refused. Check owner status')
            return buf
        finally:
            timer.cancel()

def line_reader(request):
    """Adapter for a shared owner with screenLine and a request(line) -> list[str] interface."""
    def read(op,params):
        live=(op==OP and len(params)==5 and params[0]==MAGIC and params[1]==TAG+14 and type(params[2]) is int and 0<params[2]<=0xffffffff and tuple(params[3:])==(0,153616))
        i=14 if live else validate(op,params)
        lines=request('X %d %d %d %d'%(i,*params[2:]))
        if lines==['BUSY 00002019']:
            raise BusyScreen('Camera busy during exposure or save (2019)')
        need(len(lines)==1 and lines[0].startswith('PIX ') and ((len(lines[0])==4+32 or 44<=len(lines[0])<=4+2*153616) if live else len(lines[0])==4+2*params[4]), 'invalid PIX response')
        return bytes.fromhex(lines[0][4:])
    return read

def state(data):
    cur,dirty,hidden,sid=struct.unpack('<BBHI',data)
    need(cur in (0,1), 'unknown back buffer')
    return dict(cur=cur,dirty=dirty,hidden=hidden,screen=sid)

def geometry(raw):
    dc,tab,rec = (raw[k] for k in ('dc','table','records'))
    need((len(dc),len(tab),len(rec))==(492,24,96),'incomplete geometry')
    ptrs=struct.unpack('<6I',tab)
    need(set(ptrs)==set(range(VRAM,VRAM+96,16)),'unexpected VRAM_INFO pointer')
    pages=[]
    for slot,ptr in enumerate(ptrs):
        layer=slot//2
        w,h,b=struct.unpack_from('<HHH',dc,164*layer+2)
        stride=struct.unpack_from('<H',dc,164*layer+148)[0]
        base,plane,pitch,rows,x,y=struct.unpack_from('<IIHHHH',rec,ptr-VRAM)
        need(base in PAGES and plane==PLANES[layer], 'unexpected plane or pData in slot %d'%slot)
        need((w,h)==(800,600) and ((pitch,rows)==(896,600) or (pitch,rows,x,y)==(720,480,0,0)), 'unrecognized OSD geometry')
        need(b in (4,8) and stride in (400,800,896) and stride>=w*b//8, 'unrecognized DC')
        pages.append(dict(slot=slot,layer=layer,dc_width=w,dc_height=h,bpp=b,stride=stride,
                          address=base,plane=plane,pitch=pitch,rows=rows,x=x,y=y,row_stride=ROW_STRIDE))
    need(len({p['address'] for p in pages})==6,'duplicate pData')
    # Protocol 2 (menu layout confirmed on camera data): every OSD page uses 896-byte rows,
    # including 720x480 records (430,080 bytes per layer cropped to 720x480). Mixed page sizes are valid.
    return pages

def palette(blob,order,alpha):
    need(order in ('RGB','BGR') and alpha in (31,32,255), 'unknown palette calibration')
    data=bytearray(1024)
    for i,(r,g,b,a) in enumerate(struct.iter_unpack('4B',blob)):
        if i==0:
            continue
        if order=='BGR':
            r,b=b,r
        data[4*i:4*i+4]=bytes((r,g,b,min(255,(255*a+alpha//2)//alpha)))
    return bytes(data)

def layout_of(page,layout):
    need(layout in ('vram','dc-hi','dc-lo'),'unknown layout')
    # Row width is always 896 bytes in VRAM, even when a page record says 720x480.
    return (ROW_STRIDE,8) if layout=='vram' else (page['stride'],page['bpp'])

def decoded(data,pal,page,crop,layout,order,alpha,*,allow_partial=False):
    x,y,w,h=crop
    pitch,bits=layout_of(page,layout)
    y+=page['y']
    x+=page['x']
    need(x+w<=pitch*8//bits and y+h<=page['rows'],
         'crop needs unavailable rows or columns. Check panel calibration and AFFFA000')
    need_bytes=(y+h)*pitch
    if len(data)<need_bytes:
        if not allow_partial:
            need(False,'crop needs unavailable rows or columns. Check panel calibration and AFFFA000')
        avail_rows=max(0,len(data)//pitch-y)
        rows=data[y*pitch:(y+avail_rows)*pitch]+b'\x00'*((h-avail_rows)*pitch)
    else:
        rows=data[y*pitch:need_bytes]
    if bits==4:
        halves=bytearray(2*len(rows))
        hi=0 if layout=='dc-hi' else 1
        halves[hi::2]=rows.translate(bytes(i>>4 for i in range(256)))
        halves[1-hi::2]=rows.translate(bytes(i&15 for i in range(256)))
        rows=bytes(halves)
        pitch*=2
    indexed=Image.frombytes('P',(pitch,h),rows).crop((x,0,x+w,h))
    indexed.putpalette(palette(pal,order,alpha),'RGBA')
    return indexed.convert('RGBA')

def fit_live(im):
    """Live view is 640x480. During video the camera sends another shape: centre it on black at the same scale."""
    if im.size==(640,480):
        return im
    if not (160<=im.width<=640 and 120<=im.height<=480):
        raise ValueError('unexpected live-view geometry %dx%d'%im.size)
    out=Image.new('RGB',(640,480))
    out.paste(im,((640-im.width)//2,(480-im.height)//2))
    return out

def focus_boxes(data):
    """Boxes as left, top, right, bottom in the 640x480 picture. The camera keeps centre, width and height; kind 3 = focus points."""
    need(len(data)==FOCUS_BYTES,'bad focus box length')
    out=[]
    if data[0]==3 and data[980]<=121:
        for i in range(data[980]):
            cx,cy,w,h=struct.unpack_from('<4h',data,12+8*i)
            x,y=cx-(w//2-1),cy-(h//2-1)
            if 2<=w<=640 and 2<=h<=480 and x<640 and y<480 and x+w>0 and y+h>0:
                out.append([max(0,x),max(0,y),min(639,x+w-1),min(479,y+h-1)])
    return out

def draw_boxes(im, boxes):
    from PIL import ImageDraw
    draw,sx,sy=ImageDraw.Draw(im),im.width/640,im.height/480
    for x0,y0,x1,y1 in boxes:
        draw.rectangle((round(x0*sx),round(y0*sy),round(x1*sx),round(y1*sy)),outline=(0,255,0),width=2)
    return im

def compose(raw, *, crop=(0,0,720,480), layout='vram', order='RGB', alpha=32, stack=(2,0,1), jpeg=None, boxes=True):
    """No I/O. Decode a saved grab. A supplied local JPEG is the optional bottom plane."""
    fields=state(raw['state'])
    pages=geometry(raw)
    x,y,w,h=crop
    need(x>=0 and y>=0 and w>0 and h>0 and x+w<=896 and y+h<=600, 'invalid crop')
    need(sorted(stack)==[0,1,2],'bad stacking order')
    base=Image.new('RGBA',(w,h),'black')
    lv=None
    if jpeg is not None:
        with Image.open(io.BytesIO(jpeg)) as src:
            need(src.format=='JPEG' and src.width<=1920 and src.height<=1440,'bad JPEG')
            lv=src.convert('RGB')
            if lv.width<=640:
                try:lv=fit_live(lv)
                except ValueError:pass
            lv=lv.resize((w,h))
        base=lv.convert('RGBA')
    layers=[]
    for i in stack:
        if fields['hidden'] & MASKS[i]:
            continue
        page=pages[raw['slot%d'%i][0] if 'slot%d'%i in raw else i*2+(fields['cur']^1)]
        pal=raw['palette%d'%i]
        need(len(pal)==SIZES[4+i],'bad palette length')
        plane=decoded(raw['layer%d'%i],pal,page,crop,layout,order,alpha)
        layers.append(plane)
        base=Image.alpha_composite(base,plane)
    if boxes and len(raw.get('pending',b''))==FOCUS_BYTES and fields['screen']==0x108:
        base=draw_boxes(base,focus_boxes(raw['pending']))
    return dict(fields,image=base.convert('RGB'),lv=lv,layers=layers,raw=raw,pages=pages,
                frame=(fields['cur'],None), calibration=dict(crop=crop,layout=layout,order=order,alpha=alpha,stack=stack))

def save(frame,folder):
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=False)
    frame['image'].save(folder/'screen.png',compress_level=2)
    hashes={}
    for key,data in frame['raw'].items():
        (folder/(key+'.bin')).write_bytes(data)
        hashes[key]=hashlib.sha256(data).hexdigest()
    info={k:v for k,v in frame.items() if k not in ('lv','layers','raw','image')}
    info['sha256']=hashes
    (folder/'screen.json').write_text(json.dumps(info,indent=2)+'\n',encoding='utf8')
    return folder/'screen.png'

def replay(folder,**calibration):
    folder=Path(folder)
    info=json.loads((folder/'screen.json').read_text(encoding='utf8'))
    raw={}
    for key in ('dc','table','records','pending','state','end','layer0','layer1','layer2','palette0','palette1','palette2'):
        if key in info['sha256']:
            data=(folder/(key+'.bin')).read_bytes()
            need(hashlib.sha256(data).hexdigest()==info['sha256'][key], 'raw checksum '+key)
            raw[key]=data
    opts=info['calibration']
    opts.update(calibration)
    return compose(raw,**opts)

class Twin:
    def __init__(self,generation,read,*,lock=None,chunk=CHUNK,boxes=0,**calibration):
        # boxes: 0 firmware without them, 1 read and draw, 2 read only (the stream draws them itself)
        self.boxes=boxes
        need(type(generation) is int and 0<generation<=0xffffffff,'pin the held generation first')
        need(4<=chunk<=CHUNK and chunk%4==0,'invalid chunk')
        self.generation,self.read,self.chunk=generation,read,chunk
        self.calibration=calibration
        self.lock=lock or threading.RLock()
        self.last_publication=0

    def frame(self,*,osd=False):
        """One JPEG from the existing Session.screen_read. Returns None on a clean 16-byte 'no new frame' reply."""
        with self.lock:
            raw=self.read(OP,(MAGIC,TAG+14,self.generation,0,153616))
            need(isinstance(raw,(bytes,bytearray)) and (len(raw)==16 or 20<=len(raw)<=153616),'bad frame length')
            magic,gen,pub,n=struct.unpack_from('<4I',raw)
            need(magic==0x314a564c and gen==self.generation and n==len(raw)-16,'invalid frame header')
            if n==0:
                return None
            need(pub>self.last_publication,'stale frame publication')
            data=bytes(raw[16:])
            need(data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'),'incomplete JPEG')
            with Image.open(io.BytesIO(data)) as src:
                need(src.format=='JPEG' and 160<=src.width<=640 and 120<=src.height<=480,'unexpected live-view geometry %dx%d'%src.size)
                src.load()
                picture=src.convert('RGB')
            self.last_publication=pub
            result=dict(generation=gen,id=pub,jpeg=data,image=picture,osd=None,pixel_sha256=hashlib.sha256(picture.tobytes()).hexdigest())
            if osd:
                # Use _capture directly so a supplied non-reentrant owner lock also works.
                layers=None
                for attempt in range(2):
                    try:
                        layers=self._capture(False)
                        break
                    except Torn:
                        if attempt:raise
                need(state(layers['state'])['screen']==0x108,'shooting screen changed')
                combined=compose(layers,**dict(self.calibration,jpeg=data))
                result.update(osd=layers,image=combined['image'])
            return result

    def _get(self,i,offset=0,n=None):
        n=(FOCUS_BYTES if i==7 and self.boxes else SIZES[i]) if n is None else n
        params=(MAGIC,TAG+i,self.generation,offset,n)
        validate(OP,params)
        data=self.read(OP,params)
        need(isinstance(data,(bytes,bytearray)) and len(data)==n,'short or oversized reply for selector %d'%i)
        return bytes(data)
    def _poll(self):
        with self.lock:
            return state(self._get(0))
    def screen_id(self):
        return self._poll()['screen']
    def frame_key(self):
        return self._poll()['cur'],None
    def wait_change(self,timeout=2.0,since=None):
        need(math.isfinite(timeout) and timeout>=0,'invalid timeout')
        start=self.frame_key() if since is None else since
        deadline=time.monotonic()+timeout
        while True:
            if self.frame_key()!=start:
                return True
            left=deadline-time.monotonic()
            if left<=0:
                return False
            time.sleep(min(.012,left))
    def inspect(self):
        with self.lock:
            return self._metadata()[1]
    def _metadata(self):
        raw={k:self._get(i) for k,i in [('dc',1),('table',2),('records',3),('pending',7)]}
        return raw,geometry(raw)
    LAYER_TRIES=4
    def _capture(self,full):
        raw,pages=self._metadata()
        raw['state']=self._get(0)
        first=state(raw['state'])
        def guard():
            data=self._get(0)
            sample=state(data)
            if any(first[k]!=sample[k] for k in ('hidden','screen')):
                raise Torn('display flipped during capture')
            raw['end']=data
            return sample['cur']
        for i in range(3):
            if first['hidden']&MASKS[i]:
                continue
            raw['palette%d'%i]=self._get(4+i)
            before=None
            # Each layer on its own: some screens (ISO on AUTO) are redrawn so often that all three are never read between
            # two redraws. A layer counts when nothing was redrawn while it was read, or when two reads in a row are equal.
            for _ in range(self.LAYER_TRIES):
                cur=guard()
                slot=2*i+(cur^1)
                page=pages[slot]
                stride,_x=layout_of(page,self.calibration.get('layout','vram'))
                _a,y,_b,h=self.calibration.get('crop',(0,0,720,480))
                count=(page['y']+y+h)*stride
                available=min(PAGE,LIMIT-page['address'])
                need(0<count<=available,'requested crop crosses the permitted pixel range')
                if full:
                    count=available
                buf=bytearray()
                same=True
                while len(buf)<count:
                    n=min(self.chunk,count-len(buf))
                    buf.extend(self._get(8+slot,len(buf),n))
                    same=guard()==cur and same
                if same or buf==before:
                    break
                before=buf
            else:
                raise Torn('display flipped during capture')
            raw['layer%d'%i]=bytes(buf)
            raw['slot%d'%i]=bytes((slot,))
        guard()
        return raw
    def snap(self,folder=None,*,full=False):
        """Collect raw layers, retry one flip. A second change raises Torn, never a saved torn PNG."""
        with self.lock:
            for attempt in (1,2):
                started=time.monotonic()
                try:
                    raw=self._capture(full)
                    break
                except Torn:
                    if attempt==2:
                        raise
            elapsed=time.monotonic()-started
        frame=compose(raw,boxes=self.boxes==1,**self.calibration)
        frame.update(generation=self.generation,attempts=attempt,read_ms=round(elapsed*1000,2),
                     captured=datetime.now().astimezone().isoformat(),full=full)
        if folder is not None:
            save(frame,folder)
        return frame
    def mirror(self,callback,seconds=None,*,pump=None):
        """Initial frame then only new cur values. False from callback or pump stops."""
        need(seconds is None or math.isfinite(seconds) and seconds>=0,'invalid duration')
        end=float('inf') if seconds is None else time.monotonic()+seconds
        last=None
        count=0
        while time.monotonic()<end:
            if pump is not None and pump() is False:
                break
            if last is None or self.frame_key()!=last:
                frame=self.snap()
                if frame['frame']!=last:
                    last=frame['frame']
                    count+=1
                    if callback(frame) is False:
                        break
            else:
                time.sleep(.012)
        return count

class Mock:
    """Synthetic planes behind the exact same request gate. No device is opened."""
    def __init__(self,animate=False):
        self.cur=0
        self.hidden=0
        self.sid=0x108
        self.animate=animate
        self.start=time.monotonic()
        dc=bytearray(492)
        self.rec=bytearray(96)
        self.blobs={1:dc,2:struct.pack('<6I',*(VRAM+16*j for j in (2,3,4,5,0,1))),3:self.rec,7:bytes(12)}
        for i in range(3):
            b=(4,8,4)[i]
            struct.pack_into('<HHHH',dc,164*i,i,800,600,b)
            struct.pack_into('<H',dc,164*i+148,100*b)
            palette_data=bytearray(SIZES[4+i])
            palette_data[:12]=bytes((255,255,255,32,*( (246,187,38),(225,239,247),(19,39,64) )[i],32,73,205,166,24))
            self.blobs[4+i]=palette_data
            for buf in (0,1):
                j=2*PLANES[i]+buf
                struct.pack_into('<IIHHHH',self.rec,16*j,PAGES[j],PLANES[i],896,600,0,0)
                image=Image.new('L',(896,600),0)
                from PIL import ImageDraw
                draw=ImageDraw.Draw(image)
                if i==2:
                    draw.rectangle((0,0,719,479),fill=1)
                    draw.rectangle((0,68,719,69),fill=2)
                elif i==0:
                    draw.rectangle((262+buf*50,150,407+buf*50,298),outline=1,width=3)
                    draw.rectangle((26,418,164,451),fill=2)
                else:
                    draw.text((26,24),'EP7    /    MOCK SCREEN',fill=1,font_size=22)
                    draw.text((32,422),'OSD   %d'%buf,fill=1,font_size=18)
                self.blobs[8+2*i+buf]=image.tobytes()
    def __call__(self,op,params):
        i=validate(op,params)
        if i==0:
            if self.animate:
                self.cur=int((time.monotonic()-self.start)*4)%2
            return struct.pack('<BBHI',self.cur,0,self.hidden,self.sid)
        return self.blobs[i][params[3]:params[3]+params[4]]



# Module-level adapter for the twin engine. No device opens at import.
_bound=None

def bind(generation,read,**options):
    """Bind on entry to a verified hold. Call unbind() before hand-back."""
    global _bound
    _bound=Twin(generation,read,**options)
    return _bound

def unbind():
    global _bound
    _bound=None

def _client():
    need(_bound is not None,'screen API is unbound. Supply generation and the current owner read callback')
    return _bound

def snap(folder=None,*,full=False):
    return _client().snap(folder,full=full)

def screen_id():
    return _client().screen_id()

def wait_change(timeout=2.0,since=None):
    return _client().wait_change(timeout,since)

def mirror(callback,seconds=None,**kw):
    return _client().mirror(callback,seconds,**kw)



def cli():
    parser=argparse.ArgumentParser(prog='ep7twin',description='E-P7 screen only. Use a fresh destination for each snap.')
    cmd=parser.add_subparsers(dest='command',required=True)
    for action in ('snap','mirror','inspect','replay'):
        p=cmd.add_parser(action)
        if action!='replay':
            source=p.add_mutually_exclusive_group(required=True)
            source.add_argument('--mock',action='store_true')
            source.add_argument('--generation',type=lambda x:int(x,0),help='already held generation, sole WPD owner')
        if action!='inspect':
            p.add_argument('--crop',nargs=4,type=int,metavar=('X','Y','W','H'))
            p.add_argument('--order',choices=['RGB','BGR'])
            p.add_argument('--alpha',type=int,choices=[31,32,255])
            p.add_argument('--stack',nargs=3,type=int)
            p.add_argument('--layout',choices=['vram','dc-hi','dc-lo'])
        if action=='snap':
            p.add_argument('folder',nargs='?',type=Path)
            p.add_argument('--full',action='store_true',help='save all permitted rows, including beyond crop')
        if action=='mirror':
            p.add_argument('seconds',type=float,nargs='?')
            p.add_argument('--headless',action='store_true')
            p.add_argument('--save',type=Path,help='optional fresh run folder, one subfolder per flip')
        if action=='replay':
            p.add_argument('folder',type=Path)
            p.add_argument('png',type=Path)
            p.add_argument('--jpeg',type=Path,help='optional local file as bottom plane')
    args=parser.parse_args()
    calibration={k:v for k,v in vars(args).items() if k in ('crop','order','layout','alpha','stack') and v is not None}
    if args.command=='replay':
        if args.jpeg:
            calibration['jpeg']=args.jpeg.read_bytes()
        frame=replay(args.folder,**calibration)
        with args.png.open('xb') as f:
            frame['image'].save(f,'PNG')
        print(args.png)
        return
    with (nullcontext(Mock(args.command=='mirror')) if args.mock else WPD()) as read:
        twin=Twin(1 if args.mock else args.generation,read,**calibration)
        if args.command=='inspect':
            print(json.dumps(dict(screen=twin.screen_id(),pages=twin.inspect()),indent=2))
            return
        if args.command=='snap':
            folder=args.folder or Path('snap-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
            frame=twin.snap(folder,full=args.full)
            print(folder/'screen.png','screen %04X, attempt %d, %.1f ms'%(frame['screen'],frame['attempts'],frame['read_ms']))
            return
        if args.save:
            args.save.mkdir(parents=True,exist_ok=False)
        win=None
        closed=False
        if not args.headless:
            import tkinter as tk
            from PIL import ImageTk
            win=tk.Tk()
            win.title('E-P7   |   OSD only')
            label=tk.Label(win,background='black',borderwidth=0)
            label.pack()
            def close(*_):
                nonlocal closed
                closed=True
            win.protocol('WM_DELETE_WINDOW',close)
            win.bind('<Escape>',close)
        def pump():
            if win:
                win.update()
            return not closed
        k=0
        started=time.monotonic()
        def show(frame):
            nonlocal k
            k+=1
            print(json.dumps(dict(sequence=k,elapsed=round(time.monotonic()-started,4),
                                  screen=frame['screen'],cur=frame['cur'],attempts=frame['attempts'],
                                  read_ms=frame['read_ms'],source='mock' if args.mock else 'osd')),flush=True)
            if win:
                label.image=ImageTk.PhotoImage(frame['image'])
                label.configure(image=label.image)
            if args.save:
                save(frame,args.save/('%06d'%k))
        try:
            twin.mirror(show,args.seconds,pump=pump)
        finally:
            if win:
                win.destroy()
            print('%d OSD updates in %.3f s. No sensor feed.'%(k,time.monotonic()-started))

if __name__=='__main__':
    try:
        cli()
    except KeyboardInterrupt:
        sys.exit(130)
    except (ScreenError,OSError,ValueError) as exc:
        sys.exit('ep7twin: '+str(exc))

