"""Can a changed firmware run code that the camera hasn't loaded yet? Files only: no camera, no disassembler.

  python -B checks/load_order.py show  OFFICIAL            the sections, the order they load in, and the "loaded" word
  python -B checks/load_order.py check BUILD OFFICIAL      look for jumps into a section that loads later

OFFICIAL  the maker's download, or its decoded main program
BUILD     your package, or your changed main program

The camera copies its program into memory one section after another while it is already running. Code in an early section that jumps into a
later one lands on whatever was in memory if it runs during start-up, and the camera restarts every time it is switched on. An emulator
normally has the whole program in memory, so it doesn't show this.

`check` starts at every place where the build differs from the official program and follows your code from there. A jump, call or address in a
later section is fine after a test of the camera's own "loaded" word. Anything else is printed and the result is 1. Each line is a question,
not a verdict: the code may only ever run later. Add a test, or work out when it runs. --good BUILD leaves out everything that build does too:
use it with a build that has started cleanly on the camera several times. om-usb's own places are settled in load-order-reviewed.json.

It doesn't follow the maker's own routines, or addresses worked out while the camera runs. 0 = nothing to look at, 1 = something to look at,
2 = the tool could not do its job. A clean result is not a camera test.
"""
import argparse,bisect,json,re,struct,sys
from pathlib import Path
import find_anchors as f

HERE=Path(__file__).resolve().parent
BASES=(0x60020020,0x60021020,0x60022020,0x60020000,0x60021000)
UNCACHED=0x40000000                                     # the same memory is also visible 0x40000000 higher
class Stop(ValueError):pass
def need(ok,why):
    if not ok:raise Stop(why)

class Layout:
    """Where the sections are, and which others are certain to be loaded before each one. Read from the official program itself."""
    def __init__(self,m,base=None):
        self.m=m;found=[]
        for at,calls in self.loaders(m):
            for b in ([base] if base else BASES):
                got=self.read(m,at,len(calls),b)
                if got:found.append((b,at,calls)+got)
        need(len(found)==1,'The start-up loader was %s in this program. Read it by hand: see docs/PORTING.md'%('not found' if not found else 'found %d times'%len(found)))
        self.base,at,calls,starts,ends,packed,self.word=found[0];self.loader=self.base+at;self.early=self.others(at)
        self.before=self.sequence(calls);every=range(1,len(starts)+1)
        for n in self.early:
            for k in every:self.before[k]&=~(1<<n)
            self.before[n]=0
        order=sorted(every,key=lambda n:(bin(self.before[n]).count('1') if n not in self.early else n-1,n))
        self.parts=[(0,self.base,min(starts),False)]+[(n,starts[n-1],ends[n-1],packed[n-1]) for n in order]
    @staticmethod
    def loaders(m):
        """A routine that is called once each with 1, 2, 3 ... up to the number of sections, all from one place."""
        calls={}
        for x in re.finditer(rb'\x80([\x01-\x10])(?=\xcd(..)|\xdd(....))',m,re.S):
            at=x.end();to=at+(struct.unpack('<h',x.group(2))[0] if x.group(2) else struct.unpack('<i',x.group(3))[0])
            if 0<=to<len(m):calls.setdefault(to,[]).append((at,x.group(1)[0]))
        for to,c in calls.items():
            if len(c)>=6 and sorted(n for _,n in c)==list(range(1,len(c)+1)) and c[-1][0]-c[0][0]<0x2000:yield to,c
    @staticmethod
    def read(m,at,count,base):
        """(starts, ends, compressed, loaded word), or None when this routine isn't the loader."""
        body=m[at:at+0x100];inside=lambda v:base<v<=base+len(m);tables=[]
        for x in re.finditer(rb'\xfc[\xd0-\xdf](....)',body,re.S):
            o=struct.unpack('<I',x.group(1))[0]-base
            if not 0<=o<=len(m)-12*count:continue
            r=[struct.unpack_from('<III',m,o+12*i) for i in range(count)]                # address in memory, place in the flash, address again or 1 = compressed
            if all(inside(a) and z in(0,1,a) for a,_,z in r) and len({(a-s)&0xffffffff for a,s,_ in r})==1 and len({a for a,_,_ in r})==count and r not in tables:tables.append(r)
        if len(tables)!=1:return None
        starts=[r[0] for r in tables[0]];packed=[r[2]==1 for r in tables[0]];line=sorted(starts);ends=None
        for x in re.finditer(rb'\xcd(..)',body,re.S):                                   # one of its calls asks where the section ends
            o=at+x.start()+struct.unpack('<h',x.group(1))[0]
            if not 0<=o<len(m):continue
            got=[]
            for x in re.finditer(rb'\xfc[\xcc-\xcf](....)',m[o:o+0x80],re.S):
                v,=struct.unpack('<I',x.group(1))
                if inside(v) and len(got)<count:got.append(v)
            got.sort()                                                                  # sections don't overlap, so the sorted lists belong together
            if len(got)==count and all(a<=e<=z for a,e,z in zip(line,got,line[1:]+[base+len(m)])):ends=[got[line.index(a)] for a in starts];break
        read={x.group(1) for x in re.finditer(rb'\xfc[\xa4-\xa7](....)',body,re.S)}
        word=next((x.group(1) for x in re.finditer(rb'\xfc[\x80-\x8f](....)',body,re.S) if x.group(1) in read),None)
        # the maker's own "wait until section n is loaded" must use the same word: read, and, loaded? else sleep 2 and look again
        if not ends or not word or not re.search(rb'\xfc[\xa4-\xa7]'+re.escape(word)+rb'\xf2.\xc9.\x80\x02\xdd',m,re.S):return None
        return starts,ends,packed,struct.unpack('<I',word)[0]
    def others(self,at):
        """Sections that a second routine can also load, at a time of its own (the E-M1X has one)."""
        out=set();w=struct.pack('<I',self.word);m=self.m
        for x in re.finditer(rb'\xfc[\x80-\x8f]'+re.escape(w),m,re.S):
            k=x.start()
            if at<=k<at+0x100 and b'\xdf' not in m[at+0x40:k]:continue
            got={y.group(1)[0] for y in re.finditer(rb'\x80([\x01-\x10])\xcd(..)',m[max(0,k-0x8000):k+0x8000],re.S) for to in [max(0,k-0x8000)+y.start()+2+struct.unpack('<h',y.group(2))[0]] if k-0x100<to<k and to!=at}
            need(got,'A second routine marks sections as loaded and this tool cannot tell which. Read it by hand: %08X'%(self.base+k));out|=got
        return out
    def sequence(self,calls):
        """{section: bits of the sections certain to be loaded before it}. Two tasks load sections and wait for each other through a word of
        "done" bits, so the order of the calls in the program is not the order in time."""
        m=self.m;lo,hi=calls[0][0],calls[-1][0]+0x20;mark={};events=[(at,'load',n) for at,n in calls]
        def bits(letters,tail):
            body=rb'\xfc[\xa4-\xa7](....)(?:\xf8['+letters+rb'](.)|\xfa['+letters+rb'](..)|\xfc['+letters+rb'](....))'+tail
            for x in re.finditer(body,m[lo:hi],re.S):yield lo+x.start(),x.group(1),int.from_bytes(next(g for g in x.groups()[1:4] if g),'little'),x
        for at,n in calls:
            after=[(w,v) for k,w,v,x in bits(b'\xe4-\xe7',rb'\xfc[\x80-\x8f](....)') if at<k<=at+7 and w==x.group(5)]
            need(len(after)==1,'What the camera does after loading section %d is not understood'%n);mark[n]=after[0]
        words={w for w,_ in mark.values()};need(len(words)==1 and len({v for _,v in mark.values()})==len(mark),'The "done" bits are not understood')
        events+=[(k,'wait',v) for k,w,v,_ in bits(b'\xec-\xef',rb'\xc9.\x80\x02\xdd') if w in words]
        done={v:n for n,(_,v) in mark.items()};before={n:0 for n in mark};steps={};waits=[];last=None
        for _,what,v in sorted(events):                                                  # a wait guards the next load
            if what=='wait':waits.append(v);continue
            steps[v]=(last if last is not None and v>last else None,[done[w] for w in waits if w in done]);last=v;waits=[]
        for _ in mark:
            for n,(prev,w) in steps.items():
                for k in w+([prev] if prev else []):before[n]|=before[k]|1<<k
        need(all(not before[n]>>n&1 for n in before),'The sections wait for each other in a circle, so the order was not understood');return before
    def near(self,a):return a-UNCACHED if 0xa0000000<=a<0xb0000000 else a
    def section(self,a):
        a=self.near(a);return next((n for n,lo,hi,_ in self.parts if lo<=a<hi),None)
    def with_section(self,n):
        """Everything in memory once section n is."""
        return 1|1<<n|(self.before[n] if n else 0)

class Check:
    def __init__(self,new,stock,base=None):
        need(len(new)==len(stock),'The two programs have different lengths')
        self.L=Layout(stock,base);self.new,self.old,self.base=new,stock,self.L.base;self.runs=[];step=4096
        for o in range(0,len(new),step):
            if new[o:o+step]==stock[o:o+step]:continue
            for k in range(o,min(o+step,len(new))):
                if new[k]!=stock[k]:
                    if self.runs and k-self.runs[-1][1]<=8:self.runs[-1][1]=k+1
                    else:self.runs.append([k,k+1])
        self.runs=[(a+self.base,b+self.base) for a,b in self.runs];self.reached={};self.lows=[a for a,_ in self.runs];self.data=[]
    def num(self,kind,a,m=None):return struct.unpack_from('<'+kind,m or self.new,a-self.base)[0]
    def size(self,a,m=None):
        m=m or self.new;k=a-self.base
        return None if not 0<=k<len(m)-8 or m[k]==0xff else f.size(m,k)
    def changed(self,a,n=1):
        k=a-self.base;return self.new[k:k+n]!=self.old[k:k+n]
    def ours(self,a,ahead=2):
        """Is this in changed code, or just before some?"""
        i=bisect.bisect_right(self.lows,a+ahead)-1;return i>=0 and a<self.runs[i][1]
    def routine(self,a):
        """Does it read like code, all the way to a return or a jump? An address can also be a text, a picture or a table."""
        for _ in range(600):
            n=self.size(a)
            if n is None:return False
            op,op2=self.new[a-self.base],self.new[a-self.base+1]
            if op in(0xca,0xcc,0xdc,0xde,0xdf) or op==0xf0 and (op2 in(0xfc,0xfd) or op2&0xfc==0xf4):return True
            a+=n
        return False
    def boundary(self,a):
        """The instruction that address a belongs to in the official program: most ways of reading up to it agree on real code."""
        votes={}
        for s in range(a-48,a):
            at=s
            while at<=a:
                n=self.size(at,self.old)
                if n is None:break
                if at+n>a:votes[at]=votes.get(at,0)+1;break
                at+=n
        if not votes:return None
        best=max(votes,key=votes.get);return best if votes[best]*2>sum(votes.values()) and votes[best]>=8 else None
    def walk(self,start,loaded,own=False):
        """[(place, what, address)] our code can do from start, with these sections in memory (one bit each). own: past the edit in the
        maker's code and inside the code that was added. Added code is only reached that way, so it isn't looked at again by itself."""
        L,out,seen,todo=self.L,[],{},[(start,loaded,own)]
        words=(L.word,L.word-UNCACHED,L.word+UNCACHED)
        while todo:
            a,t,own=todo.pop();reg={};flag=None
            for _ in range(20000):
                if a in seen and seen[a]&t==seen[a]:break                               # been here with as little loaded
                seen[a]=t=seen.get(a,t)&t;n=self.size(a);mine=self.ours(a)
                if a!=start and not mine and not self.ours(a,64):break                  # back in the maker's code: every other change is looked at by itself
                if n is None:
                    if mine:out.append((a,'instruction not understood' if own else 'not code',a))
                    break
                if own:self.reached.update(dict.fromkeys(range(a,a+n),a))
                op,op2=self.new[a-self.base],self.new[a-self.base+1];keep={};test=None
                def reach(to,what,t):
                    s=L.section(to)
                    if s is None:
                        if mine and what in('jump','call','branch') and 0<=L.near(to)-self.base<len(self.new):out.append((a,what+' to a place that is never loaded',to))
                        return t
                    if not t>>s&1 and mine:out.append((a,what,to))
                    return t|L.with_section(s)                                          # reported once; what follows assumes it was there
                go=None
                if op in(0xcc,0xdc):go=(a+self.num('h' if op==0xcc else 'i',a+1),'jump',False)
                elif op in(0xcd,0xdd):go=(a+self.num('h' if op==0xcd else 'i',a+1),'call',True)
                elif op2==0xff and op in(0xfa,0xfc):go=(a+self.num('h' if op==0xfa else 'i',a+2),'call',True)
                if go:
                    t=reach(go[0],go[1],t)
                    if self.ours(go[0]):todo.append((go[0],t,own or mine))
                    if not go[2]:break
                elif op in(0xde,0xdf) or op==0xf0 and (op2 in(0xfc,0xfd) or op2&0xfc==0xf4):break       # returns, and jumps through a register
                elif 0xc0<=op<=0xca or op==0xf8 and 0xe8<=op2<=0xeb:
                    to=a+self.num('b',a+(2 if op==0xf8 else 1));taken=on=t
                    if flag and op in(0xc8,0xc9):                                       # taken when equal, taken when different
                        sure,equal=flag
                        if (op==0xc8)==equal:taken=t|sure
                        else:on=t|sure
                    taken=reach(to,'branch',taken);todo.append((to,taken,own))
                    if op==0xca:break
                    t=on
                elif op==0xfc:
                    v=self.num('I',a+2);r=op2&3;kind=op2&0xfc
                    if kind in(0xa4,0xa8,0xac) and v in words:keep={r:('word',{0xa4:32,0xa8:8,0xac:16}[kind])}
                    elif kind==0xe0 and reg.get(r,('',))[0]=='word':keep={r:('and',v&((1<<reg[r][1])-1))}
                    elif kind==0xec and reg.get(r,('',))[0]=='word':test=self.one(v,reg[r][1])
                    elif kind==0xc8 and reg.get(r,('',))[0]=='and' and reg[r][1]==v:test=self.all(v)
                    elif kind in(0xcc,0xdc):
                        t=reach(v,'address',t)
                        if mine and self.ours(L.near(v)) and self.routine(L.near(v)):todo.append((L.near(v),t,True))
                    elif 0x80<=op2<0xc0:t=reach(v,'data',t)
                elif op in(0xf8,0xfa):
                    r=op2&3;kind=op2&0xfc;v=self.new[a-self.base+2] if op==0xf8 else self.num('H',a+2)
                    if kind==0xe0 and reg.get(r,('',))[0]=='word':keep={r:('and',v&((1<<reg[r][1])-1))}
                    elif kind==0xec and reg.get(r,('',))[0]=='word':test=self.one(v,reg[r][1])
                    elif kind==0xc8 and op==0xfa and reg.get(r,('',))[0]=='and' and reg[r][1]==v<0x8000:test=self.all(v)
                elif 0xa0<=op<0xb0 and op&3==op>>2&3 and reg.get(op&3,('',))[0]=='and' and 0<self.num('b',a+1)==reg[op&3][1]:test=self.all(reg[op&3][1])
                reg,flag=keep,test;a+=n                                                 # a test counts only when nothing comes in between
            else:out.append((a,'too long to follow',a))
        return out
    def one(self,v,bits):
        """After `btst v`: "different" means loaded when v has one bit, that bit belongs to a section and the read covers it."""
        n=v.bit_length();return (self.L.with_section(n),False) if v and v&(v-1)==0 and n<len(self.L.parts) and n<=bits else None
    def all(self,v):
        """After `and v` and `cmp v`: "equal" means every section in v is loaded."""
        n=[i for i in range(1,len(self.L.parts)) if v>>(i-1)&1];sure=0
        for i in n:sure|=self.L.with_section(i)
        return (sure,True) if n and v<1<<(len(self.L.parts)-1) else None
    def entries(self):
        """(changed place, first instruction or address, came from a table)"""
        for lo,hi in self.runs:
            table=False
            for p in range(lo&~3 if not self.base&3 else lo,hi,4):
                v,w=self.num('I',p),self.num('I',p,self.old)
                if v!=w and max(v,w)<0x80000000 and self.L.section(v) is not None and self.L.section(w) is not None:yield p,v,True;table=True
            if table and hi-lo<=64:continue
            k=lo-self.base
            if self.L.section(lo) is None:yield lo,lo,False;continue
            if set(self.old[k:k+16])<={255} or set(self.old[k:k+16])=={0}:continue       # new code in blank space: only reached from elsewhere
            at=self.boundary(lo)
            if at is not None:yield lo,at,False
    def findings(self):
        out=[];seen=set();L=self.L;big=[r for r in self.runs if r[1]-r[0]>64];blocks=[]
        for lo,hi in self.runs:                                                          # an added block: changes close together, over 64 bytes in all
            if blocks and lo-blocks[-1][1]<256:blocks[-1][1]=hi;blocks[-1][2]+=hi-lo
            else:blocks.append([lo,hi,hi-lo])
        inside=lambda a:any(lo<=a<hi for lo,hi,n in blocks if n>64)
        for site,at,table in sorted(self.entries(),key=lambda e:inside(e[0])):            # the edits in the maker's code first, then our own blocks
            s=L.section(site)
            if site in self.reached and inside(site):continue                            # part of an added block, already followed from outside
            if not table:at=self.reached.get(site,at)                                    # where the new instruction starts, when we know it
            if s is None:
                k=site-self.base
                if set(self.old[k&~15:(k&~15)+32])<={255}:out.append(dict(site=site,section=None,at=site,what='new bytes in blank space that is never loaded',to=site,later=None))
                else:self.data.append(site)                                                    # between sections: starting values, which the camera copies by itself
                continue
            if next(p for p in L.parts if p[0]==s)[3]:out.append(dict(site=site,section=s,at=site,what='change in a compressed section, which this tool cannot read',to=site,later=None));continue
            loaded=L.with_section(s);got=[]
            if table:
                to=L.section(at)
                if not loaded>>to&1:got.append((site,'table entry',at))
                if self.ours(at) and self.routine(at):got+=self.walk(at,loaded|L.with_section(to),True)
            else:got=self.walk(at,loaded)
            if any(w=='not code' for _,w,_ in got):self.data.append(site)                # menu tables, texts, numbers
            for a,what,to in got:
                if what!='not code' and (site,a,what,to) not in seen:seen.add((site,a,what,to));out.append(dict(site=site,section=s,at=a,what=what,to=to,later=L.section(to) if what in('jump','call','branch','address','data','table entry') else None))
        loose=[(lo,hi) for lo,hi in big if not any(lo<=a<hi for a in self.reached) and set(self.old[lo-self.base:hi-self.base])-{255,0}]
        return out,loose

def program(path):
    m,_=f.decode_file(Path(path).read_bytes());need(len(m)>1<<20,'%s is not a firmware file or a decoded main program'%path);return m
def described(L):
    return dict(base='%08X'%L.base,loaded_word='%08X'%L.word,loader='%08X'%L.loader,also_loaded_elsewhere=sorted(L.early),order=[dict(section=n,start='%08X'%a,end='%08X'%b,loaded_when='always' if n==0 else 'bit %X'%(1<<(n-1)),compressed=z) for n,a,b,z in L.parts])
def settled(stock):
    """om-usb's own places on the E-P7, with the evidence."""
    d=json.loads((HERE/'load-order-reviewed.json').read_text('utf-8'));same=d['official_main_sha256']==f.b.sha(stock)
    return {(int(r['site'],16),int(at,16),int(to,16)) for r in d['reviewed'] for at,to in r['reaches']} if same else set()
def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter,allow_abbrev=False);sub=cli.add_subparsers(dest='cmd');sub.required=True
    for name,files in (('show',('official',)),('check',('build','official'))):
        s=sub.add_parser(name)
        for x in files:s.add_argument(x,type=Path)
        s.add_argument('--base',type=lambda v:int(v,16),help='load address, when the tool cannot tell');s.add_argument('--json',action='store_true',help='machine-readable')
        if name=='check':s.add_argument('--good',type=Path,action='append',default=[],metavar='BUILD',help='a build that starts cleanly on the camera. Can be given more than once')
    a=cli.parse_args(argv);stock=program(a.official)
    if a.cmd=='show':
        d=described(Layout(stock,a.base))
        if a.json:print(json.dumps(d));return 0
        print('Load address %s. The "loaded" word is at %s.'%(d['base'],d['loaded_word']))
        for i,r in enumerate(d['order']):print('%2d. %s  %s-%s  %s%s'%(i+1,'first part' if not r['section'] else 'section %-2d'%r['section'],r['start'],r['end'],'in memory first' if not r['section'] else r['loaded_when'],'  compressed' if r['compressed'] else ''))
        if d['also_loaded_elsewhere']:print('A second routine can also load section %s, so it may come earlier or finish later than its place here.'%', '.join(map(str,d['also_loaded_elsewhere'])))
        return 0
    c=Check(program(a.build),stock,a.base);rows,loose=c.findings();ok=settled(stock);h='%08X'.__mod__;key=lambda r:(r['site'],r['at'],r['to'])
    for g in a.good:
        known,blocks=Check(program(g),stock,a.base).findings();ok|=set(map(key,known));loose=[x for x in loose if x not in blocks]
    new=[r for r in rows if key(r) not in ok];groups={}
    for r in new:groups.setdefault((r['site'],r['section'],r['later']),[]).append(r)
    bad=bool(new or loose)
    if a.json:
        print(json.dumps(dict(ok=not bad,changed_places=len(c.runs),settled=len(rows)-len(new),looks_like_data=[h(x) for x in c.data],look_at=[dict(site=h(r['site']),section=r['section'],at=h(r['at']),what=r['what'],to=h(r['to']),later_section=r['later']) for r in new],not_followed=[[h(x),h(y)] for x,y in loose])));return int(bad)
    for (site,s,later),g in sorted(groups.items(),key=lambda x:x[0][0]):
        head='LOOK AT %s (section %s)'%(h(site),s)
        if later is None:print('%s: %s'%(head,'; '.join('%s%s (at %s)'%(r['what'],', '+h(r['to']) if r['to'] not in(r['at'],r['site']) else '',h(r['at'])) for r in g[:3])));continue
        print('%s: reaches section %s, which loads later, without testing the loaded word first'%(head,later))
        for r in g[:4]:print('    %s at %s to %s'%(r['what'],h(r['at']),h(r['to'])))
        if len(g)>4:print('    and %d more'%(len(g)-4))
    for lo,hi in loose:print('LOOK AT %s-%s: changed, but no change in this build jumps there. If the maker\'s code still does, read it yourself'%(h(lo),h(hi)))
    print('%d changed places: %d to look at, %d settled before, %d look like data and were not followed'%(len(c.runs),len(groups)+len(loose),len({r['site'] for r in rows if r not in new}),len(c.data)))
    return int(bad)

if __name__=='__main__':
    sys.dont_write_bytecode=True
    try:sys.exit(main())
    except (OSError,ValueError) as e:print('STOP. '+str(e),file=sys.stderr);sys.exit(2)
