"""Local launcher for protocol v2. No device is opened by check, mock, demo, bind or session-table."""
import sys,hashlib,json,os,re,subprocess,struct
from pathlib import Path
sys.dont_write_bytecode=True
BASE=Path(__file__).resolve().parent
def require(condition,why):
    if not condition:raise ValueError(why)
def verify(root):
    meta=json.loads((root/'manifest.json').read_text(encoding='utf-8'))
    for k,d in meta['files'].items():
        f=root/k
        require(f.resolve().is_relative_to(root) if hasattr(f,'is_relative_to') else root in f.resolve().parents,'outside body')
        require(hashlib.sha256(f.read_bytes()).hexdigest()==d,'File changed or damaged. '+k)
    p=json.loads((root/'profile.json').read_text(encoding='utf-8'))
    ver=json.loads((root/'firmware-versions.json').read_text(encoding='utf-8'))
    require(p['protocol']==2 and ver.get('protocol')==2 and p['id']==root.name,'protocol version mismatch')
    require(isinstance(ver.get('firmware_hashes'),dict) and
            all(h=='' or bool(re.fullmatch('[a-f0-9]{64}',str(h))) for h in ver['firmware_hashes'].values()),
            'invalid firmware hash entry in firmware-versions.json')
    require(sorted(p['wire_order'])==list(range(len(p['layout']))),'bad wire layout')
    for key in ['helper','bridge','twin']:
        require(p['entrypoints'][key] in meta['files'],'Missing pinned entry point')
    return p
def main(argv):
    require(sys.platform=='win32' and struct.calcsize('P')==8 and sys.version_info>=(3,8),'Use Windows x64 and Python 3.8 or later')
    installed=sorted(f.parent.name for f in (BASE/'bodies').glob('*/manifest.json'))
    body=os.getenv('USB_BODY') or 'ep7-11'
    require(body in installed,'No body folder called %s. USB_BODY can be: %s.'%(body,', '.join(installed)))
    require(re.fullmatch('[a-z0-9-]+',body),'invalid body name')
    root=BASE/'bodies'/body
    p=verify(root)
    home=Path(os.environ['LOCALAPPDATA'])/'CameraUSB'/body/p['release']
    entry=p['entrypoints']
    helper,exe,twin=(root/entry[k] for k in ('helper','bridge','twin'))
    cmd=argv.pop(0) if argv else 'check'
    print('om-usb',p['body'],p['firmware'],p['release'],'protocol',p['protocol'],flush=True)
    if cmd=='bind':
        require(len(argv)==1 and re.fullmatch('[A-Za-z0-9_-]{4,48}',argv[0]),'Use bind SERIAL with the USB serial for this body only.')
        home.mkdir(parents=True,exist_ok=True)
        with (home/'device.txt').open('x',encoding='ascii') as f:f.write(argv[0])
        print('Bound locally. No connection attempted.')
        return 0
    if cmd=='setup':
        import first_run
        sys.path.insert(0,str(root/'pc'))
        import notes
        return first_run.main(argv,home,p['device'],notes.on())
    if cmd=='notes':
        require(argv in ([],['on'],['off']),'Use notes, notes on or notes off.')
        sys.path.insert(0,str(root/'pc'))
        import notes
        on=notes.switch(argv==['on']) if argv else notes.on()
        print('Detailed notes are '+('ON. Every picture and screen read is saved, over 100 MB a minute. Pictures: %s'%(notes.FILE.parent/'twin'/'mirror-osd') if on else 'OFF. Commands, status and errors are saved.'))
        return 0
    import PIL,numpy
    from PIL import features
    require(features.check('jpg'),'Pillow needs JPEG support')
    def invoke(args,env=None):
        return subprocess.call([sys.executable,'-B',*map(str,args)],cwd=root,env=env)
    built=exe.stat().st_size>1000        # new_body.py leaves a short text file until the bridge is built
    if cmd=='check':
        sys.path.insert(0,str(root/'pc'))
        import buttons
        rows,danger=buttons.CUSTOM
        for page,ids in rows.items():
            for i in ids:print('custom-menus.json: page %d row %d can %s from the PC.'%(page,i,'be passed but not opened' if i in danger else 'be opened'))
        from native_profile import header
        raw=(root/'profile.json').read_bytes()
        require(header(raw).splitlines()==(root/'pc/profile.h').read_text().splitlines(),'Rebuild profile.h')
        if built:require(subprocess.check_output([str(exe),'--profile'],text=True,timeout=10).strip()==hashlib.sha256(raw).hexdigest(),'Native profile mismatch')
        require(invoke([BASE/'probe.py',root])==0,'Profile probe failed')
        print('Python',sys.version.split()[0],'Pillow',PIL.__version__,'NumPy',numpy.__version__,flush=True)
        for check in ['--offline','--selftest'] if built else []:
            result=subprocess.run([str(exe),check],capture_output=True,text=True,timeout=35)
            require(result.returncode==0,'WPD self-test failed')
            if check=='--selftest':
                banned={0x100b:'DeleteObject',0x100c:'SendObjectInfo',0x100d:'SendObject',
                        0x100f:'FormatStore',0x9804:'SetObjectPropValue'}
                banned.update({code:'firmware service' for code in range(0x9117,0x9126)})
                lines=set(result.stdout.splitlines())
                require(all('pass refused %04lx %s, nothing sent' % (code,name) in lines
                            for code,name in banned.items()),'Missing native refusal evidence')
                require('pass all 65536 base opcodes checked in both phases' in lines and
                        'pass allowlist has 7 entries and the self-test sent nothing' in lines,
                        'Incomplete native allowlist check')
                print('Bridge refused 5 file/property operations and 15 firmware service codes. Nothing sent.',flush=True)
            print(result.stdout.strip().splitlines()[-1],flush=True)
        require(invoke([twin,'status','--fast'])==0,'mock status failed')
        require(invoke([twin,'run',entry['sample'],'--fast'])==0,'mock run failed')
        print('Offline check passed. No camera, firmware or card was accessed.' if built else
              'Simulator check passed. The camera bridge is not built yet, so this body cannot use a camera (docs/PORTING.md, stage 2).')
        return 0
    if cmd=='mock' and argv and argv[0] in ('run','check'):      # your own files are found from your folder, bundled ones by name
        if len(argv)>1 and Path(argv[1]).is_file():argv[1]=str(Path(argv[1]).resolve())
        if '--out' in argv[:-1]:argv[argv.index('--out')+1]=os.path.abspath(argv[argv.index('--out')+1])
    if cmd=='mock':return invoke([twin,'serve','--open'] if not argv else [twin,*argv]) if not any(a.split('=')[0]=='--camera' for a in argv) else 2
    if cmd=='demo':return invoke([twin,'run',entry['sample'],'--fast'])
    require(cmd in ('twin','runner','helper','session-table'),'Use setup, check, demo, mock, bind, notes, twin, runner, helper or session-table.')
    if cmd=='session-table':
        require(len(argv)==1,'Use session-table RUN_FOLDER.')
        return invoke([helper,'session-table',Path(argv[0]).resolve()])
    if cmd=='helper' and argv and argv[0]=='session-table':
        require(len(argv)==2,'Use helper session-table RUN_FOLDER.')
        return invoke([helper,'session-table',Path(argv[1]).resolve()])
    if cmd=='helper' and argv:
        words=' '.join(argv).upper().split()
        if words[:1]==['MODE'] or (len(words)>1 and words[0] in ('KEY','DOWN','UP') and words[1] in ('PLAY','PLAYBACK','135','0X87')):
            if words[0]=='MODE':
                print('REFUSED PC mode changes are off in this version. Turn the mode dial on the camera after handing back. Nothing sent.')
            else:
                print('REFUSED USB PLAY is disabled. Nothing sent.')
            return 1
    require((home/'device.txt').is_file(),'No camera is paired yet. Run: python -B PC/run.py setup')
    try:built=subprocess.run([str(exe),'--profile'],capture_output=True,text=True,timeout=10).stdout.strip()
    except OSError:built=''
    require(built==hashlib.sha256((root/'profile.json').read_bytes()).hexdigest(),'The camera bridge was not built for this profile. See docs/PORTING.md, stage 2.')
    sys.path.insert(0,str(root))
    from body import identity
    env=dict(os.environ,CAMERA_USB_ID=identity(),OM_USB_LAUNCHER='U5-pc')
    if cmd=='twin':
        if argv==['--pc-fast']:argv=['--display','pc','--fps','auto']
        require(len(argv)%2==0 and all(k in ('--display','--fps') for k in argv[::2])
                and len(set(argv[::2]))==len(argv)//2,'Use twin [--display both|pc] [--fps auto|15|30]')
        return invoke([twin,'serve','--open','--camera',*argv],env)
    if cmd=='helper' and '--pc-fast' in argv:
        require(argv[0] in ('frame','stream'),'--pc-fast is only for live view')
        argv[argv.index('--pc-fast')]='--fast'
    if cmd=='runner':
        script,rest=argv[:1],argv[1:];extra=[]
        while rest:
            if rest[0]=='--no-learn':extra.append(rest.pop(0))
            elif rest[0]=='--repeat' and len(rest)>1 and rest[1].isdigit() and 1<=int(rest[1])<=1000:extra+=[rest.pop(0),rest.pop(0)]
            else:script=[];break
        require(script and not script[0].startswith('-'),'Use runner SCRIPT [--repeat N] [--no-learn]')
        return invoke([twin,'run',Path(script[0]).resolve() if Path(script[0]).is_file() else script[0],'--camera',*extra],env)
    require(argv and not argv[0].startswith('-'),'Supply a helper command.')
    return invoke([helper,*argv],env)
if __name__=='__main__':
    try:sys.exit(main(sys.argv[1:]))
    except (OSError,ValueError,ImportError,KeyError,subprocess.SubprocessError) as e:sys.exit('STOP. '+str(e))
