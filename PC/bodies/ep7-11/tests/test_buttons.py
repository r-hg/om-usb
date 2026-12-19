"""Offline regressions using held-device replies. No WPD transport."""
import unittest,io,contextlib,json,time,struct
from pathlib import Path
from unittest.mock import patch
import test_controls, ep7live1 as live, ep7twin as twin, buttons

class Guard(unittest.TestCase):
    setUp=test_controls.Controls.setUp
    cmd=test_controls.Controls.cmd
    refused=test_controls.Controls.refused
    def place(self,screen,page=0):
        self.w[37:39]=[screen,int(screen==0x108)]
        self.w[32]=page
        self.w[30]=2
    def test_examples(self):
        for screen in (0x202,0x405,0x41c,0x403,0x41d,0x1102,0x104,0x605,0x808):
            self.place(screen,0x410157 if screen==0x1102 else 0)
            for key in ('UP','DOWN','LEFT','RIGHT','INFO','MENU','PLAY','HALF'):
                if key=='PLAY' or screen in buttons.PLAY and key in ('UP','DOWN','MENU'):
                    self.refused('key '+key)
                    continue
                self.cmd('key '+key)
                v=live.KEYS[key]
                self.assertEqual(self.a[-2:],[(6,v),(7,v)])
            for wheel in ('front','rear'):
                for sign in (-1,1):self.cmd('dial %s %d'%(wheel,sign))
            for text in ('down OK','key RIGHT 500','key DELETE','key AEL','key Fn'):self.refused(text)
            if screen in buttons.PLAY:self.refused('key OK')
            else:self.cmd('key OK')
    def test_waits_for_a_half_press_to_finish(self):
        """The camera can ignore a button pressed while a half press is finishing (word 49 = 5101)."""
        for cmd,naps in (('key MENU',4),('key OK',4),('down AEL',4),('key S1',0)):   # S1 itself never waits
            self.place(0x108);self.w[19]=0;self.w[49]=0x5101;seen=[];before=len(self.a)
            def nap(s):
                if len(self.a)==before:
                    seen.append(s)
                    if len(seen)==4:self.w[49]=0x5100
            with patch.object(time,'sleep',nap):self.cmd(cmd)
            self.assertEqual(naps,len(seen),cmd);self.assertGreater(len(self.a),before)
            if cmd.startswith('down'):self.cmd('up AEL')
    def test_half_press_wait_has_a_limit(self):
        self.place(0x108);self.w[49]=0x5101;clock=[0.0]    # someone is holding the camera's own shutter button
        with patch.object(time,'monotonic',lambda:clock[0]),patch.object(time,'sleep',lambda s:clock.__setitem__(0,clock[0]+s)):self.cmd('key MENU')
        self.assertEqual([(6,137),(7,137)],self.a[-2:]);self.assertLess(clock[0],2)
    def test_matrix(self):
        for pg,items in buttons.ROWS.items():
            for sid in items:
                for level in (1,2):
                    page=pg|(level<<8)|(sid<<16)
                    self.assertTrue(buttons.permitted(0x1102,page,5))
                    self.assertTrue(buttons.permitted(0x1102,page,256))
                    for k in (4,8):
                        self.assertEqual(buttons.permitted(0x1102,page,k),sid not in buttons.RISK)
                    self.assertEqual(buttons.dial_ok(0x1102,page),sid not in buttons.RISK)
        for s in range(65536):
            if s==0x1102:continue
            self.assertEqual(buttons.permitted(s,0,256),s in buttons.PLAY+buttons.SAFE)
            self.assertEqual(buttons.permitted(s,0,4),s in buttons.SAFE)
            self.assertEqual(buttons.dial_ok(s,0),s in buttons.PLAY+buttons.SAFE)
        for p in range(512):
            self.assertEqual(buttons.permitted(0x1102,p<<16|1023,4),p in buttons.POPUPS)
    def test_no_risk(self):
        for k in (-1,0,1,2,3,9,10,11,138,257,0x1209,0x1225,0x10004):
            self.assertFalse(buttons.permitted(0x1102,81,k))
        for pg,sid in [(80,10003),(86,5099),(86,3009),(86,5008),(86,3290),(83,3321),(104,3254),(112,861),(69,1642),(86,9999)]:
            self.place(0x1102,pg|256|sid<<16)
            for text in ('key OK','key RIGHT','key DELETE','dial rear -1','key FN'):self.refused(text)
        for key in (3,4,6,124,129,132,133,134,138,167,999):
            self.place(0x1102,key<<16|1023)
            for text in ('key OK','key RIGHT','key INFO','key PLAY','dial front 1'):self.refused(text)
    def test_assigned(self):
        self.w[36]=0x8de80d7d
        shown=lambda:buttons.labels(self.w)
        self.w[9]=1;self.w[4]=2
        self.assertEqual(shown()['AEL'],dict(code=3453,label='AEL/AFL'));self.assertEqual(shown()['Fn']['code'],3560)
        self.w[36]=0x825d0c80;self.assertEqual(shown()['Fn']['label'],'Bracketing')
        self.w[33]=1;self.assertIsNone(shown()['Fn']['code'])
    def test_screen_refusal_continue(self):
        for screen in (0x202,0x1102,0x108,0x301):
            self.place(screen,0x13eb0156 if screen==0x1102 else 0)
            for exc in (OSError('disk'),ValueError('geometry'),twin.Torn('torn'),IndexError('short')):
                with patch.object(twin.Twin,'snap',side_effect=exc) as op:
                    self.refused('snap')
                    self.assertEqual(op.call_count,1)
                self.assertFalse(self.s.stopped or self.s.done)
                self.assertIn('Generation', self.cmd('status'))
            if screen!=0x301:self.cmd('key HALF')
    def test_change_during_snap(self):
        self.place(0x202)
        def moved(*a):self.place(0x108);self.w[49]=0x5704
        # U5: a screen that changes during a read is reported, not a stop; the session carries on.
        with patch.object(twin.Twin,'snap',side_effect=moved):out=self.cmd('snap')
        self.assertIn('Screen 0108',out)
        self.cmd('key INFO')
    # Recover = op 5: the camera's own guarded exit back to MTP.
    def test_recover_returns_to_mtp(self):
        self.place(0x1102,0x410157)
        out=self.cmd('recover')
        self.assertIn('Recovered',out)
        self.assertEqual(self.w[9],0)
        self.assertEqual(self.w[37],0x105)
    def test_recover_refuses_while_saving(self):
        self.w[4]=3
        with self.assertRaisesRegex(live.Refusal,'Saving in progress'):self.cmd('recover')
        self.assertFalse([x for x in self.cam.sent if x.startswith('A 5 ')])
    def test_recover_never_replays(self):
        self.cam.lose_response=True
        self.place(0x108)
        with self.assertRaises(BrokenPipeError):self.cmd('recover')
        self.assertEqual(1,len([x for x in self.cam.sent if x.startswith('A 5 ')]))
