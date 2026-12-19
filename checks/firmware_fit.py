"""What is this firmware file, and what should I do with it?   python -B checks/firmware_fit.py FILE

Reads one local file. No camera, no writes. Prints one JSON object. Exit 0 = known file, 3 = custom E-P7 1.1 firmware, 2 = something else, 1 = cannot read it."""
import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path[:0]=[str(ROOT/'firmware'),str(ROOT/'checks')]
import build as b
import find_anchors as f

def identify(raw):
    d=b.pins();digest=b.sha(raw);info=dict(file_sha256=digest,bytes=len(raw))
    if digest==b.STOCK:return 0,dict(info,kind='official_download',next='python -B firmware/build.py FILE --write   builds om-usb '+d['name']+'. To add om-usb to your own firmware: python -B firmware/merge.py CUSTOM FILE')
    if digest==d['package']:return 0,dict(info,kind='om_usb',version=d['name'],next='This is the current om-usb package.')
    main,packed=f.decode_file(raw);md=b.sha(main);info.update(main_sha256=md,packed=packed)
    if md==d['main']:return 0,dict(info,kind='om_usb',version=d['name'],next='This is the current om-usb firmware.')
    if md in d['older']:return 0,dict(info,kind='om_usb',version=d['older'][md],next='Older om-usb. Build the current one from the official download.')
    if md==d['stock_main']:return 0,dict(info,kind='stock_main',next='Stock E-P7 1.1 program. Use the complete official download with firmware/build.py.')
    if len(main)==b.LEN and f.find_base(main)==b.BASE:return 3,dict(info,kind='custom_ep7',next='python -B firmware/merge.py FILE OFFICIAL_DOWNLOAD   (see docs/FIRMWARE-INTEGRATION.md)')
    if packed:
        base=f.find_base(main);return 2,dict(info,kind='other_camera',model_code='E'+raw[2:4].hex()[:3],load_address=base and '%08X'%base,next='python -B checks/find_anchors.py EP7_OFFICIAL FILE   (see docs/PORTING.md)')
    return 2,dict(info,kind='unknown',next='Not a firmware file this kit can read.')

if __name__=='__main__':
    sys.dont_write_bytecode=True
    try:
        if len(sys.argv)!=2:raise ValueError('Use firmware_fit.py FILE')
        code,out=identify(Path(sys.argv[1]).read_bytes())
    except (OSError,ValueError) as e:code,out=1,dict(kind='error',error=str(e))
    print(json.dumps(out));sys.exit(code)
