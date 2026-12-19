"""Adapter for one verified protocol-v2 profile. Refuse untested configurations."""
import os,json,hashlib,re
from pathlib import Path
ROOT=Path(__file__).resolve().parent
raw=(ROOT/'profile.json').read_bytes()
if hashlib.sha256(raw).hexdigest()!='415a5ffb1488c5e398e4b31520d77e811ef3104dce406c6fb2db9a4b1e412f8c':
    raise RuntimeError('Body profile has changed. Revalidate this port before connecting.')
P=json.loads(raw)
VERSIONS=json.loads((ROOT/'firmware-versions.json').read_text(encoding='utf-8'))
ACCEPTED_MARKERS={int(k,0):v for k,v in VERSIONS.get('markers',{}).items()}
OLDER_MARKERS=frozenset(int(x,0) for x in VERSIONS.get('older_markers',[]))
OLDER_FIRMWARE_MSG=VERSIONS.get(
    'older_firmware_message',
    'This camera is running older om-usb firmware (protocol 1); flash U5 (protocol 2) firmware before connecting.',
)
HOME=Path(os.environ['LOCALAPPDATA'])/'CameraUSB'/P['id']/P['release']
def check_marker(marker):
    if marker in ACCEPTED_MARKERS:
        return ACCEPTED_MARKERS[marker]
    if marker in OLDER_MARKERS:
        raise ValueError(OLDER_FIRMWARE_MSG)
    raise ValueError('This camera is not running compatible U5 (protocol 2) firmware; flash U5 firmware before connecting.')
def table(key):
    return {int(i):v for i,v in P[key].items()}
EXPOSURE={i:{int(n):tuple(pair) for n,pair in d.items()} for i,d in table('exposure').items()}
def permitted(screen,page,key):
    from pc.buttons import permitted as test
    return key in P['keys'].values() and screen not in P['blocked_screen_ids'] and test(screen,page,key)
def identity():
    serial=(HOME/'device.txt').read_text(encoding='ascii').strip()
    if not re.fullmatch('[A-Za-z0-9_-]{4,48}',serial):raise ValueError('Invalid device binding')
    d=P['device']
    return '\\\\?\\usb#vid_'+d['vid']+'&pid_'+d['pid']+'#'+serial+'#{'+d['interface']+'}'
