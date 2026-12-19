"""First-run setup: where photos are saved, and which camera to use. Opens no camera: Windows' own device list gives the serial."""
import json,os,re,subprocess,sys,uuid
from pathlib import Path
SERIAL='[A-Za-z0-9_-]{4,48}'
USAGE='Use setup, or setup --status, --photos FOLDER, --photos default, --pair (options can be combined).'

def photo_folder(home):
    """(folder, was it chosen?) The same order as the helper's photos_root()."""
    for f in (home/'photos-folder.txt',Path(__file__).resolve().parent/'photos-folder.txt'):
        name=f.read_text(encoding='utf-8-sig').strip() if f.is_file() else ''
        if name:return Path(os.path.expandvars(name)),True
    return Path.home()/'Pictures'/'om-usb',False

def choose(home,text):
    """Check the folder can be written to, then remember it."""
    text=text.strip().strip('"')
    folder=Path.home()/'Pictures'/'om-usb' if text.lower()=='default' else Path(os.path.expandvars(os.path.expanduser(text)))
    if not folder.is_absolute():raise ValueError('Give the full folder path, for example D:\\Photos\\E-P7.')
    try:
        folder.mkdir(parents=True,exist_ok=True)
        probe=folder/('om-usb-test-'+uuid.uuid4().hex);probe.write_bytes(b'');probe.unlink()
    except OSError as e:raise ValueError('Cannot save to %s (%s). Nothing changed.'%(folder,e.strerror or e))
    home.mkdir(parents=True,exist_ok=True)
    (home/'photos-folder.txt').write_text(str(folder)+'\n',encoding='utf-8')
    return folder

def serials(device):
    """Serials of the matching cameras Windows can see now. A device without a real serial is left out."""
    ask="Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -like 'USB\\VID_%s&PID_%s\\*' } | ForEach-Object { $_.InstanceId }"%(device['vid'].upper(),device['pid'].upper())
    out=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',ask],capture_output=True,text=True,timeout=60,stdin=subprocess.DEVNULL).stdout
    return sorted({l.strip().split('\\')[-1] for l in out.splitlines() if re.fullmatch(SERIAL,l.strip().split('\\')[-1])})

def pair(home,device):
    if (home/'device.txt').is_file():return 'Already paired with a camera.'
    found=serials(device)
    if not found:raise ValueError('No camera found. Plug it in, switch it on, choose MTP on its screen, then run setup again.')
    if len(found)>1:raise ValueError('More than one matching camera is connected. Unplug the others, then run setup again.')
    home.mkdir(parents=True,exist_ok=True)
    with (home/'device.txt').open('x',encoding='ascii') as f:f.write(found[0])
    return 'Paired with the connected camera. Its serial stays on this PC.'

def status(home,notes):
    folder,chosen=photo_folder(home);paired=(home/'device.txt').is_file();todo=[]
    if not chosen:todo.append('python -B PC/run.py setup --photos FOLDER   (ask the person where they want photos saved; "default" = %s)'%folder)
    if not paired:todo.append('python -B PC/run.py setup --pair   (camera plugged in, on, and set to MTP)')
    return dict(photos_folder=str(folder),photos_folder_chosen=chosen,paired=paired,detailed_notes=notes,next=todo)

def main(argv,home,device,notes,ask=input,interactive=None):
    interactive=sys.stdin is not None and sys.stdin.isatty() if interactive is None else interactive
    args=list(argv)
    if not args and interactive:
        folder,chosen=photo_folder(home)
        print('Where should photos be saved? Each day gets its own folder inside it.')
        answer=ask('Press Enter for %s, or type another folder: '%folder).strip()
        print('Photos will be saved in %s'%choose(home,answer or str(folder)))
        if (home/'device.txt').is_file():print('Already paired with a camera.')
        elif ask('Is the camera plugged in, on, and set to MTP? Pair it now? [Y/n] ').strip().lower() in ('','y','yes'):print(pair(home,device))
        else:print('Run setup again when the camera is connected.')
        return 0
    if '--photos' in args:
        i=args.index('--photos')
        if i+1>=len(args):raise ValueError(USAGE)
        print('Photos will be saved in %s'%choose(home,args[i+1]));del args[i:i+2]
    if '--pair' in args:args.remove('--pair');print(pair(home,device))
    if args not in ([],['--status']):raise ValueError(USAGE)
    print(json.dumps(status(home,notes)))      # always the last line: where things stand and what is left to do
    return 0
