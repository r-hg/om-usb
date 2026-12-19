"""Offline verification of one saved dry-leg OSD. No service calls or file writes."""
import hashlib, json, re, sys
from pathlib import Path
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
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'pc'))
import ep7twin

def require(ok,detail):
    if not ok:raise ValueError(detail)

def verify(folder,generation):
    folder=Path(folder)
    lines=(folder/'raw.log').read_bytes().splitlines()
    xs=[i for i,line in enumerate(lines) if b' > X ' in line and not any(t in line for t in (b' > X 15 ',b' > X 16 ',b' > X 17 '))]  # skip status/session/photo-record reads
    require(xs and lines[xs[0]].endswith((' > X 1 %d 0 492'%generation).encode()),'Missing opening DC request')
    require(re.fullmatch(rb'PIX [0-9a-fA-F]{984}',lines[xs[0]+1]),'DC response length or encoding')
    n=0
    def wire(op,params):
        nonlocal n
        i=ep7twin.validate(op,params)
        require(n<len(xs),'Missing X response')
        pos=xs[n];n+=1
        cmd=(' > X %d %d %d %d'%(i,*params[2:])).encode()
        require(lines[pos].endswith(cmd),'Read sequence mismatch')
        pix,ok=lines[pos+1:pos+3]
        require(b'(detailed notes are off)' not in pix,'This run has no screen data. Run notes on, then repeat it')
        require(ok==b'OK' and re.fullmatch(rb'PIX [0-9a-fA-F]+',pix) and len(pix)==4+2*params[4],'Malformed transfer')
        return bytes.fromhex(pix[4:].decode())
    frame=ep7twin.Twin(generation,wire).snap()
    require(n==len(xs),'Unexpected extra screen requests')
    d,=folder.glob('osd-*')
    saved=json.loads((d/'screen.json').read_text(encoding='utf-8'))['sha256']
    require(set(saved)==set(frame['raw']) and len(frame['raw']['state'])==8,'Missing raw fields')
    for k,v in frame['raw'].items():
        require((d/(k+'.bin')).read_bytes()==v and hashlib.sha256(v).hexdigest()==saved[k],'Buffer mismatch '+k)
    with Image.open(d/'screen.png')as im:
        im.load()
        require(im.size==(720,480) and im.mode==frame['image'].mode and im.tobytes()==frame['image'].tobytes(),'Bad PNG or render mismatch')
    return dict(first_hex=984,reads=n,size=[720,480],raw_verified=len(saved),pixel_match=True)

