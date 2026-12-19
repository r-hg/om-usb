"""Start support for another camera. Copies the E-P7 adapter to a new folder that can run the simulator but cannot talk to a camera yet.

  python -B PC/new_body.py create ID --name "OM SYSTEM OM-3" --firmware 1.1 --vid 33a2 [--pid 012f] [--marker 0x6101]
  python -B PC/new_body.py status ID        what is still the E-P7's own data, as JSON
  python -B PC/new_body.py seal ID          after editing: refresh profile.h and the file hashes

ID is lowercase letters, digits and dashes, for example om3-11. MARKER is the number your camera firmware will report. It reserves six
in a row (MARKER to MARKER+5); your firmware uses the last one. Pick a range outside 0x5500-0x55FF.
"""
import argparse,hashlib,json,re,shutil,sys
from pathlib import Path
BASE=Path(__file__).resolve().parent;SRC=BASE/'bodies/ep7-11';sha=lambda x:hashlib.sha256(x).hexdigest()
# What a port must replace, in the order the porting guide uses: (stage, what, where it lives, how to tell).
PROFILE=((2,'USB identity','device'),(3,'button codes','keys'),(3,'screen numbers','screens'),(3,'screens where nothing may be pressed','blocked_screen_ids'),
         (3,'shooting, MTP and menu screen numbers',('shooting','mtp','menu','playback','panels','dials')),(4,'exposure values','exposure'),(4,'setting numbers','sids'),
         (4,'photo folder on the card','photo_folder'),(5,'menu tabs and pages',('tabs','pages')),(5,'screen memory layout','osd'),(6,'live view size and rates','lv'))
FILES=((3,'pc/buttons.py','which menu rows are safe to press (ROWS, RISK, POPUPS, SAFE, PLAY)'),(4,'twin/twin_common.py','exposure table, key names and screen names shown in the app'),
       (4,'pc/ep7live1.py','exposure table (EXPOSURE) and reply decoding'),(5,'menus/menu-map.json','menu page and row names'),(5,'menus/danger-list.json','menu rows the PC must never open'),
       (5,'pc/ep7twin.py','screen layers and palettes'),(1,'twin/mockcam.py','the simulated camera'))

OURS=range(0x5535,0x553B)        # the E-P7's own six
def renumber(text,marker):
    for k,n in enumerate(OURS):
        for old,new in (('0x%04X'%n,'0x%04X'%(marker+k)),('0x%04x'%n,'0x%04x'%(marker+k)),('%d'%n,'%d'%(marker+k))):text=re.sub(r'\b'+old+r'(?![0-9a-zA-Z]|0000)',new,text)
        text=text.replace('0x%04X0000'%n,'0x%04X0000'%(marker+k))
    return text

def write(path,text):
    with open(str(path),'w',encoding='utf-8',newline='\n') as f:f.write(text)

def seal(root):
    sys.path.insert(0,str(BASE))
    from native_profile import header
    raw=(root/'profile.json').read_bytes();write(root/'pc/profile.h',header(raw))
    body=(root/'body.py').read_text('utf-8');new,n=re.subn(r"!='[a-f0-9]{64}'","!='%s'"%sha(raw),body)
    if n!=1:raise ValueError('body.py no longer has its one profile check')
    write(root/'body.py',new)
    meta=json.loads((root/'manifest.json').read_text('utf-8'))
    meta['files']={f.relative_to(root).as_posix():sha(f.read_bytes()) for f in sorted(root.rglob('*'))
                   if f.is_file() and f.name!='manifest.json' and '__pycache__' not in f.parts and f.suffix!='.obj'}
    write(root/'manifest.json',json.dumps(meta,indent=1)+'\n')
    return len(meta['files'])

def create(a):
    root=BASE/'bodies'/a.id;marker=int(a.marker,0)
    if not re.fullmatch('[a-z0-9][a-z0-9-]{2,30}',a.id) or root.exists():raise ValueError('Use a new ID such as om3-11.')
    if not all(re.fullmatch('[a-f0-9]{4}',x) for x in (a.vid,a.pid)):raise ValueError('--vid and --pid are four lowercase hex digits each.')
    if not 0x2000<=marker<=0xFFF0 or 0x54F0<=marker<=0x55FF:raise ValueError('Pick a marker from 0x2000 to 0xFFF0, outside 0x5500-0x55FF.')
    shutil.copytree(str(SRC),str(root),ignore=shutil.ignore_patterns('__pycache__','*.obj','live1-wpd.exe'))
    (root/'pc/live1-wpd.exe').write_bytes(b'The camera bridge for this body has not been built. See docs/PORTING.md, stage 2.\n')
    p=json.loads((root/'profile.json').read_text('utf-8'))
    p.update(id=a.id,body=a.name,firmware=a.firmware,marker=marker);p['device'].update(vid=a.vid,pid=a.pid)
    write(root/'profile.json',json.dumps(p,indent=1)+'\n')
    v=json.loads((root/'firmware-versions.json').read_text('utf-8'))
    v.update(markers={'0x%04X'%(int(k,0)-OURS[0]+marker):x for k,x in v['markers'].items()})
    write(root/'firmware-versions.json',json.dumps(v,indent=2)+'\n')
    for f in sorted(root.rglob('*.py')):
        t=f.read_text('utf-8');n=renumber(t.replace("'ep7-11'","'%s'"%a.id),marker)
        if n!=t:write(f,n)
    print(seal(root),'files in',root)
    print('Try it: set USB_BODY=%s, then python -B PC/run.py mock run menu_walk.ep7 --fast'%a.id)
    status(a)

def status(a):
    root=BASE/'bodies'/a.id
    if a.id=='ep7-11' or not (root/'profile.json').is_file():raise ValueError('No such new body.')
    old,new=(json.loads((x/'profile.json').read_text('utf-8')) for x in (SRC,root));todo=[]
    for stage,what,keys in PROFILE:
        keys=(keys,) if isinstance(keys,str) else keys;same=[k for k in keys if old[k]==new[k]]
        if same:todo.append(dict(stage=stage,what=what,where='profile.json: '+', '.join(same)))
    for stage,f,what in FILES:
        x=renumber((SRC/f).read_text('utf-8').replace("'ep7-11'","'%s'"%a.id),new['marker'])
        if x==(root/f).read_text('utf-8'):todo.append(dict(stage=stage,what=what,where=f))
    if len((root/'pc/live1-wpd.exe').read_bytes())<1000:todo.append(dict(stage=2,what='build the camera bridge',where='pc/rebuild.cmd'))
    print(json.dumps(dict(body=a.id,marker='0x%04X'%new['marker'],still_the_ep7s=sorted(todo,key=lambda t:t['stage']))))

def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter);sub=cli.add_subparsers(dest='cmd');sub.required=True
    c=sub.add_parser('create');c.add_argument('id')
    for k,v in (('--name',None),('--firmware',None),('--vid',None),('--pid','012f'),('--marker','0x6101')):c.add_argument(k,default=v,required=v is None)
    sub.add_parser('status').add_argument('id');sub.add_parser('seal').add_argument('id')
    a=cli.parse_args(argv)
    if a.cmd=='seal':
        root=BASE/'bodies'/a.id
        if a.id=='ep7-11' or not (root/'profile.json').is_file():raise ValueError('No such new body.')
        print(seal(root),'files sealed')
    else:globals()[a.cmd](a)
    return 0
if __name__=='__main__':
    sys.dont_write_bytecode=True
    try:sys.exit(main())
    except (OSError,ValueError) as e:sys.exit('STOP. '+str(e))
