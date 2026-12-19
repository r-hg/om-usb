"""Offline tests. A fake camera stands in for the WPD pipe; no process, USB or camera is touched.

U5 (protocol 2): the fake camera follows the admission rules of one connected session:
generation and sequence must match; connect (op 1) needs hold 0 and phase 0 or 7 and starts the one session (leg 3);
with hold 1 the stop gate must be 0 and the nonce must match; hand back (op 4) needs phase 2; shoot (op 3) needs
phase 2 and works as often as wanted; op 2 is retired. A refused action records gate 42. Status carries marker
0x5535 and the session block (selector 16) is served like the camera does, with no photo records (selector 17 refused)."""
import hashlib
import io
import struct
import sys
import threading
import time
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch
import subprocess

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pc"))
import ep7live1 as helper  # noqa: E402

SAMPLE = "/DCIM/100OLYMP/PC150001.JPG"
NEW = "/DCIM/100OLYMP/PC150002.JPG"


def jpeg_bytes():
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 48), (90, 120, 60)).save(out, "JPEG")
    return out.getvalue()


def norm(n):
    """Op 1 (connect) carries its option bits in the upper bytes of the action word; ops 2-5 carry none."""
    return n & 255 if (n & 255) <= 5 else n


class FakeCamera:
    """Stands in for live1-wpd.exe on the pipe. pc2: L and G follow the transport's direct MTP list
    (handles, ObjectInfo) and GetObject, including its copy checks; an ERROR line from the transport is
    what Pipe.request turns into RuntimeError. I and R answer with the Windows object list as it was
    when the cable was connected (stale); the helper must never send them."""
    def __init__(self, gen=12):
        w = [0] * 56
        w[0], w[1] = helper.MAGIC, gen
        w[37], w[38], w[39] = 0x105, 0, 2
        self.w = w
        self.storage_id = 0x00010001
        self.total_space = 1 << 30
        self.free_override = None
        self.files = {SAMPLE: 5000}
        self.blobs = {}
        self.dates = {SAMPLE: "20261215T120000|20261215T120000"}
        self.formats = {}  # path -> MTP format code; files default to 0x3801 (JPEG)
        self.folders = ["/DCIM", "/DCIM/100OLYMP"]
        self.handles = {}
        self.last_handles = set()
        self.last_storage = None
        self.listed = {}
        self.lax = False  # True: a faulty transport that skips its own copy checks
        self.windows = dict(self.files)
        self.index = {}
        self.sent = []
        self.unplugged = False
        self.folder = None
        self.session_files = 0
        self.na_words = ()          # session-block words that read 0xFFFFFFFF ("not available")

    def status_line(self):
        return ["STATUS 00002001 " + struct.pack("<56I", *(self.w[:39]+[0x55350000 | self.w[39]]+self.w[40:])).hex()]

    def data(self, path):
        size = self.files.get(path, self.windows.get(path))
        if path in self.blobs:
            return self.blobs[path]
        body = hashlib.sha256(path.encode()).digest() * (size // 32 + 1)
        return (b"\xff\xd8" + body)[:size - 2] + b"\xff\xd9"

    def _free_space(self):
        if self.free_override is not None:
            return self.free_override
        used = sum(((sz + 32767) // 32768) * 32768 for sz in self.files.values())
        return max(0, self.total_space - used)

    def _active_by_handle(self):
        for path in self.folders + sorted(self.files):
            self.handles.setdefault(path, len(self.handles) + 1)
        out = {}
        for path, h in sorted(self.handles.items(), key=lambda item: item[1]):
            if path in self.folders or path in self.files:
                out["%08x" % h] = (h, path)
        return out

    def _obj_snapshot(self, path, h):
        parent, name = path.rsplit("/", 1)
        folder = path in self.folders
        fmt = 0x3001 if folder else self.formats.get(path, 0x3801)
        size = 0 if folder else self.files[path]
        ph = self.handles.get(parent, 0)
        date = "-" if folder else self.dates.get(path, "20261217T000000|20261217T000000")
        return (path, fmt, size, ph, date, name, "OBJ2 %08x %04x %d %08x %s %s" % (h, fmt, size, ph, date, name))

    def listing(self):
        active = self._active_by_handle()
        lines = ["STORE %d 0 %08x" % (self._free_space(), self.storage_id)]
        listed = {}
        for hx, (h, path) in active.items():
            snap = self._obj_snapshot(path, h)
            lines.append(snap[6])
            listed[hx] = snap[:6]
        self.last_storage = self.storage_id
        self.last_handles = set(active)
        self.listed = listed
        return lines

    def handles_cmd(self):
        active = self._active_by_handle()
        hlist = list(active.keys())
        if self.storage_id != self.last_storage:
            self.listed = {}
        else:
            self.listed = {k: v for k, v in self.listed.items() if k in active}
        self.last_storage = self.storage_id
        self.last_handles = set(hlist)
        lines = ["STORE %d 0 %08x" % (self._free_space(), self.storage_id), "HANDLES %d" % len(hlist)]
        for i in range(0, len(hlist), 64):
            lines.append("H " + " ".join(hlist[i:i + 64]))
        return lines

    def object_infos(self, req):
        if not req:
            raise RuntimeError("ERROR empty O request")
        active = self._active_by_handle()
        lines = []
        batch = {}
        for hx in req:
            if hx not in self.last_handles or hx not in active:
                raise RuntimeError("ERROR handle not in the last handle set")
            h, path = active[hx]
            snap = self._obj_snapshot(path, h)
            lines.append(snap[6])
            batch[hx] = snap[:6]
        self.listed.update(batch)
        return lines

    def transfer(self, handle, size, save=True):
        if handle not in self.listed or handle not in self.last_handles:
            raise RuntimeError("ERROR handle not in the last list")
        path, fmt, lsize, ph, date, name = self.listed[handle]
        if not self.lax:
            active = self._active_by_handle()
            if handle not in active or self._obj_snapshot(active[handle][1], active[handle][0])[:6] != self.listed[handle]:
                raise RuntimeError("ERROR ObjectInfo changed since the list")
        data = self.data(path)
        jpeg = self.formats.get(path, 0x3801) == 0x3801
        if not self.lax and (size != self.files[path] or len(data) != size
                             or jpeg and not (data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9")):
            raise RuntimeError("ERROR copy size or JPEG start/end markers wrong")
        if save:
            (self.folder / "received.bin").write_bytes(data)
            return ["GOT %s %d %s" % (handle, size, hashlib.sha256(data).hexdigest())]
        return ["HASH %s %d %s" % (handle, size, hashlib.sha256(data).hexdigest())]

    def get(self, handle, size):
        return self.transfer(handle, size, save=True)

    def __call__(self, line):
        self.sent.append(line)
        if self.unplugged:
            raise BrokenPipeError("simulated unplug")
        cmd = line.split()
        if cmd[0] == "S":
            return self.status_line()
        if cmd[0] == "A":
            return self.act(*map(int, cmd[1:]))
        if cmd[0] == "L":
            return self.listing()
        if cmd[0] == "H":
            return self.handles_cmd()
        if cmd[0] == "O":
            return self.object_infos(cmd[1:])
        if cmd[0] == "G":
            return self.transfer(cmd[1], int(cmd[2]), save=True)
        if cmd[0] == "V":
            return self.transfer(cmd[1], int(cmd[2]), save=False)
        if cmd[0] == "I":
            self.index = {i: (p, s) for i, (p, s) in enumerate(sorted(self.windows.items()), 1)}
            return ["STORE %d 0" % (1 << 30)] + ["FILE %d %d %s" % (i, s, p) for i, (p, s) in self.index.items()]
        if cmd[0] == "R":
            path, size = self.index[int(cmd[1])]
            (self.folder / "received.bin").write_bytes(self.data(path))
            return ["READ %d" % size]
        raise AssertionError("unexpected request " + line)

    def session_block(self, na=None):
        na = self.na_words if na is None else na
        w = self.w
        words = [0] * 32
        words[0], words[1] = helper.SESSION_MAGIC, w[1]
        words[2] = (1 if w[9] else 0) | 2 | (4 if w[9] and w[4] == 2 and w[37] == 0x108 else 0) | (8 if w[4] == 3 else 0)
        words[3] = (w[38] << 16) | w[37]
        words[9] = 1000 + len(self.sent)
        words[10] = self.session_files
        for n in na:
            words[n] = 0xFFFFFFFF
        return struct.pack("<32I", *words)

    def refuse(self, gate):
        self.w[42] = gate
        return ["ACTION 00002019"]

    def act(self, n, nonce, gen, seq):
        n = norm(n)
        w = self.w
        if gen != w[1]:
            return self.refuse(4)
        if seq != w[2]:
            return self.refuse(5)
        if w[9] == 0:
            if not (n == 1 and w[4] in (0, 7)):
                return self.refuse(10)
            w[53]=0
            w[20:24] = [0]*4
            w[45], w[18], w[49] = 0, 0, 0x5100
            w[3], w[4], w[7], w[8], w[9] = nonce, 2, 4, 3, 1
            w[37], w[38] = 0x108, 1
            self.session_files = 0
        else:
            if w[5]:
                return self.refuse(7)
            if nonce != w[3]:
                return self.refuse(8)
            if n == 4 and w[4] == 2:
                w[45], w[18] = 1<<12, nonce
                w[4], w[7], w[9] = 7, 18, 0
                w[37], w[38] = 0x105, 0
            elif n == 3 and w[4] == 2 and w[8] == 3:
                w[4], w[7] = 2, 9              # protocol 2: saving is over at once in the fake, phase stays 2
                w[53]=0x10101
                w[20] += 1
                w[21] += 1
                w[22] += 1
                self.session_files += 1
                self.files[NEW] = len(self.blobs.setdefault(NEW, jpeg_bytes()))
            else:
                return self.refuse(9)
        w[2] += 1
        w[42] = 0
        return ["ACTION 00002001"]

    def actions(self):
        return [line for line in self.sent if line.startswith("A ")]



class Camera(FakeCamera):
    def __init__(self):
        super().__init__(31)
        self.attempts = 0
        self.busy = []
        self.sticky = False
        self.pairs = 0
        self.exposures = 0
        self.change_generation = False
        self.lose_response = False
        self.delay = 0
        self.inflight = False

    def act(self,n,nonce,gen,seq):
        n = norm(n)
        w = self.w
        if n != 5:
            if n == 3:
                self.exposures += 1
            result = super().act(n,nonce,gen,seq)
            if n==3 and result==["ACTION 00002001"]:
                from PIL import Image
                dest = NEW.replace("0002", "%04d"%(self.exposures+11))
                out = io.BytesIO()
                Image.new('RGB',(64,48),(self.exposures*15,90,60)).save(out,'JPEG')
                self.files.pop(NEW)
                self.blobs.pop(NEW)
                self.files[dest]=len(out.getvalue())
                self.blobs[dest]=out.getvalue()
                self.dates[dest]="20261217T2310%02d|20261217T2310%02d"%(self.exposures%60,self.exposures%60)
                w[53] = 0x10101
                if self.sticky:
                    w[4:8] = [3,110,0x5101,8]
                    w[49],w[53]=0x5101,0x10103
                    w[54:56]=[110,0x5101]
            return result
        self.attempts += 1
        assert (nonce,gen,seq)==(w[3],w[1],w[2]) and w[9]
        if self.lose_response:
            raise BrokenPipeError('uncertain')
        if self.change_generation:
            w[1]+=1
            return self.refuse(4)
        gate = self.busy.pop(0) if self.busy else 0
        if gate == 6:
            return self.refuse(gate)
        w[2]+=1
        w[42:44] = [gate,1 if gate else 0]
        if not gate:
            if self.delay:
                w[30]=2
                self.inflight=True
            else:self.finish()
        return ['ACTION 00002001']

    def finish(self):
        w=self.w
        if w[49]==0x5101:
            self.pairs+=1
            w[53]|=4
        w[4:8]=[7,0,0,18]
        w[9],w[18],w[30]=0,w[3],0
        w[37:40]=[0x105,0,2]
        w[40]+=1
        w[45]=1<<12
        w[49]=0x5100
        self.inflight=False

    def request(self,line):
        if self.inflight and line=='S':
            self.delay-=1
            if self.delay==0:self.finish()
        reply=self(line)
        with (self.folder/'raw.log').open('a') as f:
            f.write('time > '+line+'\n'+'\n'.join(reply)+'\n')
        return reply


"""Offline tests. Actions end at an in-memory camera."""
import contextlib, io, time, unittest, uuid, struct
from pathlib import Path
from unittest.mock import patch
import ep7live1 as live, ep7twin
import tempfile

class Buttons(Camera):
    def __init__(self):
        super().__init__()
        self.w[13]=self.w[1]  # held receipt generation mirror
        self.values={658:0,865:5,24:4}
        self.actions=[]
        self.mismatch=False
        self.gui=None
        self.error=0
        self.pixels=None
        self.gone=False
    def request(self,line):
        if line.startswith('X '):
            i,g,o,n=map(int,line.split()[1:])
            assert g==self.w[1]
            if i==15 and (o,n)==(0,4):return ['PIX 00000000']  # Picker status for an idle hold on Both Auto.
            if i==16:return ['PIX '+self.session_block().hex()]
            if i==17:raise RuntimeError('ERROR selector 17 is not provided by this camera build')  # no photo records yet
            return ['PIX '+self.pixels(0x94bc,(live.MAGIC,0x53430000+i,g,o,n)).hex()]
        return super().request(line)
    def act(self,n,nonce,gen,seq):
        n=norm(n)
        if n<=5:
            if n in (1,2):self.original=dict(self.values)
            r=super().act(n,nonce,gen,seq)
            if n in (4,5) and r==['ACTION 00002001'] and hasattr(self,'original'):
                for key in (24,3,4,6):
                    if key in self.original:self.values[key]=self.original[key]
                    else:self.values.pop(key,None)
            return r
        w=self.w
        assert (nonce,gen,seq)==(w[3],w[1],w[2]) and w[9]
        op,arg=n&255,n>>8
        self.actions.append((op,arg))
        if self.gone:raise BrokenPipeError('lost')
        if self.error:return self.refuse(self.error)
        w[2]+=1
        w[42:44]=[0,arg]
        if op==6:
            w[19]=arg<<16
            if self.gui is not None:w[37],w[32]=self.gui(arg)
        elif op in (7,13):w[19]=0
        elif op in (8,9):assert 0<=arg<=10 and arg!=5
        elif op==10:w[43]=self.values.get(arg,0)
        elif op==11:
            sid,value=arg&65535,arg>>16
            if sid in live.EXPOSURE:
                spec=next((k,raw)for k,(i,raw)in live.EXPOSURE[sid].items() if i==value)
                w[43]=spec[1]
                self.values[sid]=spec[0] if sid==6 else spec[1]
                return ['ACTION 00002001']
            assert value in live.WRITES[sid]
            if not self.mismatch:self.values[sid]=value
            w[43]=self.values[sid]
        elif op==12:
            assert 3<=arg<=6
            self.values[24]=arg
        else:raise AssertionError(n)
        return ['ACTION 00002001']

class Controls(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(live.subprocess,'Popen',side_effect=AssertionError('no devices')).start()
        patch.object(time,'sleep',lambda n:None).start()
        self.cam=Buttons()
        self.cam.folder=Path(tempfile.gettempdir())/('mock-ctrl-'+uuid.uuid4().hex)
        self.cam.folder.mkdir()
        self.s=live.Session(self.cam)
        self.w=self.cam.w
        self.a=self.cam.actions
        self.cmd('enter')
    def cmd(self,name):
        with contextlib.redirect_stdout(io.StringIO()) as out:self.assertEqual(0,self.s.command(name))
        return out.getvalue()
    def refused(self,cmd,local=True):
        n=len(self.a)
        with self.assertRaisesRegex(live.Refusal,'USB PLAY' if cmd=='key PLAY' else 'Screen %04X'%self.w[37]):self.cmd(cmd)
        self.assertEqual(len(self.a),n+int(not local))
