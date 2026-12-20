"""U5 protocol-2 live helper: one connected session, camera+PC button parity, session log and photo queue.
One WPD pipe owns the camera. L/H/O/G/V use the fixed 7-entry read-only MTP allowlist.
"""
import sys,os,subprocess,json,hashlib,time,secrets,struct,msvcrt,uuid,threading,io,contextlib
import ctypes,mmap
from ctypes import wintypes
from _overlapped import CreateEvent,SetEvent
from _winapi import CloseHandle,WaitForSingleObject
from pathlib import Path
from datetime import datetime,timedelta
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

HERE=Path(__file__).resolve().parent
BODY_ROOT=HERE.parent
if sys.flags.isolated:sys.path.insert(0,str(HERE))

# Version acceptance comes from one JSON file (firmware-versions.json).
_VERSIONS=json.loads((BODY_ROOT/'firmware-versions.json').read_text(encoding='utf-8'))
PROTOCOL=int(_VERSIONS.get('protocol',2))
RELEASE=str(_VERSIONS.get('release','U5'))
ACCEPTED_MARKERS={int(k,0):v for k,v in _VERSIONS.get('markers',{'0x5535':{'protocol':2,'release':'U5'}}).items()}
OLDER_MARKERS=frozenset(int(x,0) for x in _VERSIONS.get('older_markers',[]))
OLDER_FIRMWARE_MSG=_VERSIONS.get(
    'older_firmware_message',
    'This camera is running older om-usb firmware (protocol 1); flash U5 (protocol 2) firmware before connecting.',
)

HOME=Path(os.environ['LOCALAPPDATA'])/'CameraUSB'/'ep7-11'/RELEASE
CMDS=('status','connect','enter','shoot','handback','leave','get-photos','session','photos','release','recover','stop')
MAGIC=0x314c5045
SESSION_MAGIC=0x324c5045
TICK_MASK=0x3fffffff   # the camera's clock: 30-bit microseconds, wraps about every 18 minutes
PHASE=['MTP idle','connecting','connected','saving','reserved','handing back','checking MTP','returned','reserved']
STAGE=['idle','admitted','draining transfers','STILL queued','connected','armed','half down','full down','keys up','save drained','return checks','PC queued','camera end acknowledged','ticket consumed','display requested','MTP ready','refreshing DB','DB reopened','receipt complete']
GATES=['none','protocol signature','status parameter count','operation or parameter count','session generation','sequence','action outstanding','earlier stop','nonce','action out of order','wrong leg','loop task','loop reboot','link transition','runner key held','runner active','runner job','foreign loop state','loop job','parent missing','PC missing','sub-app missing','database inactive','second database active','database buffer','database ID','previous fault','generation changed','unexpected connect','unexpected unmount','lever route','USB Auto setting','TPC mode or link','MTP selector','session closed','MTP not open','cable flag','connected predicate','pending request','follow-up request','transport reset or cancel','early close','session changed','TPC reset','disconnect','reply lost','response code','transaction mismatch','task start','unplug or service stop','release disable failed','release still enabled','return phase','PC start event','return selector event','sub-app changed','stale ticket','missing camera end','return request','return event','transfer active','opcode active','owner','transition','PC changed','active object','PC start state','retained sub-app','sub-app backlink','PC row','PC vtable','PC queue','release in MTP','camera button active','display 1','display 2','GUI','mount','SD work','selected slot','card presence','card status','media access','saving in progress','capture busy','host deadline','action guard','half down','full down','sleep failure','record error','resume timeout','database rebuild','object count','full up','half up','unexpected JPEG','unexpected 313','unexpected RecordDone','JPEG close count','313 count','RecordDone count','database count query','TPC lock','TPC unlock','unsupported physical dial','AP picker OK did not complete','hand-back waiting for media writes','hand-back waiting for display change','hand-back waiting for state 0x28','half-press still set after retry','shooting app unavailable','live key still held','uncertain return state','invalid key, dial, setting or operation','different key held','blocked or unknown screen or key context','blocked or unknown menu page','key post failed','setting mismatch, no retry','remote entry and dial restoration unverified','remote write unverified or SID not writable','setting value refused','waiting for stable recording counts','stack job not terminal','restore incomplete','return dial to original position','retired stack missing composite','no verified fixed output plan','a camera button is being held, let go of it first']
NEW=('frame','stream','key','down','up','dial','get','set','mode','snap','screen_id','wait_change')
KEYS=dict(OK=4,UP=5,DOWN=6,LEFT=7,RIGHT=8,MENU=137,INFO=0x1205,PLAY=135,S1=256,HALF=256,AEL=0x1208,AFL=0x1208,SHORTCUT=0x1224,FN=0x1224)
SIDS={2:'exposure compensation',3:'aperture',4:'shutter',6:'ISO',9:'white balance',24:'shooting mode',111:'picture mode',290:'stills AF',658:'focus stacking',865:'focus differential',3281:'drive'}
WRITES={}   # the bridge allows aperture, shutter and ISO only (EXPOSURE)
MODES={'P':3,'A':4,'S':5,'M':6}
EXPOSURE={3: {240: (1, 700), 430: (2, 1113), 500: (3, 1471), 900: (4, 1883)}, 4: {160000: (1, 64512), 130000: (2, 64598), 100000: (3, 64683), 80000: (4, 64768), 60000: (5, 64854), 50000: (6, 64939), 40000: (7, 65024), 30000: (8, 65152), 25000: (9, 65195), 20000: (10, 65280), 16000: (11, 65366), 13000: (12, 65451), 10000: (13, 0), 8000: (14, 85), 6250: (15, 170), 5000: (16, 256), 4000: (17, 341), 3000: (18, 426), 2500: (19, 512), 2000: (20, 597), 1600: (21, 682), 1250: (22, 768), 1000: (23, 853), 769: (24, 938), 666: (25, 1024), 500: (26, 1109), 400: (27, 1194), 333: (28, 1280), 250: (29, 1365), 200: (30, 1450), 166: (31, 1536), 125: (32, 1621), 100: (33, 1706), 80: (34, 1792), 62: (35, 1877), 50: (36, 1962), 40: (37, 2048), 31: (38, 2133), 25: (39, 2218), 20: (40, 2304), 16: (41, 2389), 13: (42, 2474), 10: (43, 2560)}, 6: {65535: (1, 0), 25: (2, 768), 30: (3, 853), 40: (4, 938), 50: (5, 1024), 60: (6, 1109), 80: (7, 1194), 100: (8, 1280), 125: (9, 1365), 160: (10, 1450), 200: (11, 1536), 250: (12, 1621), 320: (13, 1706), 400: (14, 1792), 500: (15, 1877), 640: (16, 1962), 800: (17, 2048), 1000: (18, 2133), 1250: (19, 2218), 1600: (20, 2304), 2000: (21, 2389), 2500: (22, 2474), 3200: (23, 2560), 4000: (24, 2645), 5000: (25, 2730)}}
BLOCKED_SCREENS=frozenset((0x0E01,0x0E02,0x0E03,0x0E04,0x0E05))
from buttons import permitted, dial_ok, labels, exit_route, PLAY, LIVE
import notes

FOCUS_BOXES=False   # set from the camera's marker: U5e and later list the focus boxes
def decode(data):
 global FOCUS_BOXES
 v=struct.unpack('<56I',data)
 marker=v[39]>>16
 if marker not in ACCEPTED_MARKERS:
  if marker in OLDER_MARKERS:raise ValueError(OLDER_FIRMWARE_MSG)
  raise ValueError('This camera is not running compatible U5 (protocol 2) firmware; flash U5 firmware before connecting.')
 FOCUS_BOXES=bool(ACCEPTED_MARKERS[marker].get('focus_boxes'))
 return v[:39]+(v[39]&65535,)+v[40:]

def decode_session_block(data):
 """Decode protocol-2 selector 16 (128 bytes = 32 x u32)."""
 check(len(data)==128,'Short session block (%d bytes)'%len(data))
 w=struct.unpack('<32I',data)
 check(w[0]==SESSION_MAGIC,'Unexpected session block signature 0x%08X'%w[0])
 flags=w[2]
 NA=0xffffffff
 def val(x):return None if x==NA else x    # 0xFFFFFFFF = "not available": show nothing, never stop on it
 saving=bool(flags&(1<<3))
 tick_now=val(w[9])
 save_start=val(w[11])
 if saving and save_start and tick_now is not None:
  save_elapsed_s=round(((tick_now-save_start)&TICK_MASK)/1e6,3)
 else:
  save_elapsed_s=0.0
 m15=w[15]
 m16=w[16]
 units_l1=None if m15==NA else ((m15&0xffff)-(m15>>16))
 units_l2=None if m16==NA else ((m16&0xffff)-(m16>>16))
 return dict(
  generation=w[1],
  flags=flags,
  session_on=bool(flags&1),
  body_keys_live=bool(flags&(1<<1)),
  picture_running=bool(flags&(1<<2)),
  saving=saving,
  half_down=bool(flags&(1<<4)),
  full_down=bool(flags&(1<<5)),
  recording=bool(flags&(1<<6)),
  exposing=bool(flags&(1<<7)),
  frame_mem_elsewhere=bool(flags&(1<<8)),
  screen=w[3]&0xffff,
  release=(w[3]>>16)&0xffff,
  requested=w[4]&0xff,
  applied=(w[4]>>8)&0xff,
  decided_fps=(w[4]>>16)&0xff,
  frames_published=val(w[5]),
  none_count=val(w[6]),
  none_reason=val(w[7]),
  last_frame_tick=val(w[8]),
  tick_now=tick_now,
  files_saved=val(w[10]),
  save_start_tick=save_start,
  rec_errors=val(w[12]),
  mem13=val(w[13]),mem14=val(w[14]),mem15=val(w[15]),mem16=val(w[16]),mem17=val(w[17]),mem18=val(w[18]),mem19=val(w[19]),
  units_l1=units_l1,units_l2=units_l2,
  photo_records_avail=val(w[20]) or 0,
  save_elapsed_s=save_elapsed_s,
 )

PHOTO_SOURCES={0:'unknown',1:'pc',2:'body'}
PHOTO_TYPES={0:'unknown',1:'jpeg',2:'raw',3:'movie'}

def decode_photo_records(data):
 """Decode protocol-2 selector 17 (256 bytes = 8 x 32 bytes, newest last)."""
 check(len(data)==256,'Short photo records block (%d bytes)'%len(data))
 out=[]
 for idx in range(8):
  seq,src,ftype,folder,raw_name,size=struct.unpack_from('<IBBH12sI',data,idx*32)
  if seq==0:continue
  name=raw_name.split(b'\x00',1)[0].decode('ascii','replace')
  out.append(dict(
   seq=seq,
   source=PHOTO_SOURCES.get(src,'unknown'),
   source_code=src,
   type=PHOTO_TYPES.get(ftype,'unknown'),
   type_code=ftype,
   folder=folder,
   name=name,
   size=None if size==0xffffffff else size,
  ))
 out.sort(key=lambda r:r['seq'])
 return out

def format_session_table(run_folder):
 """Turn a run's session.jsonl into a compact table checking whether memory words 13-16 and 19 return to start."""
 path=Path(run_folder)/'session.jsonl'
 if not path.is_file():
  return 'No session.jsonl found in %s'%run_folder
 rows=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
 if not rows:
  return 'Empty session.jsonl in %s'%run_folder
 base_keys=('mem13','mem14','mem15','mem16','mem19')
 base={k:rows[0].get(k) for k in base_keys}
 # Summarize transitions and the final state of each step (collapsing repeated identical states).
 picked=[]
 prev_sig=None
 for idx,r in enumerate(rows):
  is_first=idx==0
  is_last=idx==len(rows)-1
  step_end=(not is_last and rows[idx+1].get('step')!=r.get('step'))
  sig=(r.get('step'),r.get('screen'),tuple(r.get(k) for k in base_keys))
  if is_first or is_last or step_end or sig!=prev_sig:
   picked.append((idx+1,r))
   prev_sig=sig
 def hx(v):return '--------' if v is None else '%08X'%v
 lines=[
  'Session memory check (%s, %d reads)'%(Path(run_folder).name,len(rows)),
  'Baseline: M13=%s M14=%s M15=%s M16=%s M19=%s'%(hx(base['mem13']),hx(base['mem14']),hx(base['mem15']),hx(base['mem16']),hx(base['mem19'])),
  '  # | Step           | Scr  | Ph | Frms | None(r) | M13      | M14      | M15(L1)       | M16(L2)       | M19 | Return',
  '----+----------------+------+----+------+---------+----------+----------+---------------+---------------+-----+-------',
 ]
 final_ok=True
 for n,r in picked:
  diffs=[k.upper() for k in base_keys if r.get(k)!=base[k]]
  status='OK' if not diffs else 'DIFF('+','.join(diffs)+')'
  if n==len(rows) and diffs:final_ok=False
  u1='?' if r.get('units_l1') is None else str(r['units_l1'])
  u2='?' if r.get('units_l2') is None else str(r['units_l2'])
  lines.append('%3d | %-14s | %-4s | %2d | %4d | %4d(%d) | %s | %s | %s(%2s) | %s(%2s) | %3s | %s'%(
   n,str(r.get('step',''))[:14],str(r.get('screen','----'))[:4],int(r.get('photos') or 0),
   int(r.get('frames_published') or 0),int(r.get('none_count') or 0),int(r.get('none_reason') or 0),
   hx(r.get('mem13')),hx(r.get('mem14')),hx(r.get('mem15')),u1,hx(r.get('mem16')),u2,
   '?' if r.get('mem19') is None else str(r['mem19']),status))
 lines.append('Final memory state: '+('RETURNED TO BASELINE' if final_ok else 'DID NOT RETURN TO BASELINE'))
 return '\n'.join(lines)

START_HINT='Live mode not on or status unavailable. Check USB MTP and U5 firmware. Preserve the WPD log.'
def check(ok,msg):
 if not ok:raise RuntimeError(msg)
class EmptyFrame(RuntimeError):
 """A frame request returned no new frame."""
class Refusal(RuntimeError):
 """A local precondition or camera gate refused the command; session continues."""
def refuse(ok,msg):
 if not ok:raise Refusal(msg+' Nothing was sent to the camera.')
def tag(array,n):return array[n] if 0<=n<len(array) else 'unknown '+str(n)
def explain(g,x):
 # 116 with a setting number instead of a screen: that setting was changed with `set`. The camera then takes no key or dial until hand back.
 if g==116 and x in(3,4,6):return '%s was changed from the PC, so the camera takes no button or dial presses until Hand back, which puts the old value back (gate 116, observed %08X)'%({3:'Aperture',4:'Shutter speed',6:'ISO'}[x],x)
 # 128 answers a shutter press: the firmware couldn't work out how many files this kind of photo makes, so it doesn't start it.
 if g==128:return 'this firmware can\'t start a photo from the PC with the camera\'s present drive or bracketing (BKT) setting (gate 128, observed %08X)'%x
 return '%s (gate %d, observed %08X)'%(tag(GATES,g),g,x)

MENU_OPEN_LINE='Menu open on the camera. Live view returns when it closes.'
NO_PHOTO='The shutter button was pressed, but no new photo was recorded. The camera may not have found focus. Not pressed again.'
# The camera first accepts the request, then checks it. If it says no there, words 42/43 hold the reason and nothing is saved.
TURNED_DOWN='The camera turned this photo down, so none was taken: %s. Not pressed again.'
SAVING_SHORT='Saving\u2026'
def saving_line(elapsed_s):
 if elapsed_s>=10.0:
  return "Still saving (%d s). Don't switch off."%int(elapsed_s)
 return SAVING_SHORT

def held_advice(v):
 """Short plain advice for a connected camera state."""
 if not v[9]:return ''
 if v[4]==3:return SAVING_SHORT
 if v[37] in BLOCKED_SCREENS:return 'Blocked screen (%04X) open on the camera; PC keys wait until it closes.'%v[37]
 if v[37]==0x1102:return MENU_OPEN_LINE
 if v[5]:return 'Camera reported fault: '+explain(v[5],v[6])+'. Run recover or hand back.'
 return ''

def describe(v):
 leg_name='connected' if v[8]==3 else tag(['none','A','B','connected'],v[8])
 lines=['Generation %d, sequence %d, nonce %08X, leg %s. %s. Last stage %s.'%(v[1],v[2],v[3],leg_name,tag(PHASE,v[4]),tag(STAGE,v[7])),
        'Screen %04X, release %d, selector %d, hold %d, keys held %d.'%(v[37],v[38],v[39],v[9],v[19]),
        'JPEG closes %d, 313 events %d, RecordDone %d, errors %d. DB %d to %d.'%tuple(v[20:26]),
        'Connects %d, unmounts %d, busy replies %d, last blocked %04X.'%tuple(v[26:30])]
 if v[9] and v[4] in (2,3):
  lines.append('BUTTONS '+json.dumps(labels(v),sort_keys=True,separators=(',',':')))
 if v[4]==2 and v[37]==0x1102:
  lines.append(MENU_OPEN_LINE)
 if v[4]==3:
  lines.append(SAVING_SHORT)
 if v[5]:lines.append('Fault '+explain(v[5],v[6]))
 if v[42]:lines.append('Last refusal was '+explain(v[42],v[43]))
 if v[4] in (2,3):lines.append('Cursor page %d, level %d, shown %d, manual key %04X.'%(v[32]&255,(v[32]>>8)&255,v[32]>>16,v[19]>>16))
 return '\n'.join(lines)

def store(path,obj):
 tmp=path.with_suffix('.tmp'+uuid.uuid4().hex)
 tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding='utf-8')
 os.replace(tmp,path)

def load(p):
 for attempt in range(24):
  try:return json.loads(p.read_text(encoding='utf-8'))
  except PermissionError:
   if attempt==23:raise
   time.sleep(.025)

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

FOLDER,JPEG,PHOTOS='3001','3801','/DCIM/100OLYMP'
def parse_store(line):
 parts=line.split()
 check(len(parts) in (3,4) and parts[0]=='STORE','Bad storage line')
 size,access=int(parts[1]),int(parts[2])
 sid=parts[3] if len(parts)==4 else '00000000'
 check(access==0,'Need a single writable card')
 return size,sid

def parse_obj_line(line):
 if line.startswith('OBJ2 '):
  kind,h,fmt,size,parent,date,name=line.split(' ',6)
 else:
  kind,h,fmt,size,parent,name=line.split(' ',5)
  date='-'
 check(kind in ('OBJ','OBJ2') and len(h)==8 and int(h,16) not in (0,0xffffffff) and int(size)>=0
       and date and not any(c.isspace() for c in date)
       and name not in ('','.','..') and not set(name)&set('/\\\t\r\n'),'Ambiguous object list')
 return h,(fmt,int(size),parent,name,date)

def build_objects(raw):
 def path(h):
  parts=[]
  while h!='00000000':
   check(h in raw and len(parts)<64 and (not parts or raw[h][0]==FOLDER),'Ambiguous object list: missing or looping parent')
   parts.append(raw[h][3]);h=raw[h][2]
  return '/'+'/'.join(reversed(parts))
 objects={h:[path(h),f,s,p,d] for h,(f,s,p,_,d) in sorted(raw.items())}
 files={}
 for n,f,s,_,_ in objects.values():
  if f!=FOLDER:check(n not in files,'Ambiguous object list');files[n]=s
 return dict(sorted(files.items())),objects

def parse_list_full(lines):
 space=None;sid=None;raw={}
 for line in lines:
  if line.startswith('STORE '):
   check(space is None,'Duplicate storage line')
   space,sid=parse_store(line);continue
  h,meta=parse_obj_line(line)
  check(h not in raw,'Ambiguous object list')
  raw[h]=meta
 files,objects=build_objects(raw)
 return space,sid,files,objects,raw

def parse_list(lines):
 space,_,files,objects,_=parse_list_full(lines)
 return space,files,objects

def parse_handles(lines):
 space=None;sid=None;count=None;hs=[]
 for line in lines:
  if line.startswith('STORE '):
   check(space is None,'Duplicate storage line')
   space,sid=parse_store(line)
  elif line.startswith('HANDLES '):
   check(count is None,'Duplicate handles count')
   count=int(line.split()[1])
  elif line.startswith('H '):
   hs.extend(line.split()[1:])
  else:check(False,'Unexpected handle line')
 check(space is not None and count is not None and len(hs)==count,'Incomplete handle list')
 hset=set()
 for h in hs:
  check(len(h)==8 and int(h,16) not in (0,0xffffffff) and h not in hset,'Bad or repeated handle')
  hset.add(h)
 return space,sid,hs,hset

def jpeg_ends(path):
 if path.stat().st_size<4:return False
 with open(path,'rb') as f:
  head=f.read(2);f.seek(-2,2);tail=f.read(2)
 return head==b'\xff\xd8' and tail==b'\xff\xd9'

def verify_local_jpegs(folder,pending):
 """Verify copied files on disk: exact byte size, full Pillow JPEG decode (for JPEGs), and USB SHA-256."""
 folder=Path(folder)
 from PIL import Image,ImageFile
 ImageFile.LOAD_TRUNCATED_IMAGES=False
 expected=pending.get('expected',len(pending['files']))
 batch=pending.get('batch',pending.get('pair',0))
 proofs=[]
 for i,item in enumerate(pending['files'],1):
  jpg=folder/item['local']
  size=item['bytes']
  check(jpg.is_file() and jpg.stat().st_size==size,'Short read for '+item['local'])
  sha=digest(jpg)
  if item.get('usb_sha256'):
   check(sha==item['usb_sha256'],'Copy differs from the bytes read over USB')
  is_jpg=item.get('format',JPEG)==JPEG or item['path'].lower().endswith(('.jpg','.jpeg'))
  dimensions=None
  if is_jpg:
   check(jpeg_ends(jpg),'JPEG copy lacks the FFD8 start or FFD9 end')
   with Image.open(jpg) as image:
    check(image.format=='JPEG','Wrong format');image.load();dimensions=list(image.size)
  proof=dict(path=item['path'],bytes=size,sha256=sha,dimensions=dimensions,
             reread_sha256=item.get('reread_sha256'),
             handle=item['handle'],local=jpg.name,date=item.get('date','-'))
  proofs.append(proof)
  jname='jpeg-%03d.json'%i if batch==0 else 'batch-%03d-jpeg-%03d.json'%(batch+1,i)
  store(folder/jname,proof)
 manifest=dict(proofs[0] if proofs else {},expected=expected,observed=len(proofs),batch=batch+1,files=proofs)
 store(folder/'jpeg.json',manifest)
 return manifest

def photos_root():
 """Where Get photos puts your files: the folder chosen in 'run.py setup' (photos-folder.txt, one line), else Pictures/om-usb."""
 for f in (HOME/'photos-folder.txt',BODY_ROOT.parents[1]/'photos-folder.txt'):
  name=f.read_text(encoding='utf-8-sig').strip() if f.is_file() else ''
  if name:return Path(os.path.expandvars(name))
 return Path.home()/'Pictures'/'om-usb'

def deliver(folder,files,root=None):
 """Put the checked files in the photo folder, under YYYY-MM-DD. Never overwrites: a different file with the same name gets _1."""
 import shutil
 last=None
 root=photos_root() if root is None else Path(root)
 for p in files:
  day=(p.get('date') or '')[:8]
  day='%s-%s-%s'%(day[:4],day[4:6],day[6:8]) if day.isdigit() and len(day)==8 else datetime.now().strftime('%Y-%m-%d')
  dest=root/day
  dest.mkdir(parents=True,exist_ok=True)
  name=p['path'].rsplit('/',1)[-1]
  target=dest/name
  n=0
  while target.exists() and not (target.stat().st_size==p['bytes'] and digest(target)==p['sha256']):
   n+=1
   target=dest/('%s_%d%s'%(Path(name).stem,n,Path(name).suffix))
  if not target.exists():
   try:os.link(str(Path(folder)/p['local']),str(target))      # same drive: no second copy on disk
   except OSError:
    part=target.with_name(target.name+'.part')
    shutil.copyfile(str(Path(folder)/p['local']),str(part))
    check(digest(part)==p['sha256'],'Copy to the photo folder differs: '+name)
    os.replace(str(part),str(target))
  p['saved']=str(target);last=dest
 return last

class Pipe:
 def __init__(self,folder):
  self.folder=folder
  self.raw=open(folder/'raw.log','ab',buffering=0)
  self.err=open(folder/'wpd.log','ab',buffering=0)
  self.p=subprocess.Popen([str(HERE/'live1-wpd.exe'),'--pipe'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=self.err,cwd=folder,creationflags=subprocess.CREATE_NO_WINDOW)
 def request(self,line):
  data=(line+'\n').encode('ascii')
  self.raw.write(datetime.now().isoformat().encode()+b' > '+data)
  self.p.stdin.write(data);self.p.stdin.flush()
  out=[]
  while True:
   part=self.p.stdout.readline()
   check(part,'WPD session ended. No command retried.')
   self.raw.write(notes.line(part))
   text=part.decode('utf-8').rstrip('\r\n')
   if text=='OK':return out
   check(not text.startswith('ERROR'),text+' '+repr(out[-1:]))
   out.append(text)
 def close(self):
  try:
   try:self.p.stdin.close()
   except OSError:pass
   try:self.p.wait(timeout=5)
   except subprocess.TimeoutExpired:
    self.p.kill()
    self.p.wait(timeout=5)
  finally:
   self.raw.close();self.err.close()

FRAME_TARGET=None
STREAM_POLL_SECONDS=0.25   # Inside a stream: often enough to show half press (the AF point), saving and recording.
REDRAW_POLL_SECONDS=0.1    # Inside a stream: has the camera redrawn its own screen graphics (a touched focus point)?
SESSION_POLL_SECONDS=1.0   # Read selector 16 roughly once per second in every state (also renews camera countdown).
STREAM_READS=(2,3,4,6,24)
def parse_asks(items):
 if not isinstance(items,list) or not 1<=len(items)<=8:return 'An ask is a list of 1 to 8 items. Nothing done.'
 out=[]
 for item in items:
  ok=item=='osd' or (isinstance(item,str) and item[:5]=='read ' and item[5:].isdigit() and int(item[5:]) in STREAM_READS)
  if not ok:return 'Only osd and read %s are served inside a stream. Nothing done.'%' / '.join(map(str,STREAM_READS))
  if item not in out:out.append(item)
 return out

LIVE_RATES=('auto','15','30')
LIVE_CODES=tuple(2*r+p for r in (0,15,30) for p in (0,1))
def live_args(args,require):
 rest=[]
 options={}
 it=iter(args)
 for a in it:
  if a in ('--fast','--display','--fps'):
   require(a not in options,'Duplicate live option.')
   options[a]=True if a=='--fast' else next(it,None)
  else:rest.append(a)
 if '--fast' in options:
  require(len(options)==1,'Use --fast alone for PC only at Auto.')
  return rest,1
 if not options:return rest,None
 mode=options.get('--display','both')
 rate=options.get('--fps','auto')
 require(mode in ('both','pc') and rate in LIVE_RATES,'Use --display both|pc and --fps auto|15|30.')
 return rest,2*(0 if rate=='auto' else int(rate))+int(mode=='pc')

def live_label(code):
 return ('pc' if code&1 else 'both',code//2 or 'auto')

class Session:
 """Protocol-2 single connected session. Stops ONLY for wrong camera/firmware, blocked screen,
 saving-in-progress conflicts, or camera crash/restart/unplug. Every other surprise is logged and carried on."""
 def __init__(self,pipe):
  self.p=pipe
  self.folder=pipe.folder
  self.t0=time.monotonic()
  self.gen=None
  self.seq=0
  self.nonce=None
  self.leg=0
  self.last_screen=None
  self.lv_choice=None
  self.last_publication=0
  self.publication_nonce=None   # each session numbers its pictures from 1 again
  self.last_session=None
  self.last_session_poll=0.0
  self.body_keys_live=True
  self.inv_cache=None
  self.baseline_handles=None   # handle set on card before current uncopied batch
  self.baseline_files=None     # path -> size snapshot before current uncopied batch
  self.prev=None
  self.copy_batch=0
  self.copied_session_photos=0
  self.stopped=False
  self.done=False
  self.linked=False            # the last status showed an open session
  self.adopted=None
  self.failed_probe=False

 def log_event(self,kind,**fields):
  """Log any non-fatal surprise to events.jsonl inside the run folder and carry on."""
  row=dict(time=datetime.now().isoformat(timespec='milliseconds'),t_s=round(time.monotonic()-self.t0,3),kind=kind,**fields)
  try:
   with (self.folder/'events.jsonl').open('a',encoding='utf-8') as f:
    f.write(json.dumps(row,ensure_ascii=False)+'\n')
  except OSError:
   pass

 def status(self):
  """Read 224-byte status receipt. Stops on wrong firmware, generation change (restart), or lost transport."""
  try:
   lines=self.p.request('S')
   if len(lines)!=1 or not lines[0].startswith('STATUS 00002001 '):
    raise ValueError('Invalid status response '+repr(lines[:1]))
   v=decode(bytes.fromhex(lines[0].split()[2]))
   check(v[0]==MAGIC and v[1] and v[4]<len(PHASE),'Unknown receipt')
   self.linked=bool(v[9]==1 and v[8]==3)
   if self.gen is not None and self.gen!=v[1]:
    # Camera restarted -> STOP.
    raise ValueError('Camera restarted (generation changed from %d to %d)'%(self.gen,v[1]))
  except (OSError,RuntimeError,ValueError,IndexError,struct.error) as exc:
   self.done=True
   if self.gen is None:
    if OLDER_FIRMWARE_MSG in str(exc) or 'compatible U5' in str(exc):
     raise RuntimeError(str(exc)) from exc
    raise RuntimeError(START_HINT+' ('+str(exc)+')') from exc
   raise RuntimeError('Camera session lost; no action retried: '+str(exc)) from exc
  self.last_screen=v[37]
  self.recording=v[49]>>8==0x53   # 5301 starting, 5302 recording [camera, U5c]
  if self.gen is None:
   self.gen=v[1]
   self.seq=v[2]
   if v[9]==1 and v[8]==3 and v[3]:
    self.nonce=v[3];self.leg=3
  else:
   if v[9]==1 and self.nonce is not None and v[3]!=self.nonce:
    # Different owner nonce while connected -> log & adopt? No, uncertain ownership is a stop.
    self.stopped=True
    raise RuntimeError('Session owner nonce changed mid-session.')
   if self.seq!=v[2]:
    # Harmless sequence drift while idle/external is logged, not stopped on.
    self.log_event('sequence_moved',was=self.seq,now=v[2],phase=v[4],held=v[9])
    self.seq=v[2]
  if not v[9]:
   self.lv_choice=None
  return v

 def focus_boxes(self,info):
  """The boxes the camera drew for this half press ([] when it has none, or is too busy to say)."""
  pressed=info['screen']==0x108 and (info['half_down'] or info['full_down'])
  if not FOCUS_BOXES or info['saving'] or not (pressed or info['screen']==0x405):return []      # 405: choosing the focus points
  import ep7twin
  try:return ep7twin.focus_boxes(self.screen_read(0x94bc,(MAGIC,0x53430007,self.gen,0,984)))
  except ep7twin.ScreenError:return []

 def screen_buffer(self,last):
  """Which of its two screen buffers the camera draws in next: it swaps on every redraw. Unreadable = as before."""
  import ep7twin
  try:return ep7twin.state(self.screen_read(0x94bc,(MAGIC,0x53430000,self.gen,0,8)))['cur']
  except ep7twin.ScreenError:return last

 def read_session_block(self,step='poll'):
  """Read selector 16 (32 x u32) in any connected state; renews camera countdown and logs one row to session.jsonl."""
  check(self.gen is not None,'Read status before session block')
  try:
   data=self.screen_read(0x94bc,(MAGIC,0x53430010,self.gen,0,128))
  except RuntimeError as exc:
   if 'Busy' in type(exc).__name__ or 'busy' in str(exc):raise
   # A read-only read that failed once is retried once (it changes nothing on the camera); a second failure is a real loss.
   self.log_event('session_block_read_retry',error=str(exc))
   time.sleep(.05)
   data=self.screen_read(0x94bc,(MAGIC,0x53430010,self.gen,0,128))
  info=decode_session_block(data)
  info['recording']=info['recording'] or getattr(self,'recording',False)
  if info['generation']!=self.gen:
   self.done=True
   raise RuntimeError('Camera restarted (session block generation %d != %d)'%(info['generation'],self.gen))
  self.last_session=info
  self.last_session_poll=time.monotonic()
  self.last_screen=info['screen']
  row=dict(
   time=datetime.now().isoformat(timespec='milliseconds'),
   t_s=round(time.monotonic()-self.t0,3),
   step=step,
   screen='%04X'%info['screen'],
   flags='0x%03X'%info['flags'],
   flags_int=info['flags'],
   saving=info['saving'],
   picture_running=info['picture_running'],
   half_down=info['half_down'],
   frames_published=info['frames_published'],
   none_count=info['none_count'],
   none_reason=info['none_reason'],
   mem13=info['mem13'],mem14=info['mem14'],mem15=info['mem15'],mem16=info['mem16'],mem19=info['mem19'],
   units_l1=info['units_l1'],units_l2=info['units_l2'],
   photos=info['files_saved'],
   records_avail=info['photo_records_avail'],
   save_elapsed_s=info['save_elapsed_s'],
  )
  try:
   with (self.folder/'session.jsonl').open('a',encoding='utf-8') as f:
    f.write(json.dumps(row)+'\n')
  except OSError:
   pass
  return info

 def read_photo_records(self):
  """Read selector 17 (8 x 32-byte photo records, newest last)."""
  check(self.gen is not None,'Read status before photo records')
  data=self.screen_read(0x94bc,(MAGIC,0x53430011,self.gen,0,256))
  return decode_photo_records(data)

 def records_for(self,info):
  """Photo records are optional (U5 first build: the camera refuses selector 17 and word 20 is 0). Never needed:
  new photos are found by comparing file lists. Any failure is logged and carried on."""
  if not info or not info.get('photo_records_avail'):return []
  try:
   return self.read_photo_records()
  except Exception as exc:
   self.log_event('photo_records_unavailable',error=str(exc))
   return []

 def refuse_at(self,v,why):
  raise Refusal('Screen %04X, page %d. %s'%(v[37],v[32],why))

 frame_refusals=0   # live pictures the camera refused in a row
 def screen_read(self,op,params,*,choice=0):
  check(op==0x94bc and len(params)==5 and params[0]==MAGIC and params[2]==self.gen,'Invalid screen request')
  i,g,o,n=params[1]-0x53430000,*params[2:]
  ok_win=(
   (0<=i<8 and o==0 and n==(8,492,24,96,128,1024,128,12)[i])
   or (i==7 and o==0 and n==984 and FOCUS_BOXES)
   or (i==15 and o==0 and n==4)
   or (i==16 and o==0 and n==128)
   or (i==17 and o==0 and n==256)
   or (i==14 and o==0 and n==153616)
   or (8<=i<=13 and o>=0 and not (o|n)&3 and 4<=n<=262144 and o+n<=537600)
  )
  check(all(type(a) is int for a in params) and ok_win,'Invalid OSD/screen window')
  check(type(choice) is int and choice in LIVE_CODES and (not choice or i==14),'Invalid live choice. Allowed rates are Auto, 15 and 30.')
  if i==14:o=choice
  try:answer=self.p.request('X %d %d %d %d'%(i,g,o,n))
  except RuntimeError as exc:
   if i<=13 and str(exc).startswith('ERROR screen read failed'):
    # The camera answered, but refused this layer: a photo is firing. Not a lost link, which has other text.
    import ep7twin
    raise ep7twin.BusyScreen('Camera busy during exposure or save (screen read refused)')
   # The camera answered, but refused this one picture. Count it as "no new picture": the caller then reads the
   # session block, which stops the run if the session is really gone. A lost USB link has other text and still stops.
   if i!=14 or not str(exc).startswith(('ERROR screen read failed','ERROR 00002002','ERROR 00002019')) or self.frame_refusals>=20:raise
   self.frame_refusals+=1
   self.log_event('frame_refused',error=str(exc),run=self.frame_refusals)
   return struct.pack('<4I',0x314a564c,self.gen,self.last_publication,0)
  if i==14:self.frame_refusals=0
  if answer==['BUSY 00002019']:
   import ep7twin
   raise ep7twin.BusyScreen('Camera busy during exposure or save (2019)')
  if i==14 and answer in ([],['PIX ']):
   return struct.pack('<4I',0x314a564c,self.gen,self.last_publication,0)
  check(len(answer)==1 and answer[0].startswith('PIX '),'Screen read refused')
  data=bytes.fromhex(answer[0][4:])
  if i==14:
   check(len(data)==16 or 20<=len(data)<=n,'Incomplete live frame read')
  else:
   check(len(data)==n,'Incomplete screen read')
  return data

 # --- MTP inventory & photo copy (fixed 7-entry read-only allowlist) ---
 def query_objects(self,handles):
  out={}
  for i in range(0,len(handles),64):
   chunk=handles[i:i+64]
   lines=self.p.request('O '+' '.join(chunk))
   check(len(lines)==len(chunk),'ObjectInfo batch count mismatch')
   for want,line in zip(chunk,lines):
    h,meta=parse_obj_line(line)
    check(h==want and h not in out,'Unexpected handle in ObjectInfo batch')
    out[h]=meta
  return out

 def verify_object_reread(self,entry):
  """Optional SHA-256 re-read over USB (V) for automated tests."""
  h,size=entry
  reply=self.p.request('V %s %d'%(h,size))
  check(len(reply)==1 and reply[0].startswith('HASH %s %d '%(h,size)),'USB SHA-256 re-read mismatch')
  sha=reply[0].split()[3]
  check(len(sha)==64,'Invalid SHA-256')
  return sha

 def fetch(self,entry,name,*,verify_disk=True):
  h,size=entry
  reply=self.p.request('G %s %d'%(h,size))
  check(len(reply)==1 and reply[0].startswith('GOT %s %d '%(h,size)),'Fetch length mismatch')
  usb_sha=reply[0].split()[3]
  p=self.folder/'received.bin'
  check(p.is_file() and p.stat().st_size==size,'Short read')
  if verify_disk:
   check(digest(p)==usb_sha,'Copy differs from the bytes read over USB')
  dest=self.folder/name
  if dest.exists():
   stem,suf=dest.stem,dest.suffix
   k=2
   while (self.folder/('%s-%03d%s'%(stem,k,suf))).exists():k+=1
   dest=self.folder/('%s-%03d%s'%(stem,k,suf))
  p.rename(dest)
  return dest,usb_sha

 def snapshot_mtp_baseline(self):
  """Record current MTP handle set + file listing (cold L once, then fast H/O)."""
  cache=self.inv_cache
  if cache is not None and cache['gen']==self.gen:
   space,sid,_,handle_set=parse_handles(self.p.request('H'))
   if cache['storage']==sid:
    cached_raw=cache['raw']
    missing=sorted(set(cached_raw)-handle_set)
    added=sorted(handle_set-set(cached_raw))
    raw={k:v for k,v in cached_raw.items() if k in handle_set}
    if added:
     raw.update(self.query_objects(added))
    if missing:
     self.log_event('baseline_handles_removed',count=len(missing))
    files,objects=build_objects(raw)
    self.inv_cache=dict(gen=self.gen,storage=sid,space=space,raw=raw,objects=objects,files=files)
    self.baseline_handles=set(handle_set)
    self.baseline_files=dict(files)
    self.prev=dict(files=files,objects=objects)
    return space,files,objects
  space,sid,files,objects,raw=parse_list_full(self.p.request('L'))
  self.inv_cache=dict(gen=self.gen,storage=sid,space=space,raw=dict(raw),objects=dict(objects),files=dict(files))
  self.baseline_handles=set(raw)
  self.baseline_files=dict(files)
  self.prev=dict(files=files,objects=objects)
  return space,files,objects

 def copy_new_photos(self,*,expected_total=None,records=None,verify_reread=False):
  """Must be called while handed back on MTP (hold 0). Copies all new files since baseline with progress,
  checks size + full Pillow decode, and optional SHA-256 re-read for automated tests."""
  cache=self.inv_cache
  if cache is not None and cache['gen']==self.gen:
   space,sid,_,handle_set=parse_handles(self.p.request('H'))
   if cache['storage']!=sid:
    cache=self.inv_cache=None
  if cache is not None:
   base_h=self.baseline_handles if self.baseline_handles is not None else set(cache['raw'])
   added=sorted(handle_set-base_h)
   removed=sorted(base_h-handle_set)
   if removed:
    self.log_event('handles_removed_before_copy',count=len(removed))
   raw={k:v for k,v in cache['raw'].items() if k in handle_set}
   # Always query added handles plus folders (in case a new folder appeared).
   to_query=sorted(set(added)|{k for k,m in raw.items() if m[0]==FOLDER})
   if to_query:
    raw.update(self.query_objects(to_query))
   files,objects=build_objects(raw)
  else:
   space,sid,files,objects,raw=parse_list_full(self.p.request('L'))
   base_h=self.baseline_handles if self.baseline_handles is not None else set()
   added=sorted(set(raw)-base_h)
   handle_set=set(raw)

  # Select new non-folder files; if photo count > records list, handle-set diff already finds ALL new files!
  new_handles=[h for h in added if objects[h][1]!=FOLDER]
  new_handles.sort(key=lambda h:objects[h][0].casefold())
  if expected_total is not None and records and expected_total>len(records):
   self.log_event('photo_records_overflow',total_saved=expected_total,records_avail=len(records),found_by_list=len(new_handles))
  elif expected_total is not None and len(new_handles)!=expected_total:
   self.log_event('photo_count_mismatch',expected=expected_total,found=len(new_handles))

  pending_files=[]
  total=len(new_handles)
  for idx,h in enumerate(new_handles,1):
   path,fmt,size,parent,date=objects[h]
   fname=path.rsplit('/',1)[-1]
   jpg,usb_sha=self.fetch((h,size),fname,verify_disk=True)
   reread_sha=None
   if verify_reread:
    reread_sha=self.verify_object_reread((h,size))
    check(reread_sha==usb_sha,'SHA-256 re-read mismatch for '+fname)
   pending_files.append(dict(path=path,format=fmt,bytes=size,usb_sha256=usb_sha,
                             reread_sha256=reread_sha,handle=h,local=jpg.name,date=date))
   print('COPY_PROGRESS '+json.dumps(dict(done=idx,total=total,name=fname,local=jpg.name,bytes=size),sort_keys=True),flush=True)

  if pending_files:
   manifest=verify_local_jpegs(self.folder,dict(expected=total,batch=self.copy_batch,files=pending_files))
   self.copy_batch+=1
   try:
    # Tests and the mock camera never write to your photo folder: only the real USB pipe does.
    manifest['photos_folder']=str(deliver(self.folder,manifest['files'],None if type(self.p) is Pipe else self.folder/'photos'))
    print('Photos saved in '+manifest['photos_folder'],flush=True)
   except (OSError,RuntimeError,ValueError) as exc:     # drive missing or full: the checked copies stay in the run folder
    manifest['photos_folder']=str(self.folder);manifest['photos_note']=str(exc)
    self.log_event('photo_folder_failed',error=str(exc))
    print('Could not use your photo folder (%s). Photos are in %s'%(exc,self.folder),flush=True)
  else:
   manifest=dict(expected=0,observed=0,batch=self.copy_batch,files=[])
   store(self.folder/'jpeg.json',manifest)

  self.inv_cache=dict(gen=self.gen,storage=sid,space=space,raw=dict(raw),objects=dict(objects),files=dict(files))
  self.baseline_handles=set(handle_set)
  self.baseline_files=dict(files)
  self.prev=dict(files=files,objects=objects)
  return manifest

 # --- Connect / Hand back / Shoot / Controls ---
 def connect(self,v,*,body_keys_live=True):
  if v[9]==1 and v[8]==3:
   self.nonce=v[3];self.leg=3
   info=self.read_session_block(step='connect')
   print(describe(v))
   print('SESSION '+json.dumps(info,sort_keys=True))
   return 0
  refuse(v[4] in (0,7) and v[37]==0x105,'Connect needs the camera on MTP (0105).')
  self.snapshot_mtp_baseline()
  now=self.status()
  refuse(not now[9] and now[4] in (0,7),'Camera state changed before connect.')
  self.nonce=secrets.randbelow(0xffffffff)+1
  if self.nonce==now[3]:self.nonce=(self.nonce%0xffffffff)+1
  self.leg=3
  self.body_keys_live=bool(body_keys_live)
  op_word=1|((1 if body_keys_live else 0)<<8)
  reply=self.p.request('A %d %d %d %d'%(op_word,self.nonce,self.gen,self.seq))
  if reply==['ACTION 00002019']:
   r=self.status()
   self.nonce=None;self.leg=0
   self.refuse_at(r,explain(*r[42:44]))
  check(reply==['ACTION 00002001'],'Connect action not acknowledged')
  self.seq=(self.seq+1)&0xffffffff
  deadline=time.monotonic()+34
  while True:
   time.sleep(.04)
   r=self.status()
   if r[4]==2 and r[9]==1 and r[8]==3:
    self.copied_session_photos=0
    info=self.read_session_block(step='connect')
    print(describe(r))
    print('SESSION '+json.dumps(info,sort_keys=True))
    return 0
   if r[5]:
    self.log_event('connect_fault',fault=r[5],obs=r[6])
    self.refuse_at(r,explain(r[5],r[6]))
   check(time.monotonic()<deadline,'Connect timed out. '+describe(r))

 def handback(self,v,*,copy_photos=False,verify_reread=False):
  if v[9]==1 and v[49]>>8==0x53:self.refuse_at(v,'A video is recording; stop it with the camera\'s record button first.')
  if v[9]==1 and v[4]==3:
   self.refuse_at(v,'Saving in progress; wait for saving to finish before handing back.')
  if v[9]==1 and v[19]>>16:
   v=self.release_manual(v)
  total_saved=None;records=None
  if v[9]==1:
   refuse(v[8]==3 and v[3],'Cannot hand back: no connected session.')
   self.nonce=v[3];self.leg=3
   try:
    info=self.read_session_block(step='handback')
    total_saved=info['files_saved']
    if copy_photos:
     records=self.records_for(info)
   except Exception as exc:
    self.log_event('handback_pre_session_err',error=str(exc))
   reply=self.p.request('A 4 %d %d %d'%(self.nonce,self.gen,self.seq))
   if reply==['ACTION 00002019']:
    r=self.status()
    if r[4]==3:
     self.refuse_at(r,'Saving in progress; wait for saving to finish before handing back.')
    self.refuse_at(r,explain(*r[42:44]))
   check(reply==['ACTION 00002001'],'Hand back not acknowledged')
   self.seq=(self.seq+1)&0xffffffff
   deadline=time.monotonic()+50
   while True:
    time.sleep(.04)
    r=self.status()
    if not r[9] and r[4] in (0,7) and r[37]==0x105:
     self.leg=0;self.nonce=None
     print(describe(r))
     break
    if r[4]==3:
     self.refuse_at(r,'Saving in progress; wait for saving to finish before handing back.')
    check(time.monotonic()<deadline,'Hand back timed out. '+describe(r))
  else:
   print(describe(v))
  if copy_photos:
   manifest=self.copy_new_photos(expected_total=total_saved,records=records,verify_reread=verify_reread)
   print('GOT_PHOTOS '+json.dumps(manifest,sort_keys=True))
  return 0

 def turned_down(self,r):
  self.log_event('shoot_turned_down',gate=r[42],obs=r[43])
  self.refuse_at(r,TURNED_DOWN%explain(*r[42:44]))

 def shoot_once(self,v,*,fast_copy=False,verify_reread=False,save_timeout=120.0,wait=True):
  """Send ONE shutter press (op 3). NEVER repeats op 3, whatever happens to the reply.
  Shows 'Saving...' only while the camera says saving, adding elapsed time after 10 s."""
  refuse(v[9]==1 and v[8]==3,'Connect first before shooting.')
  if v[49]>>8==0x53:self.refuse_at(v,'A video is recording; stop it with the camera\'s record button first.')
  if v[4]==3:
   self.refuse_at(v,'Saving in progress; wait for saving to finish.')
  if v[37] in BLOCKED_SCREENS:
   self.refuse_at(v,'Blocked screen (%04X) open on the camera; close it first.'%v[37])
  refuse(v[37]==0x108,'Shoot needs the shooting screen (0108).')
  refuse(not v[19],'Release the held key before shooting.')
  self.nonce=v[3];self.leg=3
  seq_before=self.seq
  saved_before=None
  if wait:
   try:saved_before=self.read_session_block(step='shoot-before')['files_saved']
   except Exception as exc:self.log_event('shoot_before_read_failed',error=str(exc))
  # Send op 3 ONCE. Never resubmit.
  try:
   reply=self.p.request('A 3 %d %d %d'%(self.nonce,self.gen,seq_before))
  except (OSError,RuntimeError,ValueError) as exc:
   self.log_event('shoot_reply_lost',error=str(exc),seq=seq_before)
   # Never re-send op 3! Check fresh status once to see whether the camera admitted/saved the shot.
   try:
    after=self.status()
   except Exception as exc2:
    self.done=True
    raise RuntimeError('Shoot reply lost and camera unreachable; shutter NOT repeated: '+str(exc2)) from exc2
   if after[9]==1 and after[8]==3 and (after[2]!=seq_before or after[4]==3):
    self.log_event('shoot_confirmed_after_lost_reply',seq=after[2],phase=after[4])
    reply=['ACTION 00002001']
   else:
    self.refuse_at(after,'Reply to Shoot was lost; shutter was NOT sent again. Check status and photos.')
  if reply==['ACTION 00002019']:
   r=self.status()
   if r[4]==3:
    self.refuse_at(r,'Saving in progress; wait for saving to finish.')
   self.refuse_at(r,explain(*r[42:44]))
  check(reply==['ACTION 00002001'],'Shoot reply unexpected; shutter NOT repeated.')
  if self.seq==seq_before:
   self.seq=(self.seq+1)&0xffffffff
  if not wait and not fast_copy:
   # The Twin's Shoot: one press, straight back to live view. Its ~1 Hz session read shows "Saving..." and the new photo.
   try:
    info=self.read_session_block(step='shoot-sent')
   except Exception as exc:
    self.log_event('shoot_sent_read_failed',error=str(exc))
    info=None
   if not (info and info['saving']):
    try:
     until=time.monotonic()+.5                  # the camera's own check takes well under 0.1 s
     r=self.status()
     while r[16] and time.monotonic()<until:time.sleep(.02);r=self.status()
    except Exception as exc:
     self.log_event('shoot_sent_read_failed',error=str(exc));r=None
    if r and not r[16] and r[4]==2 and r[42]:self.turned_down(r)
   print('Shutter sent once.'+(' '+SAVING_SHORT if info and info['saving'] else ''),flush=True)
   if info:print('SESSION '+json.dumps(info,sort_keys=True))
   return 0

  # Poll until saving completes (phase 3 -> 2). Read session block ~1 Hz while saving.
  started=time.monotonic()
  last_poll=0.0
  last_notice=None
  save_started_host=None
  while True:
   r=self.status()
   now_m=time.monotonic()
   if r[4]==3:
    if save_started_host is None:save_started_host=now_m
    if now_m-last_poll>=SESSION_POLL_SECONDS or last_poll==0.0:
     info=self.read_session_block(step='saving')
     last_poll=now_m
     elapsed=info['save_elapsed_s'] if info['save_elapsed_s']>0 else (now_m-save_started_host)
     msg=saving_line(elapsed)
     if msg!=last_notice:
      print(msg,flush=True)
      last_notice=msg
    if now_m-started>=save_timeout:
     elapsed=(self.last_session['save_elapsed_s'] if self.last_session and self.last_session['save_elapsed_s']>0 else (now_m-save_started_host))
     self.refuse_at(r,saving_line(elapsed)+' Wait for saving to finish.')
    time.sleep(.05 if (now_m-save_started_host)<2.0 else .2)
    continue
   if r[4]==2 and r[9]==1 and r[8]==3:
    if r[42] and not r[16] and save_started_host is None:self.turned_down(r)
    # The press is only queued until word 16 clears; phase 3 can follow a moment later.
    if r[16] or (save_started_host is None and now_m-started<1.5):
     time.sleep(.05)
     if now_m-started>=save_timeout:self.refuse_at(r,'Timed out waiting for the shutter press; shutter NOT repeated.')
     continue
    info=self.read_session_block(step='shoot-done')
    if saved_before is not None and info['files_saved']==saved_before:
     if r[42]:self.turned_down(r)
     print('SESSION '+json.dumps(info,sort_keys=True))
     print(NO_PHOTO)
     return 1
    print('Photo saved'+((' (session total %d)'%info['files_saved']) if info['files_saved'] is not None else '')+'. Back to live view.')
    print('SESSION '+json.dumps(info,sort_keys=True))
    break
   if r[5]:
    self.log_event('shoot_fault',fault=r[5],obs=r[6])
    self.refuse_at(r,explain(r[5],r[6]))
   if now_m-started>=save_timeout:
    self.refuse_at(r,'Timed out waiting for save to finish; shutter NOT repeated.')
   time.sleep(.05)

  if fast_copy:
   return self.get_photos(self.status(),reconnect=True,verify_reread=verify_reread)
  return 0

 def get_photos(self,v,*,reconnect=True,verify_reread=False):
  """Hand back -> copy all new photos with progress & size+decode verify -> reconnect automatically."""
  if v[9]==1 and v[4]==3:
   self.refuse_at(v,'Saving in progress; wait for saving to finish before copying photos.')
  was_connected=bool(v[9]==1 and v[8]==3)
  body_keys=self.body_keys_live
  total_saved=None;records=None
  if was_connected:
   info=self.read_session_block(step='get-photos')
   body_keys=info['body_keys_live']
   total_saved=info['files_saved']
   records=self.records_for(info)
   self.handback(v,copy_photos=False)
   v=self.status()
  manifest=self.copy_new_photos(expected_total=total_saved,records=records,verify_reread=verify_reread)
  if reconnect and was_connected:
   self.connect(self.status(),body_keys_live=body_keys)
  print('GOT_PHOTOS '+json.dumps(manifest,sort_keys=True))
  return 0

 def control_action(self,v,n):
  if v[9]!=1 or v[8]!=3 or not v[3]:
   self.refuse_at(v,'Connect first.')
  if v[4]==3:
   self.refuse_at(v,'Saving in progress; wait for saving to finish.')
  if v[37] in BLOCKED_SCREENS:
   self.refuse_at(v,'Blocked screen (%04X) open on the camera; PC keys wait until it closes.'%v[37])
  self.nonce=v[3];self.leg=3
  reply=self.p.request('A %d %d %d %d'%(n,self.nonce,self.gen,self.seq))
  if reply==['ACTION 00002019']:
   r=self.status()
   if r[42]==73:
    self.log_event('body_key_busy',op=n,screen='%04X'%r[37])
    self.refuse_at(r,'Camera button active (2019); navigation key can be retried.')
   self.refuse_at(r,explain(*r[42:44]))
  check(reply==['ACTION 00002001'],'Unknown action response. Do not resubmit.')
  self.seq=(self.seq+1)&0xffffffff
  end=time.monotonic()+6
  while True:
   time.sleep(.04)
   r=self.status()
   if not r[14] and not r[16]:
    if r[42]:self.refuse_at(r,explain(*r[42:44]))
    return r
   check(time.monotonic()<end,'Pending action on screen %04X. Do not retry.'%r[37])

 def release_manual(self,v):
  if not v[19]>>16:return v
  if self.nonce is None and v[9] and v[3] and v[8]==3:
   self.gen,self.seq,self.nonce,self.leg=v[1],v[2],v[3],3
  r=self.control_action(v,13)
  return r

 def control(self,v,cmd):
  words=cmd.split()
  op=words[0].lower()
  args=words[1:]
  def require(ok,reason):
   if not ok:self.refuse_at(v,reason+' Nothing was sent to the camera.')
  def number(a):
   require(len(a)<=8 and a.lstrip('+-').isascii() and a.lstrip('+-').isdecimal() and a.count('+')+a.count('-')<=1,'Expected a decimal integer.')
   return int(a)
  require(op in NEW,'Unknown command.')
  require(v[9]==1 and v[8]==3,'This action requires a connected session.')
  if op in ('key','down','dial') and v[37]==0x1102 and not v[32]:   # the row reads 0 for about 0.1 s while the highlight moves [camera]
   end=time.monotonic()+.8
   while v[37]==0x1102 and not v[32] and time.monotonic()<end:
    time.sleep(.05);v=self.status()
  if op in ('key','down') and v[37]==0x108 and v[49]==0x5101 and not v[19] and KEYS.get(args[0].upper() if args else '')!=256:
   end=time.monotonic()+1.2   # still finishing a half press: the camera can ignore a button pressed now [camera]
   while v[37]==0x108 and v[49]==0x5101 and time.monotonic()<end:
    time.sleep(.05);v=self.status()
  if v[4]==3 and op not in ('screen_id','frame','stream'):   # live view carries on while a photo saves
   self.refuse_at(v,'Saving in progress; wait for saving to finish.')
  if op in ('frame','stream'):
   args,choice=live_args(args,require)
   require(args in ([],['--overlay']) if op=='frame' else len(args)<=2,'Use frame OUT.jpg [--fast | --display both|pc --fps RATE] or stream [SECONDS] [--overlay] [--fast | --display both|pc --fps RATE].')
   overlay='--overlay' in args
   values=[a for a in args if a!='--overlay']
   require(len(values)<=1 and args.count('--overlay')<=1,'Invalid stream options.')
   seconds=number(values[0]) if values else 30
   require(1<=seconds<=90 or seconds==300,'Use 1 to 90 seconds or 300 for a soak.')
   return self.live_frames(v,0 if op=='frame' else seconds,overlay,choice)
  if op in ('screen_id','wait_change'):
   require(len(args)==int(op=='wait_change'),'Expected screen_id or wait_change SECONDS.')
   if op=='screen_id':print('%04X'%v[37]);return 0
   try:timeout=float(args[0])
   except ValueError:self.refuse_at(v,'Invalid wait time.')
   require(0<=timeout<=10,'Wait time must be 0 to 10 seconds.')
   import ep7twin
   try:
    changed=ep7twin.Twin(self.gen,self.screen_read).wait_change(timeout)
   except ep7twin.ScreenError as exc:
    self.log_event('wait_change_screen_err',error=str(exc))
    changed=False
   print('changed' if changed else 'unchanged')
   return 0
  if op=='snap':
   require(not args,'snap takes no arguments.')
   return self.snapshot(v)
  if op in ('key','down','up'):
   require(v[37] not in BLOCKED_SCREENS,'Blocked screen open on the camera; PC keys wait until it closes.')
   require(len(args)==1 or op=='key' and len(args)==2,'Expected NAME and an optional tap duration for key.')
   name=args[0].upper()
   require(name in KEYS,'Key refused. Only mapped buttons are allowed. Use shoot for S2.')
   code=KEYS[name]
   if code==135:require(False,'USB PLAY is disabled in this version.')
   ms=number(args[1]) if len(args)==2 else 100
   require(1<=ms<=10000,'Key duration must be 1 to 10000 ms.')
   if op!='up':
    require(not v[19],'Release the previous key first.')
    if v[37]!=0x108:require(op=='key' and ms<=150,'Use a short tap outside shooting.')
    # Allow PC navigation on menus opened from either side while still blocking danger rows & blocked screens.
    require(permitted(v[37],v[32],code),'Blocked or unknown screen, page or key for this page.')
    v=self.control_action(v,6+256*code)
    if op=='key':
     try:time.sleep(ms/1000)
     finally:v=self.control_action(self.status(),7+256*code)
   else:
    require(v[19]>>16 in (0,code),'A different key is held.')
    v=self.control_action(v,7+256*code)
  elif op=='dial':
   require(v[37] not in BLOCKED_SCREENS,'Blocked screen open on the camera; PC keys wait until it closes.')
   require(len(args)==2 and args[0].lower() in ('front','rear'),'Expected dial front|rear and a signed count.')
   n=number(args[1])
   require(1<=abs(n)<=5,'Dial step must be between -5 and +5, excluding zero.')
   require(dial_ok(v[37],v[32]),'Dial blocked on this screen or menu item.')
   v=self.control_action(v,8+int(args[0].lower()=='rear')+256*(n+5))
  elif op=='mode':
   require(False,'PC mode changes are off in this version. Turn the mode dial on the camera after handing back.')
  else:
   require(len(args)==(1 if op=='get' else 2),'Expected get SID or set SID VALUE.')
   sid=number(args[0])
   require(sid in SIDS,'Setting is not on the allowlist.')
   if op=='get':
    require(v[37]==0x108,'Settings read requires the shooting screen (0108).')
    v=self.control_action(v,10+256*sid)
    print('SID %d = %d (%s)'%(sid,v[43],SIDS[sid]))
    print('Screen %04X, page %d, sequence %d, manual key %04X.'%(v[37],v[32],v[2],v[19]>>16))
    print(v[43])
    return 0
   value=number(args[1])
   require(v[37]==0x108,'Settings write requires the shooting screen (0108).')
   if sid in EXPOSURE:
    require(value in EXPOSURE[sid],'Exposure value is not in the profile table.')
    idx,expected=EXPOSURE[sid][value]
    v=self.control_action(v,11+256*sid+(idx<<24))
    if v[43]!=expected:
     self.log_event('setting_mismatch',sid=sid,expected=expected,got=v[43])
     self.refuse_at(v,'Setting %d read back %d instead of %d.'%(sid,v[43],expected))
    print('Verified SID %d, property %d, raw scalar %d'%(sid,value,expected))
    return 0
   if sid in WRITES:
    require(value in WRITES[sid],'Setting value is outside the allowed range.')
    v=self.control_action(v,11+256*sid+(value<<24))
    if v[43]!=value:
     self.log_event('setting_mismatch',sid=sid,expected=value,got=v[43])
     self.refuse_at(v,'Readback mismatch. No retry.')
    print('SID %d = %d (%s)'%(sid,v[43],SIDS[sid]))
    print('Screen %04X, page %d, sequence %d, manual key %04X.'%(v[37],v[32],v[2],v[19]>>16))
    print(v[43])
    return 0
   require(False,'Setting %d is read-only in this version.'%sid)
  print('Screen %04X, page %d, sequence %d, manual key %04X.'%(v[37],v[32],v[2],v[19]>>16))
  return 0

 def live_status(self,code=None):
  info=self.last_session
  req=info['requested'] if info else (code or 0)
  app=info['applied'] if info else (code or 0)
  fps=info['decided_fps'] if info else (req//2 or (30 if req&1 else 15))
  d,r=live_label(req);ad,ar=live_label(app)
  return dict(display=d,requested_code=req,requested_display=d,requested_fps=r,camera_request=req,
              applied_code=app,active_display=ad,active_fps=ar,applied_display=ad,applied_fps=ar,
              decided_fps=fps,watchdog=0,fallback=False)

 def live_frames(self,v,seconds,overlay,choice):
  """Protocol-2 live view: selector 14 returns 16-byte n=0 when no new frame (success, not error).
  Reads selector 16 (~1 Hz) to renew watchdog and log telemetry; NO 90-s get 24, NO Auto fallback, NO miss stop."""
  refuse(v[9]==1 and v[8]==3,'Connect first for live view.')
  code=0 if choice is None else choice
  if choice is None and self.lv_choice is not None:
   code=self.lv_choice
  self.lv_choice=code
  mode='pc' if code&1 else 'both'
  folder=self.folder/('frames-'+uuid.uuid4().hex)
  folder.mkdir()
  if seconds:
   store(self.folder/'streaming.json',dict(folder=folder.name,seconds=seconds))
  import ep7twin
  twin=ep7twin.Twin(self.gen,lambda op,params:self.screen_read(op,params,choice=code if params[1]==0x5343000e else 0))
  if self.publication_nonce!=self.nonce:
   self.publication_nonce=self.nonce;self.last_publication=0
  twin.last_publication=self.last_publication
  seen=set()
  begin=time.monotonic()
  next_session_at=begin
  asks=[]
  asked_at=-1
  served=dict(reads=0,osd=0,refused=0)
  def note(row):
   with (folder/'reads.jsonl').open('a',encoding='utf-8') as log:log.write(json.dumps(row)+'\n')
  def claim(attempt):
   taken=folder/('ask-%06d.json'%attempt)
   try:os.replace(folder/'ask',taken)
   except FileNotFoundError:return []
   try:items=load(taken)
   except (ValueError,OSError):items=None
   parsed=parse_asks(items)
   if isinstance(parsed,str):
    served['refused']+=1
    note(dict(ask=taken.name,refused=parsed,attempt=attempt))
    return []
   return parsed
  next_osd=0.0
  last=0.0
  worst=0.0
  count=empty_replies=pulls=0
  finished=False
  cancelled=None
  changed=None
  state_key=None
  buffer=None
  redraws=0
  next_redraw_at=begin
  next_status_at=begin
  try:
   with (folder/'frames.jsonl').open('x',encoding='utf-8') as log:
    while True:
     now_m=time.monotonic()
     start=now_m-begin
     if seconds and start>=seconds:break
     if seconds and (folder/'cancel').exists():
      cancelled=start
      break
     # Read session block ~1 Hz (also renews camera countdown; replaces 90 s get 24).
     if now_m>=next_session_at:
      if seconds and now_m>=next_status_at:
       self.status()               # word 49: a video is recording
       next_status_at=now_m+.5
      info=self.read_session_block(step='stream' if seconds else 'frame')
      next_session_at=now_m+(STREAM_POLL_SECONDS if seconds else SESSION_POLL_SECONDS)
      if seconds:info['focus']=self.focus_boxes(info)
      key=(str(info.get('focus')),info['files_saved'],info['saving'],int(info['save_elapsed_s']),info['half_down'],info['full_down'],info['exposing'],info['recording'],info['screen'])
      if seconds and key!=state_key:
       state_key=key
       note(dict(item='session',session=info,attempt=pulls,start=start))
      if not info['session_on']:
       changed=(info['screen'],info['release'],start)
       break
      # An exposure or a save never ends the stream: the camera goes on making pictures [camera, U5c].
      taking=info['saving'] or info['exposing'] or info['full_down']
      # An arrow screen never ends it either, even while the camera rests its picture (ISO AUTO to LOW: 2.5 s) [camera, U5e].
      if not (info['screen'] in LIVE or info['screen']==0x108 and (info['picture_running'] or taking)):
       if seconds:
        changed=(info['screen'],info['release'],start)
        break
       self.refuse_at(self.status(),MENU_OPEN_LINE if info['screen']==0x1102 else 'Live view paused on screen %04X.'%info['screen'])
     if seconds and now_m>=next_redraw_at:
      next_redraw_at=now_m+REDRAW_POLL_SECONDS
      busy=any(self.last_session[k] for k in ('saving','exposing','full_down'))   # it refuses screen reads then
      was,buffer=buffer,buffer if busy else self.screen_buffer(buffer)
      if was is not None and buffer!=was:
       redraws+=1
       note(dict(item='redraw',redraws=redraws,attempt=pulls,start=start))
     if seconds and not asks:asks=claim(pulls+1)
     if asks and asked_at!=pulls:
      asked_at=pulls
      item=asks.pop(0)
      try:
       cur_v=self.status()
       if item=='osd':
        if cur_v[37]==0x108 and cur_v[4]==2 or cur_v[37] in LIVE and cur_v[4]!=3:
         out=folder/('osd-%06d'%(pulls+1))
         shot=ep7twin.Twin(self.gen,self.screen_read,boxes=2*FOCUS_BOXES).snap(out)
         served['osd']+=1
         note(dict(item='osd',folder=out.name,file=out.name+'/screen.png',read_ms=shot.get('read_ms'),attempt=pulls+1,start=start))
        else:
         served['refused']+=1
         note(dict(item='osd',refused='camera busy on screen %04X'%cur_v[37],attempt=pulls+1,start=start))
       else:
        sid=int(item[5:])
        if cur_v[37]==0x108 and cur_v[4]==2:
         after=self.control_action(cur_v,10+256*sid)
         served['reads']+=1
         note(dict(item='read %d'%sid,sid=sid,name=SIDS[sid],value=after[43],attempt=pulls+1,start=start,sequence=after[2]))
      except (Refusal,ep7twin.ScreenError) as exc:
       served['refused']+=1
       note(dict(item=item,refused=str(exc),attempt=pulls+1,start=start))
      continue
     show=overlay and start>=next_osd
     pulls+=1
     try:
      f=twin.frame(osd=show)
     except ep7twin.ScreenError as exc:
      self.log_event('frame_screen_err',error=str(exc),attempt=pulls)
      if not seconds:
       self.refuse_at(self.status(),'Frame unavailable (%s).'%exc)
      time.sleep(.02)
      continue
     if f is None:
      # Protocol 2: 16-byte header with JPEG length 0 ("no new frame") is normal success!
      empty_replies+=1
      if not seconds:
       if empty_replies>=10:
        info=self.read_session_block(step='frame-empty')
        self.refuse_at(self.status(),SAVING_SHORT if info['saving'] else MENU_OPEN_LINE if info['screen']==0x1102 else 'No new frame yet.')
       time.sleep(.015)
       continue
      # Check session block immediately if picture may have paused (menu/save).
      info=self.read_session_block(step='stream-empty')
      next_session_at=time.monotonic()+STREAM_POLL_SECONDS
      if info['screen']!=0x108 and info['screen'] not in LIVE:
       changed=(info['screen'],info['release'],time.monotonic()-begin)
       break
      time.sleep(.015)
      continue
     self.last_publication=f['id']
     elapsed=time.monotonic()-begin
     sample=hashlib.sha256(f['jpeg']).hexdigest()
     pixels=f['pixel_sha256']
     included=not seconds or elapsed<=seconds
     path=folder/('%010d.jpg'%f['id'])
     with path.open('xb') as dst:dst.write(f['jpeg'])
     if show:
      f['image'].save(path.with_suffix('.png'))
      next_osd=elapsed+3
     decision=self.live_status(code)
     row=dict(live_mode=mode,**decision,attempt=pulls,generation=self.gen,sequence=self.seq,nonce=self.nonce,id=f['id'],file=path.name,
              sha256=sample,pixels=pixels,unique=pixels not in seen,overlay=show,start=start,decoded=elapsed,gap=elapsed-last,inside=included)
     log.write(json.dumps(row)+'\n')
     log.flush()
     if included:
      count+=1
      seen.add(pixels)
      worst=max(worst,elapsed-last)
      last=elapsed
     if not seconds:
      print('Frame file '+str(path))
      print('Live '+json.dumps(decision,sort_keys=True))
      return 0
   finished=True
  finally:
   if seconds:
    early=cancelled if changed is None else changed[2]
    span=seconds if early is None else early
    decision=self.live_status(code)
    summary=dict(live_mode=mode,**decision,seconds=seconds,frames=count,unique=len(seen),
                 fps=len(seen)/span if span>0 else 0.0,max_gap=max(worst,span-last),
                 attempts=pulls,empty_replies=empty_replies,misses=0,miss_fraction=0.0,
                 completed=finished,generation=self.gen,sequence=self.seq,nonce=self.nonce,
                 **({'cancelled':True,'elapsed':round(span,3)} if cancelled is not None else {}),
                 **({'screen_changed':'%04X'%changed[0],'release':changed[1],'elapsed':round(span,3)} if changed is not None else {}))
    if any(served.values()):summary.update(asks=served)
    store(folder/'summary.json',summary)
    try:(self.folder/'streaming.json').unlink()
    except OSError:pass
  print('Live '+json.dumps(self.live_status(code),sort_keys=True))
  if cancelled is not None:print('Stream cancelled on request after %.2f s.'%cancelled)
  if changed is not None and changed[0]==0x1102:print(MENU_OPEN_LINE)
  early=cancelled if changed is None else changed[2]
  print('%d decoded, %d unique images in %d s, %.2f fps, %d empty replies in %d pulls, longest gap %.3f s. Saved %s'%(count,len(seen),seconds if early is None else int(early),summary['fps'],empty_replies,pulls,summary['max_gap'],folder))
  return 0

 def snapshot(self,v):
  """Read the camera's OSD/menu screen on any non-blocked screen (896-byte row stride always)."""
  refuse(v[9]==1 and v[8]==3,'Connect first before reading the display.')
  if v[4]==3:
   self.refuse_at(v,'Saving in progress; try again after saving finishes.')
  if v[37] in BLOCKED_SCREENS:
   self.refuse_at(v,'Blocked screen (%04X) open on the camera; PC display read waits.'%v[37])
  folder=self.folder/('osd-'+uuid.uuid4().hex)
  import ep7twin
  try:
   ep7twin.Twin(self.gen,self.screen_read,boxes=int(FOCUS_BOXES)).snap(folder)
  except ep7twin.BusyScreen as exc:
   self.log_event('osd_busy_2019',screen='%04X'%v[37])
   self.refuse_at(v,str(exc))
  except (ep7twin.ScreenError,OSError,ValueError,IndexError) as exc:
   self.log_event('osd_snap_err',screen='%04X'%v[37],error=str(exc))
   self.refuse_at(v,'Screen read failed (%s). Session continues.'%exc)
  now=self.status()
  print('Screen %04X, page %d. Saved %s'%(now[37],now[32],folder/'screen.png'))
  return 0

 def release(self,v):
  return self.handback(v,copy_photos=False)

 def recover(self,v):
  """Recover a connected session back to clean MTP (0105). Refuses while saving."""
  self.inv_cache=None
  if not v[9]:
   print(describe(v))
   print('Camera is already on MTP.' if v[37]==0x105 else
         'No session to recover, and the camera has left its MTP screen. Unplug the cable, plug it back in and choose MTP.')
   return 0
  if v[4]==3:
   self.refuse_at(v,'Saving in progress; wait for saving to finish before recovery.')
  self.nonce=v[3];self.leg=v[8]
  if v[19]>>16:
   try:v=self.release_manual(v)
   except Refusal:pass
  reply=self.p.request('A 5 %d %d %d'%(self.nonce,self.gen,self.seq))
  if reply==['ACTION 00002019']:
   r=self.status()
   self.refuse_at(r,explain(*r[42:44]))
  check(reply==['ACTION 00002001'],'Recovery response unexpected.')
  self.seq=(self.seq+1)&0xffffffff
  deadline=time.monotonic()+50
  while True:
   time.sleep(.1)
   r=self.status()
   if not r[9] and r[4] in (0,7) and r[37]==0x105:
    self.leg=0;self.nonce=None
    print(describe(r))
    print('Recovered. Camera is back on MTP.')
    return 0
   if r[4]==3:
    self.refuse_at(r,'Saving in progress; wait for saving to finish.')
   check(time.monotonic()<deadline,'Recovery timed out. '+describe(r))

 def command(self,cmd):
  parts=cmd.split() if isinstance(cmd,str) else []
  if not parts:
   self.refuse_at(self.status(),'Invalid command.')
  op=parts[0].lower()
  args=parts[1:]
  self.failed_probe=False
  try:
   v=self.status()
  except RuntimeError:
   self.failed_probe=self.done and self.gen is not None
   raise
  if op not in CMDS:
   return self.control(v,cmd)
  if op=='status':
   print(describe(v))
   if v[9]==1 and v[8]==3:
    info=self.read_session_block(step='status')
    print('SESSION '+json.dumps(info,sort_keys=True))
    print('Live '+json.dumps(self.live_status(),sort_keys=True))
   else:
    print('Live idle, Auto')
   advice=held_advice(v)
   if advice:print(advice)
   return 0
  if op=='session':
   refuse(v[9]==1 and v[8]==3,'Connect first to read the session block.')
   step=args[0] if args else 'poll'
   info=self.read_session_block(step=step)
   print('SESSION '+json.dumps(info,sort_keys=True))
   return 0
  if op=='photos':
   refuse(v[9]==1 and v[8]==3,'Connect first to read photo records.')
   info=self.read_session_block(step='photos')
   recs=self.records_for(info)
   payload=dict(
    total_saved=info['files_saved'],
    records_avail=info['photo_records_avail'],
    overflow=bool(info['files_saved'] and recs and info['files_saved']>len(recs)),
    records=recs,
   )
   print('PHOTOS '+json.dumps(payload,sort_keys=True))
   return 0
  if op in ('connect','enter'):
   body_live='--no-body-shutter' not in args
   return self.connect(v,body_keys_live=body_live)
  if op in ('handback','leave'):
   copy_photos='--copy' in args
   verify_reread='--verify-reread' in args
   return self.handback(v,copy_photos=copy_photos,verify_reread=verify_reread)
  if op=='shoot':
   fast_copy='--fast' in args
   verify_reread='--verify-reread' in args
   save_timeout=120.0
   if '--save-timeout' in args:
    idx=args.index('--save-timeout')
    if idx+1<len(args):save_timeout=float(args[idx+1])
   return self.shoot_once(v,fast_copy=fast_copy,verify_reread=verify_reread,save_timeout=save_timeout,wait='--no-wait' not in args)
  if op=='get-photos':
   reconnect='--no-reconnect' not in args
   verify_reread='--verify-reread' in args
   return self.get_photos(v,reconnect=reconnect,verify_reread=verify_reread)
  if op=='recover':
   return self.recover(v)
  if op=='release':
   return self.release(v)
  if op=='stop':
   self.done=True
   print('Stopping the PC helper. Camera session unchanged.')
   print(describe(v))
   return 0
  self.refuse_at(v,'Unknown command '+op)

# --- Single-owner service + IPC ---
def process_state(pid):
 kernel=ctypes.WinDLL('kernel32',use_last_error=True)
 kernel.OpenProcess.restype=wintypes.HANDLE
 handle=kernel.OpenProcess(0x101000,False,pid)
 if not handle:
  if ctypes.get_last_error()==87:return None
  raise ctypes.WinError(ctypes.get_last_error())
 handle=wintypes.HANDLE(handle)
 try:
  times=[wintypes.FILETIME() for _ in range(4)]
  if not kernel.GetProcessTimes(handle,*(ctypes.byref(t) for t in times)):
   raise ctypes.WinError(ctypes.get_last_error())
  wait=kernel.WaitForSingleObject(handle,0)
  if wait==0:return None
  if wait!=258:raise ctypes.WinError(ctypes.get_last_error())
  return (times[0].dwHighDateTime<<32)|times[0].dwLowDateTime
 finally:kernel.CloseHandle(handle)

OWNER_NAME='Local\\om-usb-camera-owner'
def own_camera(folder):
 k=ctypes.WinDLL('kernel32',use_last_error=True)
 k.CreateMutexW.restype=wintypes.HANDLE
 k.CreateMutexW.argtypes=(ctypes.c_void_p,wintypes.BOOL,wintypes.LPCWSTR)
 k.WaitForSingleObject.argtypes=(wintypes.HANDLE,wintypes.DWORD)
 k.WaitForSingleObject.restype=wintypes.DWORD
 h=k.CreateMutexW(None,False,OWNER_NAME)
 check(h,'Camera owner lock unavailable (error %d). Nothing was sent.'%ctypes.get_last_error())
 got=k.WaitForSingleObject(h,3000)
 info=mmap.mmap(-1,512,tagname=OWNER_NAME+'.record')
 if got in (0,0x80):
  record=dict(pid=os.getpid(),run=folder.name,home=str(HOME),since=datetime.now().isoformat(timespec='seconds'))
  info.seek(0);info.write(json.dumps(record).encode().ljust(512,b'\0')[:512])
  return h,info
 try:owner=json.loads(bytes(info[:512]).rstrip(b'\0') or b'{}')
 except ValueError:owner={}
 info.close();k.CloseHandle(h)
 where=' Its run folder: %s\\%s.'%(owner['home'],owner['run']) if owner.get('run') else ''
 text='Another om-usb helper owns the camera (PID %s).%s Nothing was sent to the camera.'%(owner.get('pid','unknown'),where)
 store(folder/'owner-refused.json',dict(text=text,owner=owner))
 return None

def release_camera(owner):
 h,info=owner
 info.seek(0);info.write(b'\0'*512);info.close()
 k=ctypes.WinDLL('kernel32',use_last_error=True)
 k.ReleaseMutex(wintypes.HANDLE(h));k.CloseHandle(wintypes.HANDLE(h))

def serve(folder):
 owner=own_camera(folder)
 if owner is None:return
 try:
  with open(HOME/'service.lock','a+b') as lock:
   until=time.monotonic()+3
   while True:
    try:
     lock.seek(0)
     msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
     break
    except OSError:
     if time.monotonic()>=until:raise
     time.sleep(.05)
   serve_owned(folder)
 finally:release_camera(owner)

def _event(folder,channel):
 try:return CreateEvent(None,False,False,'Local\\EP7Live1.'+folder.name+'.'+channel)
 except OSError:return None

def _signal(folder,channel):
 event=_event(folder,channel)
 if event is None:return
 try:SetEvent(event)
 except OSError:pass
 finally:CloseHandle(event)

def _wait(event,ms):
 if event is not None:
  try:return WaitForSingleObject(event,ms)
  except OSError:pass
 time.sleep(ms/1000)

_IDLE,_REQUEST,_ANSWER=1,2,3
def _mailbox(token):
 if token:
  try:return mmap.mmap(-1,65536,tagname='Local\\EP7Live1.'+token)
  except OSError:pass

def _publish(box,state,data):
 payload=json.dumps(data).encode('ascii')+b'\0'
 if len(payload)>=len(box):return False
 box[1:1+len(payload)]=payload
 box[0]=state
 return True

def _read_box(box):
 return json.loads(box[1:box.find(b'\0',1)])

def _key(folder,stamp,cmd):
 check(len(stamp)==13 and stamp[6]=='-' and (stamp[:6]+stamp[7:]).isdigit(),'Invalid request stamp')
 head=cmd.split()[0] if cmd.split() else 'control'
 return folder/(stamp+'-'+(head if head in CMDS else 'control')+'.request')

_kernel=ctypes.WinDLL('kernel32',use_last_error=True)
_kernel.FindFirstFileExW.restype=wintypes.HANDLE
def _run_names(folder,mask):
 data=wintypes.WIN32_FIND_DATAW()
 entry=ctypes.byref(data)
 handle=_kernel.FindFirstFileExW(str(folder/mask),1,entry,0,None,2)
 if handle==ctypes.c_void_p(-1).value:
  error=ctypes.get_last_error()
  if error==2:return
  raise ctypes.WinError(error)
 handle=wintypes.HANDLE(handle)
 try:
  while True:
   name=data.cFileName
   if not (data.dwFileAttributes&0x400 and name.lower().endswith('.answer')) or (folder/name).exists():
    yield name
   if not _kernel.FindNextFileW(handle,entry):
    error=ctypes.get_last_error()
    if error==18:return
    raise ctypes.WinError(error)
 finally:_kernel.FindClose(handle)

def _pending(folder):
 with contextlib.closing(_run_names(folder,'*.request')) as names:
  name=next(names,None)
  return folder/name if name else None

def _new_request(folder,cmd):
 unresolved='An earlier request is unresolved. No command queued.'
 check(not _pending(folder),unresolved)
 names={name.lower() for name in _run_names(folder,'*')}
 check(all(name[:-len('.claimed')]+'.answer' in names for name in names if name.endswith('.claimed')),unresolved)
 now=datetime.now()
 while True:
  stamp=now.strftime('%H%M%S-%f')
  key=_key(folder,stamp,cmd)
  if key.with_suffix('.answer').name not in names:return stamp,key
  now+=timedelta(microseconds=1)

def code_id():
 """Which version of these files is this? A helper left running from before an update must not serve the new app."""
 digest=hashlib.sha256()
 for path in sorted(p for p in HERE.iterdir() if p.suffix in ('.py','.exe')):digest.update(path.name.encode()+b'\0'+path.read_bytes())
 return digest.hexdigest()

def replace_outdated(folder,wait=3.0):
 """On Connect: ask a helper that runs older files to end. It does so only while no session is open on the camera."""
 record=load(folder/'ready.json')
 if record.get('code') in (None,code_id()):return False
 store(folder/'retire.json',True)
 _signal(folder,'request')
 until=time.monotonic()+wait
 while alive(folder):
  if time.monotonic()>=until:return False
  time.sleep(.05)
 return True

def serve_owned(folder):
 code=code_id()
 pipe=Pipe(folder)
 requests=_event(folder,'request')
 token=uuid.uuid4().hex
 box=_mailbox(token)
 try:
  state=Session(pipe)
  if box is not None:box[0]=_IDLE
  store(folder/'ready.json',dict(protocol=PROTOCOL,release=RELEASE,build='protocol-2-u5',
        live_jpeg=1,live_fast=1,live_fps=1,live_renew=1,session_block=1,photo_queue=1,code=code,
        pid=os.getpid(),created=process_state(os.getpid()),run=folder.name,ipc=token if box is not None else None))
  _signal(folder,'ready')
  expires=time.monotonic()+240
  while time.monotonic()<expires:
   fast=box is not None and box[0]==_REQUEST
   if fast:
    stamp,cmd=_read_box(box)
    taken=_key(folder,stamp,cmd).with_suffix('.claimed')
    with taken.open('x',encoding='utf-8') as f:json.dump(cmd,f,ensure_ascii=False)
   else:
    pending=_pending(folder)
    if not pending:
     if not state.linked and (folder/'retire.json').exists():break
     _wait(requests,80);continue
    taken=pending.with_suffix('.claimed')
    pending.rename(taken)
    cmd=load(taken)
   stream=io.StringIO()
   head=cmd.split()[0] if cmd.split() else ''
   tmo=900 if head in ('leave','handback','get-photos','release','recover') else 370 if head=='stream' else 240
   guard=threading.Timer(tmo,pipe.p.kill);guard.daemon=True;guard.start()
   try:
    with contextlib.redirect_stdout(stream):rc=state.command(cmd)
   except Refusal as exc:
    rc=1;print('REFUSED',('Screen %04X.'%state.last_screen if state.last_screen is not None and 'Screen ' not in str(exc) else ''),exc,'The session continues.',file=stream)
   except Exception as exc:
    state.stopped=True;rc=2;print('STOP',('Screen %04X.'%state.last_screen if state.last_screen is not None else 'Screen unavailable.'),exc,file=stream)
   finally:guard.cancel();guard.join()
   msg=stream.getvalue()
   if rc==2 and getattr(state,'failed_probe',False):
    store(folder/'link-lost.json',dict(request=taken.name,command=cmd,message=msg,preflight=True))
   if rc==2 and not (folder/'first-fault.json').exists():
    store(folder/'first-fault.json',dict(request=taken.name,command=cmd,message=msg))
   retiring=state.done or pipe.p.poll() is not None
   if retiring:
    pipe.close();pipe=None
    store(folder/'ended.json',True)
   store(taken.with_suffix('.answer'),[rc,msg])
   if fast and not _publish(box,_ANSWER,[taken.name,rc,msg]):box[0]=_IDLE
   _signal(folder,'answer')
   if retiring:break
   expires=time.monotonic()+240
 finally:
  if box is not None:box.close()
  if requests is not None:CloseHandle(requests)
  if pipe is not None:
   pipe.close()
   store(folder/'ended.json',True)

def alive(folder):
 if (folder/'ended.json').exists() or not (folder/'ready.json').exists():return False
 record=load(folder/'ready.json')
 if type(record) is int:
  check(process_state(record) is None,'A legacy helper may still own the connection; wait for it to exit.')
  return False
 check(record['run']==folder.name,'Helper run identity mismatch')
 return record['created'] is not None and process_state(record['pid'])==record['created']

def cancel_stream(folder=None):
 if folder is None:
  try:run=load(HOME/'current.json')
  except FileNotFoundError:return 0,'No helper session. Nothing to cancel.'
  check(isinstance(run,str) and Path(run).name==run and run not in ('','.','..'),'Invalid run identity')
  folder=HOME/run
 try:name=load(Path(folder)/'streaming.json')['folder']
 except FileNotFoundError:return 0,'No stream running. Nothing to cancel.'
 check(isinstance(name,str) and len(name)==39 and name.startswith('frames-') and all(c in '0123456789abcdef' for c in name[7:]),'Invalid stream identity')
 target=Path(folder)/name
 if not target.is_dir() or (target/'summary.json').exists():return 0,'No stream running. Nothing to cancel.'
 try:(target/'cancel').open('x').close()
 except FileExistsError:pass
 return 0,'Cancel requested for %s. The stream ends after its current pull.'%name

def ask_stream(items,folder=None):
 parsed=parse_asks(items)
 if isinstance(parsed,str):return 1,parsed
 if folder is None:
  try:run=load(HOME/'current.json')
  except FileNotFoundError:return 0,'No helper session. Nothing asked.'
  check(isinstance(run,str) and Path(run).name==run and run not in ('','.','..'),'Invalid run identity')
  folder=HOME/run
 try:name=load(Path(folder)/'streaming.json')['folder']
 except FileNotFoundError:return 0,'No stream running. Nothing asked.'
 check(isinstance(name,str) and len(name)==39 and name.startswith('frames-') and all(c in '0123456789abcdef' for c in name[7:]),'Invalid stream identity')
 target=Path(folder)/name
 if not target.is_dir() or (target/'summary.json').exists():return 0,'No stream running. Nothing asked.'
 new=target/('ask-new-'+uuid.uuid4().hex)
 new.write_text(json.dumps(parsed),encoding='utf-8')
 os.replace(new,target/'ask')
 return 0,'Asked %s of %s. Served between its pulls; results in reads.jsonl.'%(', '.join(parsed),name)

def client(cmd):
 words=cmd.upper().split()
 if words[:1]==['MODE']:
  print('REFUSED PC mode changes are off in this version. Turn the mode dial on the camera after handing back. Nothing sent.')
  return 2
 if len(words)>1 and words[0] in ('KEY','DOWN','UP') and words[1] in ('PLAY','PLAYBACK','135','0X87'):
  print('REFUSED USB PLAY is disabled in this version. Nothing sent.')
  return 2
 if not HOME.is_dir():HOME.mkdir(parents=True,exist_ok=True)
 with open(HOME/'client.lock','a+b') as lock:
  lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
  return transact(cmd)

def transact(cmd,prior=None):
 ptr=HOME/'current.json'
 try:run=load(ptr)
 except FileNotFoundError:run=None
 check(run is None or isinstance(run,str) and Path(run).name==run and run not in ('','.','..'),'Invalid run identity')
 folder=HOME/run if run else None
 reused=bool(folder and alive(folder))
 head=cmd.split()[0] if cmd.split() else ''
 if reused and head in ('connect','enter') and replace_outdated(folder):reused=False
 if not reused:
  if folder and ((folder/'first-fault.json').exists() or not (folder/'ended.json').exists()):
   check(head in ('status','recover'),'Previous session stopped or ended unexpectedly. Start with a new status.')
  check(head in ('status','connect','enter','recover','release','get-photos'),'No persistent session. Start with status or connect.')
  folder=HOME/(datetime.now().strftime('%Y%m%d-%H%M%S-')+uuid.uuid4().hex[:8])
  folder.mkdir()
  ready=_event(folder,'ready')
  try:
   with open(folder/'service.log','wb') as log:
    p=subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),'--serve',folder.name],cwd=folder,stdin=subprocess.DEVNULL,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
   start=time.monotonic()
   while not (folder/'ready.json').exists():
    if p.poll() is not None and (folder/'owner-refused.json').exists():
     check(False,load(folder/'owner-refused.json')['text'])
    check(p.poll() is None and time.monotonic()-start<12,'Helper unavailable. See '+str(folder))
    _wait(ready,100)
  finally:
   if ready is not None:CloseHandle(ready)
  store(ptr,folder.name)
  if prior:store(folder/'reconnect.json',prior)
 stamp,key=_new_request(folder,cmd)
 record=load(folder/'ready.json')
 check(record.get('protocol')==PROTOCOL,'An earlier helper owns this PC session (protocol %s != %d). Wait for it to end.'%(record.get('protocol'),PROTOCOL))
 answer=key.with_suffix('.answer')
 reply=_event(folder,'answer')
 box=_mailbox(record.get('ipc'))
 try:
  check(box is None or box[0]!=_REQUEST,'An earlier request is unresolved. No command queued.')
  fast=box is not None and box[0] in (_IDLE,_ANSWER) and _publish(box,_REQUEST,[stamp,cmd])
  if not fast:store(key,cmd)
  _signal(folder,'request')
  start=time.monotonic()
  limit=915 if head in ('leave','handback','get-photos','release','recover') else 385 if head=='stream' else 255
  while not answer.exists():
   check(time.monotonic()-start<limit and (alive(folder) or (folder/'ended.json').exists() or answer.exists()),'Connection lost or timed out. Do not resend. Keep the run folder.')
   _wait(reply,100)
  if fast and box[0]==_ANSWER:
   name,rc,msg=_read_box(box)
   check(name==key.with_suffix('.claimed').name,'Unexpected answer identity')
  else:rc,msg=load(answer)
 finally:
  if box is not None:box.close()
  if reply is not None:CloseHandle(reply)
 lost=folder/'link-lost.json'
 if reused and prior is None and rc==2 and (folder/'ended.json').exists() and lost.exists():
  proof=load(lost)
  if proof.get('request')==key.with_suffix('.claimed').name and proof.get('preflight') is True and proof.get('command')==cmd:
   print('Previous WPD session ended. Reopening for status only. Saved',folder,flush=True)
   return transact('status',dict(previous=folder.name,original=cmd,reason=msg))
 if head=='frame' and rc==0 and FRAME_TARGET is not None:
  line=next(x for x in msg.splitlines() if x.startswith('Frame file '))
  source=Path(line[11:]).resolve()
  check(source.parent.parent==folder.resolve() and source.parent.name.startswith('frames-') and source.suffix=='.jpg','Unexpected frame path')
  with FRAME_TARGET.open('xb') as dst:dst.write(source.read_bytes())
  print('Saved',FRAME_TARGET)
 print('Run folder',folder,flush=True)
 print(msg,end='')
 if prior and prior['original']!='status':
  print('The original command was not sent. Check the fresh status before proceeding.')
  return rc or 1
 return rc

if __name__=='__main__':
 # session-table is purely offline: reads a saved run folder's session.jsonl with no device needed.
 if len(sys.argv)==3 and sys.argv[1]=='session-table':
  print(format_session_table(sys.argv[2]))
  sys.exit(0)
 if os.environ.get('OM_USB_LAUNCHER')!='U5-pc' or not os.environ.get('CAMERA_USB_ID','').strip():
  sys.exit('Nothing sent. Start it with python PC/run.py helper … from the kit root.')
 try:
  if len(sys.argv)==3 and sys.argv[1]=='--serve' and (HOME/sys.argv[2]).parent==HOME and Path.cwd()==HOME/sys.argv[2]:
   serve(Path.cwd())
  elif sys.argv[1:]==['cancel']:
   rc,text=cancel_stream();print(text);sys.exit(rc)
  elif len(sys.argv)>=3 and sys.argv[1]=='ask':
   rc,text=ask_stream(['osd' if a=='osd' else 'read '+a for a in sys.argv[2:]]);print(text);sys.exit(rc)
  elif sys.argv[1:]==['--page-frame']:
   FRAME_TARGET=None;sys.exit(client('frame --overlay'))
  elif len(sys.argv)>=2 and sys.argv[1]=='stream':
   live_args(sys.argv[2:],check);sys.exit(client(' '.join(sys.argv[1:])))
  elif len(sys.argv)>=2 and sys.argv[1]=='frame':
   args=sys.argv[2:]
   paths,choice=live_args(args,check)
   if not paths and choice is not None:sys.exit(client('frame '+' '.join(args)))
   check(len(paths)==1 and not paths[0].startswith('--'),'Use frame OUT.jpg [--display both|pc] [--fps RATE]')
   FRAME_TARGET=Path(paths[0]).resolve()
   args.remove(paths[0])
   check(FRAME_TARGET.suffix.lower() in ('.jpg','.jpeg') and not FRAME_TARGET.exists() and FRAME_TARGET.parent.is_dir(),'Choose a new .jpg in an existing directory')
   sys.exit(client(' '.join(['frame']+args)))
  elif len(sys.argv)>=2 and (sys.argv[1] in NEW or sys.argv[1] in CMDS):
   sys.exit(client(' '.join(sys.argv[1:])))
  else:
   sys.exit('Usage: python -B PC/run.py helper status|connect|shoot [--fast] [--verify-reread]|get-photos [--no-reconnect] [--verify-reread]|handback [--copy]|session|photos|session-table RUN_FOLDER|recover|stop|key NAME [ms]|down NAME|up NAME|dial WHEEL N|get SID|set SID VALUE|frame OUT.jpg|stream [SECONDS]|cancel|ask osd|SID|snap|screen_id|wait_change SECONDS')
 except Exception as exc:sys.exit('STOP '+str(exc))
