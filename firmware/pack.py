"""Open and close the maker's firmware files. For ports to other cameras: the E-P7 build uses build.py.

  python -B firmware/pack.py show   OFFICIAL                       list the parts inside a download
  python -B firmware/pack.py unpack OFFICIAL MAIN.bin              write the decoded main program
  python -B firmware/pack.py pack   OFFICIAL MAIN.bin OUT.pkg [--parts N]   close it again with your changed main program

`pack` replaces the main program, works out the maker's checksum again and reads the result back. --parts N also copies the parts that
follow, unchanged: 1 = the main program only (the default), 2 = main program and screen graphics, as our E-P7 build does.
It can't know whether your changes are safe, or which parts your camera's updater accepts. See docs/PORTING.md.
Local fixed drives only, never a card or a camera. Nothing is overwritten. Keep every file private: it's the maker's code.
"""
import argparse,ctypes,json,os,struct,sys
from pathlib import Path
import build as b

def parts(raw):
    """[(offset, length, type, model code)] for each part that has a valid header and checksum, from the start of the file."""
    out=[];o=0
    while o+64<=len(raw) and raw[o:o+2]==b'OE':
        n,=struct.unpack_from('<I',raw,o+12)
        if not 0<n<=len(raw)-o-64 or n%16:break
        body=b.convert(raw[o+32:o+32+n]);good=not (b.total(raw[o:o+32])+b.total(body)+b.total(raw[o+32+n:o+64+n]))&0xffffffff
        out.append((o,n,struct.unpack_from('<H',raw,o+20)[0],'E'+raw[o+2:o+4].hex()[:3],good));o+=n+64
    b.need(out and out[0][2]==256 and out[0][4],'This is not a firmware download with a main program first')
    return out

def unpack(raw):
    n=parts(raw)[0][1]
    return b.convert(raw[32:32+n])

def pack(raw,main,count=1):
    found=parts(raw);n=found[0][1]
    b.need(len(main)==n,'The main program must stay %d bytes long'%n)
    b.need(1<=count<=len(found) and all(p[4] for p in found[:count]),'--parts: this download has %d parts we can copy'%sum(p[4] for p in found))
    head,tail=raw[:32],raw[32+n:60+n];end=found[count-1];end=end[0]+end[1]+64
    out=head+b.convert(main,True)+tail+struct.pack('<I',-(b.total(head)+b.total(main)+b.total(tail))&0xffffffff)+raw[n+64:end]
    b.need(unpack(out)==main and out[n+64:]==raw[n+64:end],'read back')
    return out

def save(path,data):
    path=Path(os.path.abspath(path));b.need(sys.platform!='win32' or ctypes.windll.kernel32.GetDriveTypeW(path.anchor)==3,'Use a local fixed drive')
    with path.open('xb') as f:f.write(data)
    b.need(path.read_bytes()==data,'disk read back');return str(path)

def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter,allow_abbrev=False);sub=cli.add_subparsers(dest='cmd');sub.required=True
    for name,extra in (('show',()),('unpack',('main',)),('pack',('main','out'))):
        s=sub.add_parser(name);s.add_argument('official',type=Path)
        for e in extra:s.add_argument(e,type=Path)
        if name=='pack':s.add_argument('--parts',type=int,default=1)
    a=cli.parse_args(argv);raw=a.official.read_bytes()
    if a.cmd=='show':
        print(json.dumps(dict(file_sha256=b.sha(raw),parts=[dict(offset=o,bytes=n+64,type='%04X'%t,model=m,checksum='ok' if g else 'not understood') for o,n,t,m,g in parts(raw)])));return 0
    if a.cmd=='unpack':
        m=unpack(raw);print(json.dumps(dict(main_sha256=b.sha(m),bytes=len(m),written=save(a.main,m))));return 0
    old,new=unpack(raw),a.main.read_bytes();out=pack(raw,new,a.parts)
    print(json.dumps(dict(changed_bytes=sum(x!=y for x,y in zip(old,new)),main_sha256=b.sha(new),package_sha256=b.sha(out),bytes=len(out),written=save(a.out,out))));return 0

if __name__=='__main__':
    sys.dont_write_bytecode=True
    try:sys.exit(main())
    except (OSError,ValueError) as e:sys.exit('STOP. '+str(e))
