"""Drive om-usb from a script or an AI through the app's local web interface. Works the same on the simulator and on a real camera.

Start one of these first and leave it running:
  python -B PC/run.py mock serve --port 8790     the simulator
  python -B PC/run.py twin                       the real camera (port 8790)
Then:
  python -B automation/client.py state                       short status as JSON
  python -B automation/client.py cmd connect                 one command; its reply as JSON
  python -B automation/client.py cmd key MENU
  python -B automation/client.py run menu_walk.ep7 --repeat 3   run a script and wait for the result
  python -B automation/client.py frame now.jpg               save the picture on screen now
  python -B automation/client.py wait screen=0108 --seconds 20  wait for a screen
On a real camera, cmd and run also need --camera. Without it they are refused and nothing is sent.
Exit 0 = worked, 1 = refused or failed, 2 = nothing is running at that address. Add --url http://127.0.0.1:PORT for another port.
"""
import argparse,json,sys,time,urllib.error,urllib.request
from pathlib import Path

class Client:
    """camera=True allows commands on a real camera. Without it, cmd and run work on the simulator only."""
    def __init__(self,url='http://127.0.0.1:8790',timeout=180,camera=False):self.url,self.timeout,self.camera=url.rstrip('/'),timeout,camera
    def _call(self,path,data=None):
        q=urllib.request.Request(self.url+path,None if data is None else json.dumps(data).encode(),{'X-Twin':'1','Content-Type':'application/json'})
        with urllib.request.urlopen(q,timeout=self.timeout) as r:return r.read()
    def full_state(self):return json.loads(self._call('/api/state'))
    def state(self):
        """The parts a test needs. 'simulated' tells you whether this is the mock camera."""
        s=self.full_state();st=s.get('status') or {};r=s.get('last_refusal')
        c=(s.get('cursor') or st.get('cursor') or 0) if s.get('screen')==0x1102 else 0      # the newest position, not the last status's
        return dict(simulated=s['info'].get('kind')=='mock',connected=s['connected'],screen=s.get('screen') and '%04X'%s['screen'],screen_label=s.get('screen_label'),
                    menu_page=s.get('page'),cursor=dict(page=c&255,level=c>>8&255,item=c>>16) if isinstance(c,int) and c else None,row_label=s.get('menu_label'),saving=s['saving'],new_photos=s['new_photos'],busy=s['busy'],keys_down=s['keys_down'],fault=st.get('fault'),
                    stopped=st.get('stopped'),last_refusal=r and dict(reason=r.get('reason'),seconds_ago=round(time.time()-r['time'])),run=s.get('run'))
    def _blocked(self):
        if self.camera or self.state()['simulated']:return None
        return 'This is a real camera. If the user told you to use it, add --camera (or Client(camera=True)). Nothing was sent.'
    def cmd(self,name,*args):
        """One command: connect, status, key, dial, get, set, shoot, get_photos, handback, recover ... ok=False comes with a reason."""
        why=self._blocked()
        if why:return dict(cmd=name,args=list(args),ok=False,refused=True,sent=False,reason=why)
        name=name.replace('-','_')      # get-photos is the helper's spelling, get_photos the app's: both work here
        try:r=json.loads(self._call('/api/cmd',dict(cmd=name,args=list(args))))['reply']
        except urllib.error.HTTPError as e:
            if e.code!=400:raise
            return dict(cmd=name,args=list(args),ok=False,refused=True,sent=False,reason=json.loads(e.read())['reason'])
        return {k:r.get(k) for k in ('cmd','args','ok','refused','lost','sent','reason','text','value','screen_label','ms')}
    def frame(self,path):Path(path).write_bytes(self._call('/api/frame.jpg'));return str(Path(path).resolve())
    def wait(self,test,seconds=20):
        end=time.time()+seconds
        while True:
            s=self.state()
            if test(s):return s
            if time.time()>end:raise TimeoutError('Not reached in %g s. Last state: %s'%(seconds,json.dumps(s)))
            time.sleep(.25)
    def run(self,script,repeat=1,seconds=600):
        """Run a script from the app's list and wait for it to end."""
        why=self._blocked()
        if why:return dict(ok=False,reason=why)
        r=json.loads(self._call('/api/run',dict(script=script,repeat=repeat)))
        if not r.get('ok'):return dict(ok=False,reason=r.get('reason') or r.get('error') or 'not started')
        time.sleep(.3);end=self.wait(lambda s:(s['run'] or {}).get('state')=='end',seconds)['run']
        return dict(ok=end['passed']==end['repeat'] and not end['stopped'],**{k:end[k] for k in ('script','target','repeat','ran','passed','tally','stopped','notes','folder')})

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter);p.add_argument('--url',default='http://127.0.0.1:8790')
    p.add_argument('--camera',action='store_true',help='allow commands on a real camera')
    s=p.add_subparsers(dest='what');s.required=True;s.add_parser('state')
    c=s.add_parser('cmd');c.add_argument('name');c.add_argument('args',nargs='*')
    r=s.add_parser('run');r.add_argument('script');r.add_argument('--repeat',type=int,default=1);s.add_parser('frame').add_argument('file')
    w=s.add_parser('wait');w.add_argument('test');w.add_argument('--seconds',type=float,default=20)
    argv=list(sys.argv[1:] if argv is None else argv)
    if '--url' in argv[1:]:i=argv.index('--url');argv=argv[i:i+2]+argv[:i]+argv[i+2:]
    if '--camera' in argv:argv=['--camera']+[x for x in argv if x!='--camera']
    a=p.parse_args(argv);k=Client(a.url,camera=a.camera)
    try:
        if a.what=='state':out=k.state()
        elif a.what=='cmd':out=k.cmd(a.name,*a.args)
        elif a.what=='run':out=k.run(a.script,a.repeat)
        elif a.what=='frame':out=dict(ok=True,file=k.frame(a.file))
        else:
            key,_,value=a.test.partition('=');out=k.wait(lambda s:str(s.get(key)).lower()==value.lower(),a.seconds)
    except urllib.error.HTTPError as e:out=dict(ok=False,reason='%d %s'%(e.code,e.read().decode('utf-8','replace')[:300]))
    except urllib.error.URLError as e:print(json.dumps(dict(ok=False,reason='Nothing answers at %s. Start the simulator or the app first.'%a.url)));return 2
    except TimeoutError as e:out=dict(ok=False,reason=str(e))
    print(json.dumps(out));return 0 if out.get('ok',True) else 1
if __name__=='__main__':sys.exit(main())
