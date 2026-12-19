"""Offline only. Run with Windows Python and Pillow. Works in one temporary folder and removes it at the end."""
from pathlib import Path
import os, shutil, sys, tempfile, unittest
here=Path(__file__).resolve().parent
sys.path[:0]=[str(here),str(here.parent/'pc')]
if __name__=='__main__':
    if not __debug__:raise SystemExit('Run with assertions enabled')
    work=tempfile.mkdtemp(prefix='om-usb-tests-')
    tempfile.tempdir=os.environ['TEMP']=os.environ['TMP']=work
    try:
        tests=unittest.defaultTestLoader.discover(str(here))
        good=unittest.TextTestRunner().run(tests).wasSuccessful()
    finally:shutil.rmtree(work,ignore_errors=True)
    if not good:raise SystemExit(1)
