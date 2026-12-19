"""Tests for pack.py. Reads a private official download and writes only to a temporary folder.   test_pack.py OFFICIAL"""
import contextlib,io,json,sys,tempfile
from pathlib import Path
import build as b,pack as p

def main(path):
    raw=path.read_bytes();need=b.need;found=p.parts(raw)
    need(all(x[4] for x in found),'every part of the download is understood')
    with tempfile.TemporaryDirectory() as folder:
        f=Path(folder)
        def go(*args):
            out=io.StringIO()
            with contextlib.redirect_stdout(out):p.main([str(a) for a in args])
            return json.loads(out.getvalue())
        def refused(*args):
            try:go(*args)
            except (OSError,ValueError):return True
            return False
        go('unpack',path,f/'main.bin');main=(f/'main.bin').read_bytes();need(main==p.unpack(raw),'unpack')
        r=go('pack',path,f/'main.bin',f/'same.pkg');need(r['changed_bytes']==0 and (f/'same.pkg').read_bytes()==raw[:found[0][1]+64],'an unchanged program gives the maker\'s own bytes back')
        go('pack',path,f/'main.bin',f/'two.pkg','--parts','2');need((f/'two.pkg').read_bytes()==raw[:found[1][0]+found[1][1]+64],'two parts')
        x=bytearray(main);x[0x100000]^=255;(f/'new.bin').write_bytes(x)
        r=go('pack',path,f/'new.bin',f/'new.pkg');made=(f/'new.pkg').read_bytes();need(r['changed_bytes']==1 and p.unpack(made)==bytes(x) and p.parts(made)[0][4],'one changed byte, with a valid checksum')
        need(refused('pack',path,f/'new.bin',f/'new.pkg'),'nothing is overwritten')
        (f/'short.bin').write_bytes(main[:-16]);need(refused('pack',path,f/'short.bin',f/'s.pkg') and not (f/'s.pkg').exists(),'a different length is refused')
        need(refused('pack',path,f/'main.bin',f/'many.pkg','--parts','99'),'too many parts')
    print('pack: all checks passed');return 0

if __name__=='__main__':
    sys.dont_write_bytecode=True;sys.exit(main(Path(sys.argv[1])))
