"""Negative tests at the service and client boundaries. No device process."""
import unittest,io,contextlib,struct
from unittest.mock import patch
import test_controls,ep7live1 as live
class Controls(test_controls.Controls):
    def test_no_action(self):
        for cmd in ('mode probe','mode A','mode P','mode S','mode M','mode AP','key PLAY','down PLAY','up PLAY'):
            before=list(self.a)
            with self.assertRaises(live.Refusal):self.cmd(cmd)
            self.assertEqual(before,self.a)
            with patch.object(live,'transact',side_effect=AssertionError('service contacted')):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(2,live.client(cmd))
    def test_wrong_build(self):
        for marker in (0x129c,0x5532,0x5533,0):
            data=[0]*56
            data[0]=live.MAGIC
            data[39]=(marker<<16)|2
            with self.assertRaises(ValueError):live.decode(struct.pack('<56I',*data))
