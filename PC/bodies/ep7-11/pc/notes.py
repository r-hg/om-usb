"""Detailed notes: are live view pictures and screen reads kept on disk? Off unless detailed-notes.txt says on.

Off: raw.log holds every command, status and error; a picture or screen layer is one line with its size and SHA-256.
On: raw.log holds every byte (over 100 MB a minute) and the pictures stay in the run folders. For debugging only.
The helper and the app read the file at most once a second, so the switch works in the middle of a session."""
import hashlib,os,time
from pathlib import Path
FILE=Path(os.environ['LOCALAPPDATA'])/'CameraUSB'/'ep7-11'/'U5'/'detailed-notes.txt'
LIMIT=4096          # characters: status, settings, palettes and focus boxes are shorter and always kept whole
_state=[0.0,False]
def on():
 if time.monotonic()>=_state[0]:
  try:_state[1]=FILE.read_text(encoding='utf-8-sig').strip().lower()=='on'
  except (OSError,ValueError):_state[1]=False
  _state[0]=time.monotonic()+1
 return _state[1]
def switch(value):
 FILE.parent.mkdir(parents=True,exist_ok=True)
 FILE.write_text('on\n' if value else 'off\n',encoding='utf-8');_state[0]=0.0
 return on()
def line(part):
 """One reply line as raw.log keeps it."""
 if len(part)<=LIMIT or not part.startswith(b'PIX ') or on():return part
 try:data=bytes.fromhex(part[4:].decode('ascii'))
 except ValueError:return part
 return part[:68]+b' ... %d bytes, sha256 %s (detailed notes are off)\n'%(len(data),hashlib.sha256(data).hexdigest().encode())
