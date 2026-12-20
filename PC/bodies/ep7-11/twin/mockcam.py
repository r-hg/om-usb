"""A simulated E-P7: the camera's end of the USB link, for trying and testing the kit without a camera.

The app never talks to this class directly. The kit's own ep7live1.py runs over it (sim.py), so every reply and
refusal comes from the real helper code:
  S        -> "STATUS 00002001 <56 little-endian u32>"
  A n ...  -> actions: connect, shoot, hand back, recover, key down/up, dial, get, set, release
  X i g o n-> reads: screen graphics in the layout pc/ep7twin.py decodes, the session block, live view frames
  L, G     -> the photo list and the photo copy

Screens, menu pages and rows follow the camera (docs/PROTOCOL.md). Where the simulator guesses, the comment says MOCK.
"""
from __future__ import annotations

import hashlib
import io
import math
import os
import struct
import threading
import time

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from twin_common import (EXPOSURE, KEYS, MODE_NAMES, MODES, aperture_estimate, f_text,
                         helper_permitted, property_label)
from pc.buttons import LIVE          # after twin_common, which sets the path

W, H = 720, 480
MAGIC, TAG = 0x314C5045, 0x53430000
PHASES = ['MTP idle', 'connecting', 'connected', 'saving', 'reserved', 'handing back',
          'checking MTP', 'returned', 'reserved']
SID = dict(mtp=0x0105, shooting=0x0108, menu=0x1102, body_menu=0x1101, scp=0x0403, noimage=0x0605, playback=0x0608,
           playinfo=0x060B, card_setup=0x0E01, reset=0x0E02, pairing=0x0E03, firmware=0x0E04, erase=0x0E05,
           studio=0x7A01,       # studio: the studio film screen (retained settings/saved settings). MOCK ID: the real one is not known yet
           iso_open=0x0406, iso=0x0202)   # camera: UP on 0108 -> 0406 -> (1.4 s) the ISO picker 0202
FILMS = ('Portra 400', 'Ektar 100', 'HP5 Plus', 'Velvia 50', 'Cinestill 800T', 'Tri-X 400', 'Superia 400')
BLOCKED = ('card_setup', 'reset', 'pairing', 'firmware', 'erase')
CODE_NAME = {code: name for name, (code, _) in KEYS.items()}
PHOTOS = '/DCIM/100OLYMP'
SAMPLE = PHOTOS + '/PC150001.JPG'

# ---------------------------------------------------------------- OSD geometry (pc/ep7twin.py Mock layout)
PAGE_BYTES, LIMIT = 537600, 0xAFFFA000
VRAM_PAGES = tuple(0xAFCEC800 + i * PAGE_BYTES for i in range(6))
VRAM = 0x622F826C
PLANES = (1, 2, 0)
SIZES = (8, 492, 24, 96, 128, 1024, 128, 12)
PITCH, ROWS = 896, 600
LIVE_CODES = tuple(2 * r + p for r in (0, 10, 15, 20, 25, 30) for p in (0, 1))   # the live view requests: 2 x rate + PC only


def _geometry_blobs():
    dc = bytearray(492)
    rec = bytearray(96)
    for i in range(3):
        bpp = (4, 8, 4)[i]
        struct.pack_into('<HHHH', dc, 164 * i, i, 800, 600, bpp)
        struct.pack_into('<H', dc, 164 * i + 148, 100 * bpp)
        for buf in (0, 1):
            j = 2 * PLANES[i] + buf
            struct.pack_into('<IIHHHH', rec, 16 * j, VRAM_PAGES[j], PLANES[i], PITCH, ROWS, 0, 0)
    table = struct.pack('<6I', *(VRAM + 16 * j for j in (2, 3, 4, 5, 0, 1)))
    return bytes(dc), table, bytes(rec)


def _picker_records(rec):
    """The camera's records on the ISO picker (read 3): every second slot has pitch
    720 and 480 rows instead of 896 x 600, so the helper's geometry() says 'unrecognized OSD geometry'."""
    out = bytearray(rec)
    for j in range(1, 6, 2):
        struct.pack_into('<HH', out, 16 * j + 8, 720, 480)
    return bytes(out)


def _bad_records(rec):
    """MOCK, records no helper accepts (pitch 640 x 400 rows in every slot), so geometry() says 'unrecognized
    OSD geometry' although the helper accepts the ISO picker's 720 x 480."""
    out = bytearray(rec)
    for j in range(6):
        struct.pack_into('<HH', out, 16 * j + 8, 640, 400)
    return bytes(out)


# ---------------------------------------------------------------- menus
# item: (label, values or None, action). action: None (value pop-up), 'page:N' (pop-up, RIGHT on On opens
# page N), 'sid:N' (value is setting SID N), 'blocked:key' (opens a blocked screen), 'off' (greyed, skipped).
TABS = [
    ('Shooting Menu 1', 'cam1', 80, [
        ('Reset', None, 'blocked:reset'),
        ('Picture Mode', ['Natural', 'Vivid', 'Muted', 'Monotone'], None),
        ('Digital Tele-converter', ['Off', 'On'], None),
        ('Metering', ['ESP', 'Center', 'Spot'], None),
        ('AF Illuminator', ['On', 'Off'], None)]),
    ('Shooting Menu 2', 'cam2', 81, [
        ('Image Stabilizer', ['S-IS On', 'S-IS Off'], None),
        ('Elec. Zoom Speed', ['Normal', 'High', 'Low'], None),   # on this tab [camera]
        ('Flash Comp.', ['±0.0', '+0.3', '-0.3'], None),
        ('Bracketing', ['Off', 'On'], 'page:27'),
        ('Multiple Exposure', ['Off'], 'off'),
        ('Intrvl. Sh./Time Lapse', ['Off', 'On'], None),
        ('Anti-Shock/Silent', ['Off', 'Silent'], None),          # MOCK: a sub-page on the camera
        ('RC Mode', ['Off', 'On'], None)]),
    ('Video Menu', 'video', 82, [
        ('Movie Mic', ['On', 'Off'], None),
        ('Recording Volume', ['0'], None),
        ('Movie AF Mode', ['C-AF', 'S-AF', 'MF'], None),
        ('Movie Image Stabilizer', ['M-IS1', 'M-IS2', 'Off'], None),
        ('Movie Elec. Zoom Speed', ['Normal', 'High', 'Low'], None),
        ('Video Frame Rate', ['30p', '25p', '24p'], None),
        ('Video Bit Rate', ['Fine', 'Super Fine', 'Normal'], None)]),
    ('Playback Menu', 'play', 83, [
        ('Slideshow', ['Start'], None),
        ('Rotate', ['On', 'Off'], None),
        ('Edit', None, 'blocked:erase'),
        ('Print Order', None, 'blocked:erase'),
        ('Reset Protect', ['No', 'Yes'], None),
        ('Reset share Order', None, 'blocked:reset'),
        ('Device Connection', None, 'blocked:pairing')]),
    ('Custom Menu', 'gear', 84, [                                # each opens a sub-page on the camera
        ('A. AF/MF', ['Open'], None),
        ('B. Button/Dial', ['Open'], None),
        ('C1. Disp/Beep/PC', ['Open'], None),
        ('C2. Disp/Beep/PC', ['Open'], None),
        ('D1. Exp/ISO/BULB', ['Open'], None),
        ('D2. Exp/ISO/BULB', ['Open'], None),
        ('E. Flash Custom', ['Open'], None),
        ('F. Quality/WB/Color', ['Open'], None),
        ('G. Record', ['Open'], None),
        ('H. Utility', ['Open'], None)]),
    ('Setup Menu', 'wrench', 86, [
        ('Card Setup', None, 'blocked:card_setup'),
        ('Date/Time Setting', ['2026.12.15'], None),
        ('Language', ['English'], None),
        ('Monitor Adjust', ['0'], None),
        ('Rec View', ['0.5 sec', 'Off', '1 sec'], None),
        ('Wi-Fi/Bluetooth Settings', None, 'blocked:pairing'),
        ('Firmware', None, 'blocked:firmware')]),
]
SUBPAGES = {
    27: ('Bracketing', [('Focus BKT', ['Off', 'On'], 'page:139')]),
    139: ('Focus BKT', [                                           # MOCK: rows of the Focus BKT settings page
        ('Set number of shots', ['3', '5', '10', '15'], None),
        ('Set focus differential', [str(i) for i in range(1, 11)], 'sid:865'),
        ('Flash Charge Time', ['0sec', '0.5sec', '1sec'], None),
        ('Focus Stacking', ['Off', 'On'], 'sid:658')]),
}

# the mock shares with the camera; other mock rows use their index (MOCK).
ROW_IDS = {(80, 0): 10003, (80, 1): 111, (80, 2): 34, (80, 3): 1, (80, 4): 1038,
           (81, 0): 157, (81, 1): 650, (81, 2): 17, (81, 3): 605, (81, 4): 267, (81, 5): 478, (81, 6): 5011, (81, 7): 180,
           **{(82, i): x for i, x in enumerate((102, 652, 291, 826, 651, 1441, 1442))},
           **{(83, i): x for i, x in enumerate((3270, 89, 3252, 3239, 3321, 3554, 3551))},
           **{(84, i): x for i, x in enumerate((3324, 3325, 3326, 5067, 3327, 5068, 3328, 3329, 3330, 3332))},
           (86, 0): 5099, (86, 1): 20, (86, 2): 3009, (86, 3): 31, (86, 4): 19, (86, 5): 5008, (86, 6): 3290,
           (27, 0): 860, (139, 0): 862, (139, 1): 865, (139, 2): 1086, (139, 3): 658}
BLOCKED_TEXT = {
    'card_setup': ('Card Setup', ['All Erase', 'Format']),
    'reset': ('Reset', ['Basic', 'Full']),
    'pairing': ('Wi-Fi/Bluetooth Settings', ['Wireless Connection', 'Connection Password', 'Reset Settings']),
    'firmware': ('Firmware', ['Body  Version 1.10', 'Lens  Version 1.0']),
    'erase': ('Erase All', ['Yes', 'No']),
}

# ---------------------------------------------------------------- raw settings (MOCK encodings)
APERTURES = [14, 20, 28, 40, 56, 80, 110, 160, 220]                 # f-number x 10
SHUTTERS = [15, 30, 60, 125, 250, 500, 1000, 2000, 4000]            # 1/x s
SCP_ITEMS = [('ISO', ['AUTO', '200', '400', '800', '1600']), ('WB', ['AUTO', '5300K', '7500K', '3000K']),
             ('Drive', ['Single', 'Seq L', 'Seq H', 'Self 12s']), ('AF', ['S-AF', 'C-AF', 'MF']),
             ('Picture', ['Natural', 'Vivid', 'Muted', 'Monotone']), ('Metering', ['ESP', 'Center', 'Spot'])]

# ---------------------------------------------------------------- drawing
BG = (11, 11, 11, 255)
HL = (212, 255, 0, 255)
WHITE = (255, 255, 255, 255)
GREY = (170, 170, 170, 255)
DIM = (85, 85, 85, 255)
INK = (0, 0, 0, 255)
ROW0, PITCH_Y, BAR = 89, 50, 24      # menu rows: first centre, spacing, half bar height (reference screens)
_FONTS = {}


def font(size, bold=False):
    key = (size, bold)
    if key not in _FONTS:
        folder = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
        names = ('segoeuib.ttf', 'arialbd.ttf') if bold else ('segoeui.ttf', 'arial.ttf')
        f = None
        for n in names:
            try:
                f = ImageFont.truetype(os.path.join(folder, n), size)
                break
            except OSError:
                continue
        _FONTS[key] = f or ImageFont.load_default()
    return _FONTS[key]


def text(d, xy, s, size=24, fill=WHITE, anchor='la', bold=False):
    d.text(xy, s, font=font(size, bold), fill=fill, anchor=anchor)


def text_width(s, size=24, bold=False):
    return font(size, bold).getlength(s)


def _scene(seed):
    """A small procedural landscape for the mock JPEGs."""
    img = Image.new('RGB', (320, 213))
    d = ImageDraw.Draw(img)
    for y in range(213):
        k = min(1.0, y / 140.0)
        d.line((0, y, 320, y), fill=tuple(int(a + (b - a) * k) for a, b in zip((40, 86, 160), (238, 190, 140))))
    d.ellipse((230 - seed % 40, 50, 254 - seed % 40, 74), fill=(255, 244, 214))
    hills = [(x, 140 + 12 * math.sin(x / 40.0 + seed)) for x in range(0, 330, 6)]
    d.polygon(hills + [(320, 213), (0, 213)], fill=(44, 78, 52))
    d.ellipse((60, 110, 100, 150), fill=(30, 62, 38))
    return img.filter(ImageFilter.SMOOTH)


def _jpeg(seed, label):
    img = _scene(seed)
    ImageDraw.Draw(img).text((8, 6), label, fill=(255, 255, 255))
    out = io.BytesIO()
    img.save(out, 'JPEG', quality=80)
    return out.getvalue()


def exact_sleep(d):
    """time.sleep() rounds short waits up to the Windows timer tick (about 15 ms): sleep the bulk, spin the rest, so
    lv_delay = (0.005, ...) really costs 5 ms (as sim._sleep does for the USB model)."""
    end = time.perf_counter() + d
    if d > 0.02:
        time.sleep(d - 0.017)
    while time.perf_counter() < end:
        pass


class MockCamera:
    """The camera firmware's side of the receipt protocol, plus a screen state machine and its OSD."""

    MARKER = {'U5': 0x55350000}   # the first marker in firmware-versions.json
    LV3_TAGS = (0x98, 0x6C, 0x40, 0x14, 0xE8)       # contexts some cameras put in the low byte of a frame ID
    LV_COLUMN, LV_VTABLE = 0x6110A2C0, 0x60F7B3A8   # MOCK values for the menu diagnostics (words 33/34)
    SCP_IDLE = 8.0                                  # camera: the panel Fn opened closed itself within 9 s
    ISO_OPEN = 1.4                                  # camera: 0406 (key reply) to 0202 took about 1.4 s
    BODY_MENU_LAG = None    # opt-in, e.g. 0.15 (MOCK of the camera's order): a body MENU on a held 0108 drops word 38
    #   first and draws the menu this many s later. None: the menu opens at once.
    BODY_MENU_DRAW = None   # opt-in, e.g. 0.4 (as seen on the camera): a body MENU shows 1101 while the
    #   camera draws its menu, every snap there tearing ("display flipped during capture"), then 1102 this many s later
    DIAL_INFO = None        # opt-in, e.g. 0.8 (as seen on the camera): a body dial turn on a held 0108 opens the
    #   expanded info display, release word 38 at 0 until it times out this many s after the last click (camera:
    #   0.03-17.9 s); the screen stays 0108
    HALF_SETTLE = 0.2       # after a half press is let go: word 49 reads 5101 and other buttons are ignored (camera: 0.1 to 0.4 s)
    MENU_EXIT_0104 = None   # opt-in, e.g. 0.3: MENU closing the menu on the body passes through
    #   0104 with release word 38 at 0 (hold 1, word 4 = 2, gate 0) for this many s before 0108 with release 1

    def __init__(self, profile='U5', gen=7, menu_memory='fresh', clock=time.monotonic, records=False, na_words=()):
        # records=False (default): selector 17 is refused and word 20 is 0. records=True: the
        # camera provides photo records. na_words: session-block word numbers that read 0xFFFFFFFF ("not available").
        self.records_on = bool(records)
        self.na_words = frozenset(na_words)
        profile = str(profile).upper()
        assert profile in self.MARKER
        self.lv4 = False                           # True: a pull waits up to 100 ms for a fresh frame
        self.lv_period = 1 / 30.0                  # MOCK: the camera makes a frame this often (not measured)
        # PC-only live view at about 30 fps. MOCK rate. With the rear screen on, the camera's own cap is 15 fps.
        self.pc_fast = False
        # A live request asks for a rate and for both screens or the PC only. Read 15 answers (requested, applied, decided
        # fps, watchdog). MOCK: the camera follows at the next pull, unless inject('lv_fallback').
        self.pc_picker = False
        self.lv_req = self.lv_applied = self.lv_decided = self.lv_clock = 0
        self.lv_both_period = 1 / 15.0
        self.lv_modes = []                         # the offset of every live pull (0 both, 1 PC only), for tests
        self.rear_paused = False
        self._lv_cur_period = None
        self._lv_last_jpeg = None
        self.lv_t0, self.lv_last_k = None, -1
        self.lv_armed = None                       # the hold whose live view is armed (a cold pull misses)
        self.lv_serial = 0                         # the live JPEG admission serial (strictly advancing)
        self.lv_pulls = 0                          # selector-14 reads asked for, misses included
        self.lv_delay = (0.0, 0.0)                 # seconds per pull, (frame, miss); camera: (0.045, 0.6)
        self.menu_opens = 0
        self._lv_base = None
        assert menu_memory in ('fresh', 'recall')
        self.profile, self.menu_memory, self.clock = profile, menu_memory, clock
        self.lock = threading.RLock()
        w = [0] * 56
        w[0], w[1] = MAGIC, gen
        w[37], w[38], w[39] = 0x0105, 0, 2
        w[49] = 0x5100
        self.w = w
        # card: folders, files {path: bytes}, stable MTP handles
        self.storage_id = 0x00010001
        self.total_space = 1 << 30
        self.folders = ['/DCIM', PHOTOS]
        self.blobs = {SAMPLE: _jpeg(1, 'PC150001')}
        self.dates = {SAMPLE: '20261215T120000|20261215T120000'}
        self.handles = {}
        self.last_handles = set()
        self.listed = {}
        self.photos_taken = []
        self.next_file = 2
        # GUI state
        self.half, self.half_until = False, None
        self.info_mode = 0
        self.tab, self.focus, self.rows = 0, 'rail', [0] * len(TABS)
        self.popup = None                   # dict(where='list'|page id, row, choice)
        self.stack = []                     # open sub-pages: dict(page, row, popup_before)
        self.values = {}
        self.values[('tab', 1, 2)] = 0      # Single shot by default (Bracketing Off)
        self.values[('page', 27, 0)] = 0    # Focus BKT Off
        self.scp = 0
        self.scp_values = [0] * len(SCP_ITEMS)
        self.play_index = 0
        self.key_down_at = None
        # raw settings (MOCK encodings; the helper reads them as 16-bit values)
        self.settings = {2: 0, 3: 56, 4: 250, 6: 0, 9: 0, 24: MODES['A'], 111: 1, 290: 0, 658: 0, 865: 5, 3281: 0}
        self.settings.update({3: 1536, 4: 1792, 6: 0})
        self.dial_mode = 'A'                # the physical mode dial
        self.shift = 0
        self.originals = None               # mode, dial and exposure saved at the PC's first change
        self.stalled = False                # gate-63 hand-back stall latched
        self.scp_since = None               # when the Super Control Panel last saw a key
        self.studio_drawn = True            # False: the Studio screen draws on a layer the snap does not read
        self.studio_row = 0
        # OSD double buffer
        self.cur = 0
        self.osd_version = 0
        self._layers = None
        self._rendered_version = -1
        self.dc, self.table, self.records = _geometry_blobs()
        self.records_picker = _picker_records(self.records)
        self.records_bad = _bad_records(self.records)
        self.iso_since = None               # when UP opened the ISO picker (0406 first, then 0202)
        self.body_menu_at = None            # a body MENU on a held 0108: when the menu draws (word 38 is 0 until then)
        self.menu_drawn_at = None           # BODY_MENU_DRAW: when 1101 becomes 1102
        self.menu_exit_at = None            # MENU_EXIT_0104: when 0104 becomes 0108
        self.dial_info_until = None         # DIAL_INFO: when the expanded info display closes (release 1 again)

        self.buffers = {}
        self.palettes = {4: bytes(128), 5: bytes(1024), 6: bytes(128)}
        # Protocol 2 session state (design-omusb-u5-session.md §5)
        self.protocol = 2
        self.body_keys_live = True
        self.body_half = False
        self.body_full = False
        self.body_key_down = False
        self.exposing = False
        self.recording = False
        self.frame_mem_elsewhere = False
        self.save_duration = 0.0
        self.save_start_t = None
        self.save_done_at = None
        self.pending_save = None
        self.session_t0 = self.clock()
        self.last_frame_tick = 0
        self.none_count = 0
        self.none_reason = 0
        self.session_files_saved = 0
        self.session_rec_errors = 0
        self.photo_ring_cap = 8
        self.photo_records = []
        self.mem_baseline = {13: 0x00010001, 14: 0, 15: 0, 16: 0, 17: 0, 18: 0, 19: 0}
        self.mem = dict(self.mem_baseline)
        self.watchdog_seen = self.clock()
        self.session_reads = 0
        self.shoot_actions = 0
        self.turning_down = None
        # fault injection and tallies
        self.inj = {}
        self.busy = []
        self.sent = []
        self.events = []

    # ------------------------------------------------------------ handy views (tests and the page)
    @property
    def held(self):
        return bool(self.w[9])

    @property
    def sequence(self):
        return self.w[2]

    @property
    def generation(self):
        return self.w[1]

    @property
    def screen(self):
        return self.w[37]

    @property
    def page_word(self):
        return self.w[32]

    @property
    def recover_count(self):
        return self.w[40]

    @property
    def keys(self):
        code = self.w[19] >> 16
        return {CODE_NAME.get(code, '%04X' % code): True} if code else {}

    @property
    def mode(self):
        return MODE_NAMES.get(self.settings[24], '?')

    @property
    def photos(self):
        return list(self.photos_taken)

    def actions(self):
        return [line for line in self.sent if line.startswith('A ')]

    def page_name(self):
        sc = self.w[37]
        if sc in (SID['menu'], SID['body_menu']):
            if self.stack:
                top = self.stack[-1]
                return 'menu/page%d/%d%s' % (top['page'], top['row'], '/popup' if self.popup else '')
            t = TABS[self.tab]
            return 'menu/%s/%s%s' % (t[1], 'rail' if self.focus == 'rail' else self.rows[self.tab],
                                      '/popup' if self.popup else '')
        for k, v in SID.items():
            if v == sc:
                return k
        return 'unknown'

    # ------------------------------------------------------------ the pipe
    def request(self, line, folder=None):
        with self.lock:
            self.sent.append(line if not line.startswith('X ') else line)
            if self.inj.get('lost'):
                raise RuntimeError('WPD session ended. No command retried.')
            if self.inj.get('nolive'):              # the camera's answer after a lever cycle with the cable in
                raise RuntimeError("ERROR incomplete or ambiguous WPD result ['STATUS 00000000 ']")
            cut = self.inj.get('wpd_cut')
            if cut is not None and line.split()[:2] == ['X', '15'] and time.monotonic() >= cut:
                del self.inj['wpd_cut']             # one empty answer to the live decision read
                raise RuntimeError('ERROR incomplete or ambiguous WPD result []')
            self._tick()
            cmd = line.split()
            if cmd[0] == 'S':
                return [self._status_line()]
            if cmd[0] == 'A':
                return self._act(*map(int, cmd[1:]))
            if cmd[0] == 'L':
                return self._listing()
            if cmd[0] == 'H':
                return self._handles()
            if cmd[0] == 'O':
                return self._object_infos(cmd[1:])
            if cmd[0] == 'G':
                return self._transfer(cmd[1], int(cmd[2]), folder, save=True)
            if cmd[0] == 'V':
                return self._transfer(cmd[1], int(cmd[2]), folder, save=False)
            if cmd[0] == 'X':
                sel_id = int(cmd[1])
                if sel_id <= 13 and (self.w[4] == 3 or self.exposing):
                    return ['BUSY 00002019']
                if sel_id == 14 and self.inj.get('lv_fail'):    # the camera's 2019/2002 on a live pull
                    return ['ERROR %s' % ('00002002' if self.inj['lv_fail'] == 2002 else '00002019')]
                if sel_id == 14:
                    off = int(cmd[3])
                    if self.pc_picker:
                        if off not in LIVE_CODES:
                            raise RuntimeError('ERROR invalid live-view window (offset %d)' % off)
                        self._lv_adopt(off)
                    elif off not in (0, 1) or (off == 1 and not self.pc_fast):
                        raise RuntimeError('ERROR invalid live-view window (offset %d)' % off)
                    self.lv_modes.append(off)
                    self.rear_paused = bool(off & 1)
                    self.lv_pulls += 1
                    every, run = self.inj.get('lv_miss_every'), self.inj.get('lv_miss') or 0
                    empty = bool(run) or bool(every and self.lv_pulls % int(every) == 0) or bool(self.inj.get('empty_frame'))
                    if run:
                        self.inj['lv_miss'] = run - 1
                    if self.inj.pop('press_in_pull', None):
                        self.body_shoot()
                    pic_ok = self._picture_running() and not empty
                    pause = self.lv_delay[1 if not pic_ok else 0]
                    if self.lv4 and pic_ok:
                        pause += self._lv4_wait(self._lv_pull_period(off))
                    if pause:
                        exact_sleep(pause)
                    if not pic_ok:
                        # Protocol 2: "no new frame" is a normal 2001 reply with 16-byte header and JPEG length 0.
                        self.none_count += 1
                        if self.frame_mem_elsewhere:
                            self.none_reason = 2
                        elif self.w[4] == 3 or self.exposing:
                            self.none_reason = 3
                        elif self.w[37] != SID['shooting']:
                            self.none_reason = 4
                        else:
                            self.none_reason = 1
                        hdr = struct.pack('<4I', 0x314A564C, self.w[1], self.lv_serial, 0)
                        return ['PIX ' + hdr.hex()]
                return ['PIX ' + self._screen_read(*map(int, cmd[1:])).hex()]
            raise RuntimeError('ERROR unexpected request ' + line)

    def _tick(self):
        """Firmware-side hold limit, SCP idle timeout, and protocol-2 async save completion."""
        if self.w[4] == 3 and self.save_done_at is not None and self.clock() >= self.save_done_at:
            self._finish_save()
        if self.w[19] >> 16 and self.key_down_at is not None and self.clock() - self.key_down_at >= 10.0:
            self._key_up(self.w[19] >> 16)
            self.w[19] = 0
        if (self.w[37] == SID['scp']
            and self.scp_since is not None
            and not self.w[19] >> 16
            and self.clock() - self.scp_since >= self.SCP_IDLE):
            self._to_shooting()
            self._changed()
        if self.body_menu_at is not None and self.clock() >= self.body_menu_at:
            self.body_menu_at = None
            if self.w[37] == SID['shooting']:
                self._open_menu()
                self.w[37] = SID['body_menu']
                if self.BODY_MENU_DRAW is not None:
                    self.menu_drawn_at = self.clock() + self.BODY_MENU_DRAW
            self._changed()
        if self.menu_drawn_at is not None and self.clock() >= self.menu_drawn_at:
            self.menu_drawn_at = None
            if self.w[37] == SID['body_menu']:
                self.w[37] = SID['menu']        # the menu drawn: 1101 -> 1102 (camera, every body MENU)
            self._changed()
        if self.dial_info_until is not None and self.clock() >= self.dial_info_until:
            self.dial_info_until = None
            if self.w[9] and self.w[37] == SID['shooting'] and self.w[38] == 0:
                self.w[38] = 1                  # the expanded info display timed out: release 1 again
            self._changed()
        if self.menu_exit_at is not None and self.clock() >= self.menu_exit_at:
            self.menu_exit_at = None
            if self.w[37] == 0x0104:
                self._to_shooting()             # 0104 -> 0108, release 1
            self._changed()
        if (self.w[37] == SID['iso_open'] and self.iso_since is not None
                and self.clock() - self.iso_since >= self.ISO_OPEN):
            self.w[37] = SID['iso']
            self._changed()

    def _status_line(self):
        if self.turning_down:                       # as logged on the camera: one look with the request waiting, then the reason
            self.turning_down[1] -= 1
            if not self.turning_down[1]:
                self.w[16], self.w[42:44] = 0, list(self.turning_down[0])
                self.turning_down = None
        w = list(self.w)
        marker = (int(self.inj['older_marker']) << 16) if 'older_marker' in self.inj else self.MARKER[self.profile]
        sel = w[39] | marker
        w[32] = self._word32()
        if w[37] == 0x1102 and w[4] in (2, 4):
            # on an open menu: 31 reason, 33 column, 34 its first word, 45 high byte the cached page (docs/PROTOCOL.md)
            reason = self.inj.get('cursor_unknown') if not w[32] else 0
            reason = 9 if reason is True else int(reason or 0)
            w[31], w[33], w[34] = reason, self.LV_COLUMN, self.LV_VTABLE if reason not in (3, 4) else 0
            w[45] = (self.w[32] & 255) << 24
        elif w[37] == 0x1102 and not w[32] and w[4] in (2, 4):
            w[45] = (self.w[32] & 255) << 24 | 1 << 23     # the remembered page (never used to allow a key)
        if w[9] and w[37] == SID['shooting'] and (self.half or self.body_half or self._half_settling()):
            w[49] = 0x5101
        busy = self.inj.get('lv_busy') or 0
        if busy and w[37] == 0x108 and w[4] in (2, 4):
            w[47] = 1                                       # MOCK: a busy word for a moment (camera: ~0.2 s)
            self.inj['lv_busy'] = busy - 1
        return 'STATUS 00002001 ' + struct.pack('<56I', *(w[:39] + [sel] + w[40:])).hex()

    def _half_settling(self):
        return self.half_until is not None and self.clock() < self.half_until

    def _word32(self):
        """The menu cursor word. inject('cursor_unknown') makes it 0, as the camera does when it can't tell the row."""
        unknown = (bool(self.inj.get('cursor_unknown')))
        if unknown and self.w[37] in (0x1102, 0x1101, 0x0301):
            return 0
        if self.w[37] == 0x1102:
            if getattr(self, 'cursor_gap', 0):
                self.cursor_gap -= 1
                return 0
            return self._cursor_menu_back()
        return self.w[32]

    def _cursor_menu_back(self):
        """The whole cursor word on an open menu, as the camera gives it: the page in the
        low byte, the level next (0 tab, 1 row, 2 inline picker), the row's item ID (level 1) or the option value
        (level 2) in the upper half. Camera receipts: 0x51 tab, 0x025D0151 row 605, 0x00010251 the picker's On,
        0x1B page 27. MOCK: item IDs from ROW_IDS (the menu map for pages 80/81/27/139), else the row index."""
        if self.stack and not self.popup:
            page = self.stack[-1]['page']
            return page                                # camera: 0x1B on page 27 (no row word seen there)
        page = self.stack[-1]['page'] if self.stack else TABS[self.tab][2]
        if self.popup:
            value = self.popup['choice']
            item = ROW_IDS.get((page, self.popup['row']))
            if item not in (None, 605, 860):       # most value lists name their row: page 80 level 2 row 34 [camera, U5f]
                value = item
            return (value & 0xFFFF) << 16 | 2 << 8 | page
        if not self.stack and self.focus == 'rail':
            return page
        row = self._row()
        item = ROW_IDS.get((page, row), row)
        return (item & 0xFFFF) << 16 | 1 << 8 | page

    # ------------------------------------------------------------ MTP list and GetObject
    def _ensure_handles(self):
        for path in self.folders + sorted(self.blobs):
            self.handles.setdefault(path, len(self.handles) + 1)

    def _free_space(self):
        used = sum(((len(b) + 32767) // 32768) * 32768 for b in self.blobs.values())
        return max(0, self.total_space - used)

    def _obj_snapshot(self, path, h):
        parent, name = path.rsplit('/', 1)
        folder = path in self.folders
        fmt = 0x3001 if folder else 0x3801
        size = 0 if folder else len(self.blobs[path])
        ph = self.handles.get(parent, 0)
        date = '-' if folder else self.dates.get(path, '20261217T000000|20261217T000000')
        return (path, fmt, size, ph, date, name, 'OBJ2 %08x %04x %d %08x %s %s' % (h, fmt, size, ph, date, name))

    def _active_by_handle(self):
        self._ensure_handles()
        out = {}
        for path, h in sorted(self.handles.items(), key=lambda item: item[1]):
            if path in self.folders or path in self.blobs:
                out['%08x' % h] = (h, path)
        return out

    def _listing(self):
        active = self._active_by_handle()
        lines = ['STORE %d 0 %08x' % (self._free_space(), self.storage_id)]
        listed = {}
        for hx, (h, path) in active.items():
            snap = self._obj_snapshot(path, h)
            lines.append(snap[6])
            listed[hx] = snap[:6]
        self.last_handles = set(active)
        self.listed = listed
        return lines

    def _handles(self):
        active = self._active_by_handle()
        hlist = list(active.keys())
        self.last_handles = set(hlist)
        self.listed = {k: v for k, v in self.listed.items() if k in self.last_handles}
        lines = ['STORE %d 0 %08x' % (self._free_space(), self.storage_id), 'HANDLES %d' % len(hlist)]
        for i in range(0, len(hlist), 64):
            lines.append('H ' + ' '.join(hlist[i:i + 64]))
        return lines

    def _object_infos(self, req):
        if not req:
            raise RuntimeError('ERROR empty O request')
        active = self._active_by_handle()
        lines = []
        batch = {}
        for hx in req:
            if hx not in self.last_handles or hx not in active:
                raise RuntimeError('ERROR handle not in the last handle set')
            h, path = active[hx]
            snap = self._obj_snapshot(path, h)
            lines.append(snap[6])
            batch[hx] = snap[:6]
        self.listed.update(batch)
        return lines

    def _transfer(self, handle, size, folder, save=True):
        if handle not in self.listed or handle not in self.last_handles:
            raise RuntimeError('ERROR handle not in the last list')
        path, fmt, lsize, ph, date, name = self.listed[handle]
        if fmt == 0x3001 or lsize != size or path not in self.blobs:
            raise RuntimeError('ERROR size differs from the list')
        active = self._active_by_handle()
        if handle not in active or self._obj_snapshot(active[handle][1], active[handle][0])[:6] != self.listed[handle]:
            raise RuntimeError('ERROR ObjectInfo changed since the list')
        data = self.blobs[path]
        if size != len(data) or (fmt == 0x3801 and not (data[:2] == b'\xff\xd8' and data[-2:] == b'\xff\xd9')):
            raise RuntimeError('ERROR copy size or JPEG start/end markers wrong')
        if save:
            (folder / 'received.bin').write_bytes(data)
            return ['GOT %s %d %s' % (handle, size, hashlib.sha256(data).hexdigest())]
        return ['HASH %s %d %s' % (handle, size, hashlib.sha256(data).hexdigest())]

    # ------------------------------------------------------------ actions
    def _refuse(self, gate, observed=0):
        self.w[42], self.w[43] = gate, observed
        return ['ACTION 00002019']

    def _act(self, n, nonce, gen, seq):
        w = self.w
        if gen != w[1]:
            return self._refuse(4)
        if seq != w[2]:
            return self._refuse(5)
        op, arg = n & 255, n >> 8
        if not w[9]:
            if op == 2:                             # op 2 is retired in protocol 2
                return self._refuse(9, 2)
            if not (op == 1 and arg in (0, 1) and w[4] in (0, 7)):
                return self._refuse(10)
            if self.inj.get('debt'):
                return self._refuse(112, self.inj['debt'])
            return self._connect(arg, nonce)
        if self.stalled and n == 5 and nonce == w[3]:
            return self._refuse(113, 0xF628DB36)
        if w[5] and not (n == 5 and nonce == w[3]):
            return self._refuse(7)
        if nonce != w[3]:
            return self._refuse(8)
        if op == 2:                                 # op 2 is retired in protocol 2
            return self._refuse(9, 2)
        if w[4] == 3 and op in (3, 4, 5):           # saving in progress: 2019 until finished
            return self._refuse(83, 1)
        if n in (4, 5) and self.originals and self.dial_mode != self.originals['dial']:
            return self._refuse(126, MODES.get(self.dial_mode, 0))
        if n == 5:
            return self._recover()
        if n == 4 and w[4] == 2:
            if self.inj.pop('stall63', None):
                return self._stall()
            return self._hand_back()
        if n == 3 and w[4] == 2 and w[8] == 3:
            if w[37] != SID['shooting'] or self.exposing or self.body_key_down:
                return self._refuse(73 if self.body_key_down else 76, w[37])
            self.shoot_actions += 1
            if 'turn_down' in self.inj:             # accepted, then turned down by the camera's own check: (gate, observed)
                self.turning_down = [self.inj.pop('turn_down'), 2]
                w[16] = 3
                return self._admit()
            lose = bool(self.inj.pop('lose_shoot_reply', None))
            out = self._begin_shoot(source=1)
            if lose:
                raise RuntimeError('WPD reply lost after shoot')
            return out
        if op < 6 or op > 13:
            return self._refuse(9)
        if self.body_key_down:
            return self._refuse(73, 1)
        return self._control(op, arg)

    def _admit(self):
        self.w[2] = (self.w[2] + 1) & 0xFFFFFFFF
        self.w[42], self.w[43] = 0, 0
        return ['ACTION 00002001']

    def _connect(self, arg, nonce):
        w = self.w
        w[53] = 0
        w[20:24] = [0] * 4
        w[45], w[18], w[49] = 0, 0, 0x5100
        w[3], w[4], w[7], w[8], w[9] = nonce, 2, 4, 3, 1     # protocol 2: leg = 3 while connected
        w[13] = w[1]
        w[37], w[38], w[32] = SID['shooting'], 1, 0
        self.body_keys_live = bool(arg & 1)
        self.body_half = self.body_full = self.body_key_down = False
        self.exposing = self.recording = False
        self.save_start_t = self.save_done_at = self.pending_save = None
        self.session_files_saved = 0
        self.session_rec_errors = 0
        self.photo_records = []
        self.none_count = 0
        self.none_reason = 0
        self.mem = dict(self.mem_baseline)
        self.watchdog_seen = self.clock()
        self.half, self.popup, self.stack = False, None, []
        self.settings[24] = MODES.get(self.dial_mode, self.settings[24])
        self._changed()
        return self._admit()

    def _enter(self, leg, nonce):
        return self._connect(1, nonce)

    def _focus_bracket(self):
        return bool(self.values.get(('tab', 1, 2)) and self.values.get(('page', 27, 0)))

    def _record_photo(self, source, name, data):
        self.session_files_saved += 1
        rec = dict(
            seq=self.session_files_saved,
            source=int(source),
            ftype=1,
            folder=100,
            name=name.rsplit('/', 1)[-1],
            size=len(data),
        )
        self.photo_records.append(rec)
        cap = max(4, min(8, int(self.photo_ring_cap)))
        if len(self.photo_records) > cap:
            self.photo_records = self.photo_records[-cap:]

    def _begin_shoot(self, source=1):
        w = self.w
        if source == 1 and self._focus_bracket():
            n, src_tag = int(SUBPAGES[139][1][0][1][self.values.get(('page', 139, 0), 0)]), 2
        else:
            n, src_tag = 1, 1
        out = self._admit() if source == 1 else ['ACTION 00002001']
        w[4], w[7] = 3, 7                            # phase 3 = saving
        w[46] = 1                                    # media writing = 1 while saving
        self.save_start_t = self.clock()
        self.mem[13] = 0x00020002                    # layout 2 while saving
        self.mem[14] = 1                             # borrowed
        self.mem[15] = (1 << 16) | 2                 # 1 unit transiently out during save
        self.mem[19] = 1                             # lock 0x201 held transiently during save
        self.pending_save = dict(source=source, n=n, src_tag=src_tag)
        if self.inj.get('save_stuck'):
            self.save_done_at = float('inf')
        else:
            dur = float(self.inj.get('save_duration') if 'save_duration' in self.inj else self.save_duration)
            if dur > 0:
                self.save_done_at = self.clock() + dur
            else:
                self._finish_save()
        self._changed()
        return out

    def _finish_save(self):
        w = self.w
        info = self.pending_save or dict(source=1, n=1, src_tag=1)
        self.pending_save = None
        self.save_done_at = None
        self.save_start_t = None
        source, n, src_tag = info['source'], info['n'], info['src_tag']
        short = self.inj.pop('short', None)
        saved = max(0, n - 1) if short else n
        for i in range(saved):
            name = '%s/PC18%04d.JPG' % (PHOTOS, self.next_file)
            tag = 'PC' if source == 1 else 'BODY'
            data = _jpeg(self.next_file, 'PC18%04d %s %d/%d' % (self.next_file, tag, i + 1, n))
            self.blobs[name] = data
            self.dates[name] = '20261218T1100%02d|20261218T1100%02d' % (self.next_file % 60, self.next_file % 60)
            self.photos_taken.append(name)
            self._record_photo(source, name, data)
            self.next_file += 1
        self.play_index = len(self.photos_taken) - 1
        # Protocol 2: phase returns 3 -> 2, counters accumulate across the session.
        w[4], w[7] = 2, 9
        w[46] = 0
        w[53] = 1 | (src_tag << 8) | (n << 16)
        w[20] += saved
        w[21] += saved
        w[22] += 1
        if self.inj.get('mem_leak'):
            self.mem[13] = self.mem_baseline[13]
            self.mem[14] = 0
            self.mem[15] = (0 << 16) | 1             # simulated leaked unit for session-table test
            self.mem[19] = 0
        else:
            self.mem = dict(self.mem_baseline)
        self._changed()

    def _shoot(self):
        return self._begin_shoot(source=1)

    def _restore(self):
        """Puts the original exposure back on hand-back."""
        if self.originals:
            for k, v in self.originals['settings'].items():
                self.settings[k] = v
            self.originals = None

    def _stall(self):
        """The hand-back stall (about 1 in 14 on the camera): admitted, then fault 63 latches with the hold
        kept and a black live view; recover is refused at gate 113 until the cable is unplugged."""
        out = self._admit()
        self.w[5], self.w[6] = 63, 1
        self.stalled = True
        self._changed()
        return out

    def _hand_back(self):
        w = self.w
        out = self._admit()
        self._restore()
        self._to_mtp()
        w[45], w[18] = 1 << 12, w[3]
        w[4], w[7], w[8], w[9] = 7, 18, 0, 0         # protocol 2: phase 7 = returned, leg 0, hold 0
        self.body_half = self.body_full = self.body_key_down = False
        return out

    def _to_mtp(self):
        w = self.w
        if w[19] >> 16:
            self._key_up(w[19] >> 16)
        w[19] = 0
        w[37], w[38], w[32] = SID['mtp'], 0, 0
        self.half, self.popup, self.stack = False, None, []
        self.settings[24] = MODES.get(self.dial_mode, self.settings[24])
        self._changed()

    def _recover(self):
        w = self.w
        gate = self.busy.pop(0) if self.busy else 0
        if gate == 6:
            return self._refuse(6)
        w[2] = (w[2] + 1) & 0xFFFFFFFF
        w[42], w[43] = gate, (1 if gate else 0)
        if not gate:
            self._restore()
            self._to_mtp()
            w[4:8] = [7, 0, 0, 18]                   # protocol 2: returned (phase 7)
            w[8], w[9], w[18], w[30] = 0, 0, w[3], 0
            w[37:40] = [SID['mtp'], 0, 2]
            w[40] += 1
            w[45] = 1 << 12
            w[49] = 0x5100
            self.body_half = self.body_full = self.body_key_down = False
        return ['ACTION 00002001']

    # ------------------------------------------------------------ control ops
    def _control(self, op, arg):
        w = self.w
        gate = self.inj.pop('refuse_action', None)
        if gate:
            return self._refuse(gate)
        if op in (6, 8, 9) and self.originals:      # a setting was changed with `set`: no buttons or dials until hand back
            return self._refuse(116, self.originals['sid'])
        if op == 6:                                 # key down
            if w[19] >> 16:
                return self._refuse(115, w[19] >> 16)
            if not helper_permitted(w[37], self._word32(), arg):
                return self._refuse(117 if w[37] in (0x1102, 0x1101, 0x0301) else 116, w[37])
            out = self._admit()
            w[19] = arg << 16
            self.key_down_at = self.clock()
            self._key_down(arg)
            w[43] = arg
            return out
        if op in (7, 13):                           # key up, manual release
            code = w[19] >> 16
            out = self._admit()
            if code:
                self._key_up(code)
            w[19] = 0
            return out
        if op in (8, 9):                            # dials: arg = n + 5
            n = arg - 5
            if not 1 <= abs(n) <= 5:
                return self._refuse(114, arg)
            if w[37] not in (0x0108, 0x0403):
                return self._refuse(116, w[37])
            out = self._admit()
            for _ in range(abs(n)):
                self._dial_step('front' if op == 8 else 'rear', 1 if n > 0 else -1)
            self._changed()
            w[43] = arg
            return out
        if op == 10:                                # get
            if arg not in self.settings:
                return self._refuse(114, arg)
            out = self._admit()
            w[43] = self.settings[arg] & 0xFFFF
            return out
        if op == 11:                                # set: arg = SID + (VALUE << 16)
            sid, value = arg & 0xFFFF, arg >> 16
            if sid in EXPOSURE:       # VALUE is the one-based table index
                return self._set_exposure(sid, value)
            return self._refuse(121, sid)
        if op == 12:                                # mode: always refused
            out = self._admit()
            w[42], w[43] = 120, self.settings[24]
            return out
        return self._refuse(114, op)


    # ------------------------------------------------------------ changing settings
    def _write_gate(self):
        """New writes need a ready held phase 2 on the shooting screen, an ordinary P/A/S/M mode and the physical
        dial where it was (docs/PROTOCOL.md)."""
        w = self.w
        if w[37] != SID['shooting']:
            return self._refuse(116, w[37])
        if w[4] != 2 or self.settings[24] not in (3, 4, 5, 6):
            return self._refuse(120, w[4])
        if self.originals and self.dial_mode != self.originals['dial']:
            return self._refuse(126, MODES.get(self.dial_mode, 0))
        return None

    def _save_originals(self, sid):
        if self.originals is None:
            self.originals = dict(sid=sid, dial=self.dial_mode,
                                  settings={k: self.settings[k] for k in (24, 3, 4, 6)})

    def _set_exposure(self, sid, index):
        table = sorted(EXPOSURE[sid].items(), key=lambda kv: kv[1][0])
        if not 1 <= index <= len(table):
            return self._refuse(122, index)
        bad = self._write_gate()
        if bad:
            return bad
        self._save_originals(sid)
        prop, (_, scalar) = table[index - 1]
        out = self._admit()
        if self.inj.pop('mismatch', None):          # the camera kept the old value: the helper refuses, no retry
            self.w[43] = self._scalar(sid)
            return out
        self.settings[sid] = (0 if prop == 65535 else prop) if sid == 6 else scalar
        self.w[43] = scalar
        self._changed()
        return out

    def _scalar(self, sid):
        """The raw write-readback scalar the camera reports in word 43 for the current value."""
        v = self.settings[sid]
        if sid == 6:
            return EXPOSURE[6].get(v or 65535, (0, 0))[1]
        return v & 0xFFFF

    # ------------------------------------------------------------ the GUI
    def _changed(self):
        self.osd_version += 1

    def _key_down(self, code):
        name = CODE_NAME.get(code)
        sc = self.w[37]
        if name == 'S1':
            if sc == SID['shooting']:
                self.half = True
            elif sc != SID['mtp']:
                self._to_shooting()
        elif sc == SID['shooting'] and self._half_settling():
            pass                                # pressed too soon after a half press: the camera can ignore it
        elif sc == SID['shooting']:
            self._shooting_key(name)
        elif sc in (SID['menu'], SID['body_menu']):
            self._menu_key(name)
        elif sc == SID['scp']:
            self._scp_key(name)
        elif sc in (SID['noimage'], SID['playback'], SID['playinfo']):
            self._play_key(name)
        elif sc in (SID['iso_open'], SID['iso']) and name in ('OK', 'MENU'):
            self._to_shooting()                 # MOCK: OK picks the ISO and closes, MENU backs out (camera keys only)
        self._changed()

    def _key_up(self, code):
        if CODE_NAME.get(code) == 'S1':
            self.half_until = self.clock() + self.HALF_SETTLE
            if self.half:
                self.half = False
                self._changed()
        self.key_down_at = None

    def _to_shooting(self):
        self.w[37], self.w[32] = SID['shooting'], 0
        if self.w[9]:
            self.w[38] = 1                            # held on the shooting screen: the release word is back
        self.popup, self.stack, self.half = None, [], False

    def _open_menu(self):
        if self.menu_memory == 'fresh':        # Shooting Menu 1, tab rail selected
            self.tab, self.focus, self.rows = 0, 'rail', [0] * len(TABS)
        self.popup, self.stack = None, []
        self.w[37], self.w[32] = SID['menu'], TABS[self.tab][2]
        # camera: only the first menu open of a session read correctly; a later open gave reason 5
        # (page mismatch, page cache 0) even on the Shooting Menu 1 tab with the tab column highlighted. MOCK of that,
        # with menu_memory='recall' only: every open after the first reads unknown until the menu closes.
        self.menu_opens += 1

    def _shooting_key(self, name):
        if name == 'FN':
            self.w[37] = SID['scp']
            self.scp_since = self.clock()
        elif name == 'AEL':                    # camera: only a lens AF noise, nothing on screen
            self.events.append('AEL: lens AF noise, no screen change')
        elif name == 'MENU':
            self._open_menu()
        elif name == 'INFO':
            self.info_mode = (self.info_mode + 1) % 3
        elif name == 'PLAY':
            self.w[37] = SID['playback'] if self.photos_taken else SID['noimage']
            self.play_index = len(self.photos_taken) - 1
        elif name == 'UP':                     # camera: the ISO key (0406, then the picker 0202)
            self.w[37] = SID['iso_open']
            self.iso_since = self.clock()
        elif name == 'OK':                     # MOCK: OK opens the Super Control Panel
            self.w[37] = SID['scp']
            self.scp_since = self.clock()

    def _scp_key(self, name):
        self.scp_since = self.clock()
        if name in ('OK', 'MENU', 'INFO'):     # MOCK: OK/MENU close the panel
            self._to_shooting()
        elif name in ('LEFT', 'RIGHT'):
            self.scp = (self.scp + (1 if name == 'RIGHT' else -1)) % len(SCP_ITEMS)
        elif name in ('UP', 'DOWN'):
            self.scp = (self.scp + (3 if name == 'DOWN' else -3)) % len(SCP_ITEMS)
        elif name == 'PLAY':
            self.w[37] = SID['playback'] if self.photos_taken else SID['noimage']

    def _play_key(self, name):
        if name == 'PLAY':
            self._to_shooting()
        elif name == 'MENU':
            self._open_menu()
        elif name == 'INFO' and self.w[37] != SID['noimage']:
            self.w[37] = SID['playinfo'] if self.w[37] == SID['playback'] else SID['playback']
        elif name in ('LEFT', 'RIGHT') and self.photos_taken:
            self.play_index = (self.play_index + (1 if name == 'RIGHT' else -1)) % len(self.photos_taken)

    # menu levels: tab rail -> list -> value pop-up -> sub-page -> its pop-up ...
    def _items(self):
        return SUBPAGES[self.stack[-1]['page']][1] if self.stack else TABS[self.tab][3]

    def _row(self):
        return self.stack[-1]['row'] if self.stack else self.rows[self.tab]

    def _set_row(self, r):
        if self.stack:
            self.stack[-1]['row'] = r
        else:
            self.rows[self.tab] = r

    def _value_key(self, row):
        return ('page', self.stack[-1]['page'], row) if self.stack else ('tab', self.tab, row)

    def _value(self, row):
        label, vals, action = self._items()[row]
        if action and action.startswith('sid:'):
            v = self.settings[int(action[4:])]
            return vals.index(str(v)) if str(v) in vals else 0
        return self.values.get(self._value_key(row), 0)

    def _menu_key(self, name):
        self.cursor_gap = 2       # for two reads the row is 0, as while the highlight moves [camera, U5f]
        if name == 'MENU' or name == 'LEFT' and (self.popup or self.stack):
            self._menu_back()
            return
        if self.popup:
            self._popup_key(name)
            return
        if not self.stack and self.focus == 'rail':
            if name in ('UP', 'DOWN'):         # MOCK: the tab rail stops at the ends
                self.tab = max(0, min(len(TABS) - 1, self.tab + (1 if name == 'DOWN' else -1)))
                self.w[32] = TABS[self.tab][2]
            elif name in ('RIGHT', 'OK'):
                self.focus = 'list'
            return
        items = self._items()
        if name in ('UP', 'DOWN'):             # MOCK: lists stop at the ends; greyed rows are skipped
            step = 1 if name == 'DOWN' else -1
            r = self._row() + step
            while 0 <= r < len(items) and items[r][2] == 'off':
                r += step
            if 0 <= r < len(items):
                self._set_row(r)
            elif not self.stack:                # past the end of a tab: on to the next one, as the camera does [camera]
                self.tab = (self.tab + step) % len(TABS)
                rows = TABS[self.tab][3]
                self.rows[self.tab] = 0 if step > 0 else len(rows) - 1
                self.w[32] = TABS[self.tab][2]
        elif name == 'LEFT' and not self.stack:
            self.focus = 'rail'
        elif name in ('RIGHT', 'OK'):
            label, vals, action = items[self._row()]
            if action and action.startswith('blocked:'):
                key = action.split(':', 1)[1]
                self.w[37], self.popup, self.stack = SID[key], None, []
            elif vals and action != 'off':
                self.popup = dict(row=self._row(), choice=self._value(self._row()))

    def _popup_key(self, name):
        p = self.popup
        label, vals, action = self._items()[p['row']]
        if name in ('UP', 'DOWN'):
            p['choice'] = max(0, min(len(vals) - 1, p['choice'] + (1 if name == 'DOWN' else -1)))
        elif name == 'OK':
            self._store(p['row'], p['choice'])
            self.popup = None
        elif name == 'RIGHT':
            if action and action.startswith('page:') and vals[p['choice']] == 'On':
                self._store(p['row'], p['choice'])
                page = int(action[5:])
                self.stack.append(dict(page=page, row=0, popup_before=dict(p)))
                self.popup = None
                self.w[32] = page                  # the cursor page word follows the page that opens
            else:
                self._store(p['row'], p['choice'])
                self.popup = None

    def _store(self, row, choice):
        label, vals, action = self._items()[row]
        if action and action.startswith('sid:'):
            self.settings[int(action[4:])] = int(vals[choice])
        else:
            self.values[self._value_key(row)] = choice

    def _menu_back(self):
        """MENU backs out one level. The cursor page word keeps the last page opened (the reference)."""
        if self.popup:
            self.popup = None
        elif self.stack:
            top = self.stack.pop()
            self.popup = top['popup_before']
        else:
            self._to_shooting()

    def _dial_step(self, which, d):
        sc = self.w[37]
        if sc == SID['scp']:
            name, vals = SCP_ITEMS[self.scp]
            self.scp_values[self.scp] = (self.scp_values[self.scp] + d) % len(vals)
            return
        m = self.mode
        s = self.settings
        if m in ('A', 'S', 'M'):     # step along the release's property tables
            sid = 3 if m == 'A' or (m == 'M' and which == 'front') else 4
            raws = [sc for _, (_, sc) in sorted(EXPOSURE[sid].items(), key=lambda kv: kv[1][0])]
            signed = lambda x: x - 0x10000 if x >= 0x8000 else x   # long shutter raws are negative 16-bit
            cur = min(range(len(raws)), key=lambda i: abs(signed(raws[i]) - signed(s[sid])))
            s[sid] = raws[max(0, min(len(raws) - 1, cur + d))]
            return
        if which == 'front' and m not in ('M',):
            s[2] = max(-9, min(9, self._ev() + d)) & 0xFFFF
        elif m == 'P':
            self.shift = max(-3, min(3, self.shift + d))
        elif m == 'A' or (m == 'M' and which == 'front'):
            i = APERTURES.index(s[3]) if s[3] in APERTURES else 4
            s[3] = APERTURES[max(0, min(len(APERTURES) - 1, i + d))]
        elif m in ('S', 'M'):
            i = SHUTTERS.index(s[4]) if s[4] in SHUTTERS else 4
            s[4] = SHUTTERS[max(0, min(len(SHUTTERS) - 1, i + d))]

    def _ev(self):
        v = self.settings[2]
        return v - 0x10000 if v & 0x8000 else v

    def _aperture_text(self):
        """The camera's text: F8.0 for 1536 and F4.5 for 1113 (camera-seen); others the Av estimate (MOCK)."""
        return f_text(aperture_estimate(self.settings[3]))

    def _shutter_text(self):
        raw = self.settings[4]
        prop = next((pv for pv, (_, sc) in EXPOSURE[4].items() if sc == raw), None)
        if prop is None:
            return '?'
        label = property_label(4, prop)
        return label[2:] if label.startswith('1/') else label

    def exposure(self):
        """(shutter text, aperture text, ev text) as shown on the shooting screen."""
        return self._shutter_text(), self._aperture_text(), '0.0' if not self._ev() else '%+.1f' % (self._ev() / 3.0)

    # ------------------------------------------------------------ live view & protocol 2 session/photo selectors
    def _picture_running(self):
        w = self.w
        # The camera goes on making pictures while it saves and records (seen on the camera), and while an arrow
        # screen (ISO, focus points) is open over them [camera, U5e: picture_running set, no reason given].
        return bool(w[9] and w[4] in (2, 3) and (w[37] == SID['shooting'] or w[37] in LIVE)
                    and not self.exposing and not self.frame_mem_elsewhere
                    and not self.inj.get('no_picture'))

    def _tick_us(self, t=None):
        now = self.clock() if t is None else t
        return int(max(0.0, (now - self.session_t0) * 1e6)) & 0x3FFFFFFF   # the camera's 30-bit microsecond clock

    def _session_block(self):
        """Selector 16: 128 bytes (32 x u32). Readable in every state of a connected session; renews watchdog."""
        self.watchdog_seen = self.clock()
        self.session_reads += 1
        w = self.w
        pic_on = self._picture_running()
        flags = (
            (1 if w[9] else 0)
            | ((1 if self.body_keys_live else 0) << 1)
            | ((1 if pic_on else 0) << 2)
            | ((1 if w[4] == 3 else 0) << 3)
            | ((1 if (self.half or self.body_half) else 0) << 4)
            | ((1 if self.body_full else 0) << 5)
            | ((1 if self.recording else 0) << 6)
            | ((1 if self.exposing else 0) << 7)
            | ((1 if self.frame_mem_elsewhere else 0) << 8)
        )
        tick_now = max(1, self._tick_us())
        save_tick = (max(1, self._tick_us(self.save_start_t))
                     if (w[4] == 3 and self.save_start_t is not None) else 0)
        word3 = ((w[38] & 0xFFFF) << 16) | (w[37] & 0xFFFF)
        word4 = (self.lv_req & 0xFF) | ((self.lv_applied & 0xFF) << 8) | ((self.lv_decided & 0xFF) << 16)
        words = [
            0x324C5045,                              # 0: "EPL2"
            w[1] & 0xFFFFFFFF,                       # 1: generation
            flags & 0xFFFFFFFF,                      # 2: flags
            word3 & 0xFFFFFFFF,                      # 3: screen (low) | release (high)
            word4 & 0xFFFFFFFF,                      # 4: picker req, applied, decided_fps, 0
            self.lv_serial & 0xFFFFFFFF,             # 5: frames published
            self.none_count & 0xFFFFFFFF,            # 6: "none" count
            self.none_reason & 0xFFFFFFFF,           # 7: last "none" reason
            self.last_frame_tick & 0xFFFFFFFF,       # 8: tick of last published frame
            tick_now & 0xFFFFFFFF,                   # 9: tick now
            self.session_files_saved & 0xFFFFFFFF,   # 10: files saved this session (either side)
            save_tick & 0xFFFFFFFF,                  # 11: tick when current save started, 0 if none
            self.session_rec_errors & 0xFFFFFFFF,    # 12: recording errors
            self.mem[13] & 0xFFFFFFFF,               # 13: memory layout wanted/in use
            self.mem[14] & 0xFFFFFFFF,               # 14: memory flags (borrowed/closed)
            self.mem[15] & 0xFFFFFFFF,               # 15: layout 1 taken/returned
            self.mem[16] & 0xFFFFFFFF,               # 16: layout 2 taken/returned
            self.mem[17] & 0xFFFFFFFF,               # 17: raw 62236EA8
            self.mem[18] & 0xFF,                     # 18: byte 6224B4CE
            self.mem[19] & 0xFFFFFFFF,               # 19: lock 0x201 byte
            (len(self.photo_records) if self.records_on else 0) & 0xFFFFFFFF,    # 20: photo records available in selector 17
        ] + [0] * 11
        for n in self.na_words:
            words[n] = 0xFFFFFFFF
        return struct.pack('<32I', *words)

    def _photo_records_blob(self):
        """Selector 17: 256 bytes (8 x 32 bytes, newest last; unused slots zero)."""
        out = bytearray(256)
        recs = self.photo_records[-8:]
        for idx, rec in enumerate(recs):
            raw_name = rec['name'].encode('ascii', 'ignore')[:12].ljust(12, b'\x00')
            struct.pack_into('<IBBH12sI8s', out, idx * 32,
                             rec['seq'] & 0xFFFFFFFF,
                             rec['source'] & 0xFF,
                             rec['ftype'] & 0xFF,
                             rec['folder'] & 0xFFFF,
                             raw_name,
                             rec['size'] & 0xFFFFFFFF,
                             b'\x00' * 8)
        return bytes(out)

    def _lv_adopt(self, code):
        """Protocol 2: no fallback to Auto and no watchdog error count."""
        self.lv_req = code
        self.lv_clock = 0
        self.lv_applied = code
        self.lv_decided = code // 2 or (30 if code & 1 else 15)

    def _lv_pull_period(self, off):
        if self.pc_picker:
            return 1.0 / (self.lv_decided or 15)
        return self.lv_period if off == 1 else self.lv_both_period

    def _lv4_wait(self, period=None):
        """MOCK: the camera makes a frame every lv_period. A pull that finds a frame
        newer than the last one it got returns at once; otherwise it waits for the next one (the camera waits at most
        100 ms, then replies empty: never at the mock's 30/s)."""
        now = time.perf_counter()
        period = period or self.lv_period
        if self.lv_t0 is None or period != self._lv_cur_period:
            self.lv_t0, self.lv_last_k, self._lv_cur_period = now, -1, period
        k = int((now - self.lv_t0) / period)
        wait = 0.0
        if k <= self.lv_last_k:
            k = self.lv_last_k + 1
            wait = self.lv_t0 + k * period - now
        self.lv_last_k = k
        return min(max(wait, 0.0), 0.1)

    def _live_jpeg(self):
        """16 bytes LVJ1, generation, admission serial, n; then exactly n JPEG bytes (640x480).
        MOCK picture: the mock landscape with a sweeping marker and the serial, so every frame decodes differently."""
        if self._lv_base is None:
            self._lv_base = _scene(3).resize((640, 480))
        self.lv_serial += 1
        self.last_frame_tick = max(1, self._tick_us())
        ident = self.lv_serial
        repeat = self.inj.get('lv_repeat') or 0
        if repeat and self._lv_last_jpeg is not None:  # the same picture again under a new serial
            self.inj['lv_repeat'] = repeat - 1
            data = self._lv_last_jpeg
            return struct.pack('<4I', 0x314A564C, self.w[1], ident, len(data)) + data
        img = self._lv_base.copy()
        d = ImageDraw.Draw(img)
        x = 40 + (self.lv_serial * 23) % 560
        d.ellipse((x, 300, x + 40, 340), fill=(240, 96, 40))
        d.text((16, 372), 'MOCK live view #%d' % self.lv_serial, fill=(255, 255, 255), font=font(18))
        out = io.BytesIO()
        img.save(out, 'JPEG', quality=72)
        data = out.getvalue()
        self._lv_last_jpeg = data
        return struct.pack('<4I', 0x314A564C, self.w[1], ident, len(data)) + data

    # ------------------------------------------------------------ OSD reads (selector 0..13)
    def _screen_read(self, i, g, o, n):
        if g != self.w[1]:
            raise RuntimeError('ERROR screen generation')
        if i == 16:                                     # protocol 2: session block (128 bytes)
            return self._session_block()[o:o + n]
        if i == 17:                                     # protocol 2: photo records (256 bytes)
            if not self.records_on:
                raise RuntimeError('ERROR selector 17 is not provided by this camera build')
            return self._photo_records_blob()[o:o + n]
        if i == 15:                                     # the live decision word
            if not self.pc_picker:
                raise RuntimeError('ERROR selector 15 is not in this build')
            return bytes((self.lv_req, self.lv_applied, self.lv_decided, self.lv_clock))[o:o + n]
        if i == 14:
            data = self._live_jpeg()
            if self.inj.pop('lv_flip', None):        # a camera button mid-pull: the screen moves under the read
                self.physical('MENU')
            return data
        if i >= 8 and self.inj.get('snap_race'):         # a button pressed on the camera during the capture
            target = self.inj.pop('snap_race')
            target = 'scp' if target is True else target
            self.w[37], self.w[32] = SID[target], 0
            if target == 'scp':
                self.scp_since = self.clock()
            self._changed()
        if i >= 8 and (self.inj.get('torn') or self.menu_drawn_at is not None and self.w[37] == SID['body_menu']):
            # the picture redraws during every pixel read, nothing else moves (also 1101 while the menu draws)
            self._changed()
        self._render_if_needed()
        if i == 0:
            return struct.pack('<BBHI', self.cur, 0, 0, self.w[37])
        if i in (1, 2, 3, 7):
            records = (self.records_picker if self.w[37] in (SID['iso_open'], SID['iso']) or self.inj.get('osd_geometry')
                       else self.records)
            if self.inj.get('osd_bad') and self.w[37] in self.inj['osd_bad']:
                records = self.records_bad            # MOCK: a geometry every helper rejects, on the chosen screens
            blob = {1: self.dc, 2: self.table, 3: records, 7: bytes(12)}[i]
            return blob[o:o + n]
        if i in (4, 5, 6):
            return self.palettes[i][o:o + n]
        buf = self.buffers.get(i - 8)
        if buf is None:
            buf = bytes(PITCH * ROWS)
        return buf[o:o + n]

    def _render_if_needed(self):
        if self._rendered_version == self.osd_version:
            return
        rgba = self.render()
        index, palette = _indexed(rgba)
        self.cur ^= 1                                   # a new frame: flip, then fill the buffer read next
        back = self.cur ^ 1
        blank = bytes(PITCH * ROWS)
        for layer in range(3):
            self.buffers[2 * layer + back] = index if layer == 1 else blank
        self.palettes[5] = palette
        self._rendered_version = self.osd_version

    def frame_key(self):
        self._render_if_needed()
        return self.cur

    # ------------------------------------------------------------ test hooks (a person at the camera)
    def physical(self, name):
        """A button pressed on the camera itself: no PC guard. Backs out of blocked screens too."""
        with self.lock:
            if self.w[37] == SID['studio']:
                if name in ('UP', 'DOWN'):
                    self.studio_row = (self.studio_row + (1 if name == 'DOWN' else -1)) % len(FILMS)
                elif name in ('MENU', 'S1', 'LEFT'):
                    self._to_shooting()
            elif self.w[37] in tuple(SID[k] for k in BLOCKED):
                if name in ('MENU', 'LEFT', 'S1'):
                    self._open_menu()
                    self.focus = 'list'
            elif (name == 'MENU' and self.BODY_MENU_LAG is not None and self.w[9] and self.w[37] == SID['shooting']
                  and self.w[38] == 1):
                self.w[38] = 0                        # the camera's order : release word first, menu next
                self.body_menu_at = self.clock() + self.BODY_MENU_LAG
            elif name in KEYS:
                was = self.w[37]
                self._key_down(KEYS[name][0])
                self._key_up(KEYS[name][0])
                if (name == 'MENU' and self.MENU_EXIT_0104 is not None and self.w[9] and self.w[37] == SID['shooting']
                        and was in (SID['menu'], SID['body_menu'])):
                    self.w[37], self.w[38] = 0x0104, 0   # the way out of the menu: 0104, release 0, then 0108
                    self.menu_exit_at = self.clock() + self.MENU_EXIT_0104
            self._changed()

    def body_half_press(self, down=True):
        """Body shutter half-press during a connected session: focuses while live view keeps running."""
        with self.lock:
            self.body_half = bool(down)
            self.half = bool(down)
            self._changed()

    def body_shoot(self):
        """Photo taken with the camera's own shutter button during a connected session (source = 2)."""
        with self.lock:
            if self.w[9]:
                return self._begin_shoot(source=2)
            name = '%s/PC18%04d.JPG' % (PHOTOS, self.next_file)
            data = _jpeg(self.next_file, 'PC18%04d BODY' % self.next_file)
            self.blobs[name] = data
            self.dates[name] = '20261218T1100%02d|20261218T1100%02d' % (self.next_file % 60, self.next_file % 60)
            self.photos_taken.append(name)
            self.next_file += 1
            self._changed()

    def body_menu(self):
        """Press MENU on the camera body (opens or closes menu; session stays up)."""
        self.physical('MENU')

    def body_blocked(self, kind='card_setup'):
        """Open a blocked screen (format, reset, pairing, firmware, erase) on the camera body."""
        self.force_screen(kind, page=0)

    def physical_full_press(self):
        """Compatibility alias for body_shoot() in protocol 2."""
        self.body_shoot()

    def physical_dial(self, which, steps=1):
        """A dial turned on the camera itself (front or rear), on the shooting screen or the Super Control Panel."""
        with self.lock:
            if self.w[37] in (SID['shooting'], SID['scp']):
                for _ in range(abs(steps)):
                    self._dial_step(which, 1 if steps > 0 else -1)
                if self.DIAL_INFO is not None and self.w[9] and self.w[37] == SID['shooting']:
                    self.w[38] = 0                    # the expanded info display: release 0, each click restarts it
                    self.dial_info_until = self.clock() + self.DIAL_INFO
                if self.w[37] == SID['scp']:
                    self.scp_since = self.clock()
            self._changed()

    def open_studio(self, drawn=True):
        """Simulate opening the Studio film screen (retained settings/saved settings) on the camera. drawn=False: it draws on a layer the
        helper's snap does not read (MOCK of the open question: GPU image layer or OSD planes)."""
        with self.lock:
            self.w[37], self.w[32] = SID['studio'], 0
            self.studio_drawn = bool(drawn)
            self._changed()

    def force_screen(self, key, page=None):
        with self.lock:
            self.w[37] = SID[key]
            if page is not None:
                self.w[32] = page
            self._changed()

    def turn_dial(self, mode):
        """The physical mode dial. The camera's mode follows it."""
        with self.lock:
            self.dial_mode = mode
            self.settings[24] = MODES[mode]
            self._changed()

    def unplug(self):
        """The USB cable is pulled (the only way out of the gate-63 stall). The old WPD session is gone;
        the camera drops the hold and shows its own shooting screen. MOCK: the PC's exposure changes are put back at once."""
        with self.lock:
            w = self.w
            self.inj['lost'] = True
            self.stalled = False
            if w[19] >> 16:
                self._key_up(w[19] >> 16)
            w[5], w[6], w[8], w[9], w[19], w[4], w[7] = 0, 0, 0, 0, 0, 0, 0
            self.body_half = self.body_full = self.body_key_down = False
            self.exposing = self.recording = False
            self.save_start_t = self.save_done_at = self.pending_save = None
            self.mem = dict(self.mem_baseline)
            self._restore()
            self._to_shooting()
            self.settings[24] = MODES.get(self.dial_mode, self.settings[24])
            self._changed()

    def lever_cycle(self):
        """The camera switched off and on with the cable in: a new USB session, with the original settings back."""
        with self.lock:
            self.unplug()
            self.inj.pop('lost', None)
            self.replug()

    def replug(self):
        """A normal replug: unplug, lever OFF/ON, plug in, pick MTP. A new USB session: the generation moves on."""
        with self.lock:
            self.inj.pop('lost', None)
            self.inj.pop('nolive', None)
            w = self.w
            w[1] += 1
            w[2:10] = [0] * 8
            w[37], w[38], w[39], w[32] = SID['mtp'], 0, 2, 0
            w[42], w[43] = 0, 0
            self._changed()

    def inject(self, kind, value=True):
        """'lost' (no answer), 'refuse_action' (the next control action refused at gate VALUE),
        'unsafe' (recover stays busy until the helper gives up), 'restart' (generation changes),
        'short' (the next shot saves one file fewer: gate 99), 'mismatch' (the next set reads back old),
        'debt' (every enter refused at gate 112 with observed VALUE until inject('debt', 0)),
        'cursor_unknown' (the menu cursor word reads 0 again until inject('cursor_unknown', False); an
        int VALUE is the reason in word 31, True = 9 'focus, index or count'),
        'lv_fail' (every live JPEG pull answers 2019, or 2002 with VALUE 2002, until inject('lv_fail', False)),
        'lv_flip' (the next live JPEG pull has the camera's own MENU pressed during it: the helper STOPs),
        'lv_miss' (the next VALUE pulls miss as on the camera, "ERROR incomplete or ambiguous WPD result []"),
        'lv_miss_every' (every VALUE-th pull misses; camera: about 1 in 3),
        'press_in_pull' (the camera's own shutter fully pressed while the next live pull is in flight: with a miss
        the helper STOPs),
        'lv_repeat' (the next VALUE live pulls return the previous picture again under a new serial: a repeat the
        twin's fps must not count),
        'lv_busy' (the next VALUE status receipts on a held 0108 show a busy word, so the helper refuses frames
        with "Frame requires this idle held leg at 0108"; camera: 10 frames, about 0.2 s),
        'settle' (the late file of a short shot arrives), 'stall63' (the next hand-back stalls at gate 63;
        recover is then refused at gate 113 until unplug()), 'snap_race' (VALUE = a screen name, default 'scp': the
        screen changes during the next screen capture, as if a button were pressed on the camera mid-snapshot), 'torn'
        (the picture redraws during every pixel read until inject('torn', False), so each capture tears; the screen
        ID, page and receipt stay the same), 'osd_bad' (MOCK, the screen IDs in VALUE read records no helper
        accepts, so their snaps are refused 'unrecognized OSD geometry'; () ends it), 'osd_geometry' (camera: every screen's
        OSD records read as on the ISO picker until inject('osd_geometry', False), so every snap is refused
        "unrecognized OSD geometry"; live frames are unaffected), 'lv_fallback' (a pull asking both screens at
        20, 25 or 30 trips the watchdog: X15 reads 128 and the camera adopts both/Auto at 15, until inject('lv_fallback',
        False) and a different pair), 'wpd_cut' (VALUE seconds from now, the first live decision read (X15) answers an
        empty WPD result once, "ERROR incomplete or ambiguous WPD result []"). See also
        unplug(), replug() and lever_cycle()."""
        with self.lock:
            w = self.w
            if kind == 'restart':
                w[33], w[34], w[41] = w[4], w[7], w[3]
                w[1] += 1
                w[4], w[7], w[8], w[9], w[19] = 0, 0, 0, 0, 0
                w[37], w[38], w[32] = SID['mtp'], 0, 0
                self._changed()
            elif kind == 'unsafe':
                self.busy = [107] * 40
            elif kind == 'settle':                  # the late file of a short shot arrives
                n = w[53] >> 16
                while w[20] < n:
                    name = '%s/PC15%04d.JPG' % (PHOTOS, self.next_file)
                    self.blobs[name] = _jpeg(self.next_file, 'PC15%04d late' % self.next_file)
                    self.photos_taken.append(name)
                    self.next_file += 1
                    w[20] += 1
                    w[21] += 1
                w[42], w[43] = 0, 0
                self._changed()
            elif kind == 'wpd_cut':                 # stored as the time it fires
                self.inj[kind] = time.monotonic() + float(value)
            else:
                self.inj[kind] = value

    # ------------------------------------------------------------ rendering (720x480 RGBA, OSD only)
    def render(self):
        sc = self.w[37]
        img = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        if sc == SID['shooting']:
            self._draw_shooting(d)
        elif sc in (SID['menu'], SID['body_menu']):
            d.rectangle((0, 0, W, H), fill=BG)
            self._draw_menu(d)
        elif sc == SID['scp']:
            self._draw_shooting(d, dim=True)
            self._draw_scp(d)
        elif sc in (SID['iso_open'], SID['iso']):
            self._draw_shooting(d, dim=True)
            d.rectangle((0, H - 96, W, H), fill=BG)
            text(d, (24, H - 70), 'ISO', 22, HL, 'lm', True)
            for k, v in enumerate(('AUTO', '200', '400', '800', '1600', '3200')):
                text(d, (110 + 96 * k, H - 40), v, 20, HL if k == 0 else DIM, 'mm', True)
        elif sc in (SID['noimage'], SID['playback'], SID['playinfo']):
            d.rectangle((0, 0, W, H), fill=BG)
            self._draw_playback(d)
        elif sc == SID['mtp']:
            d.rectangle((0, 0, W, H), fill=BG)
            text(d, (W // 2, H // 2), 'USB', 22, DIM, 'mm', True)
        elif sc == SID['studio']:
            if not self.studio_drawn:
                return img                          # nothing on the OSD planes: the snap sees a blank screen
            d.rectangle((0, 0, W, H), fill=BG)
            text(d, (24, 26), 'STUDIO · FILM', 24, HL, 'lm', True)
            for r, name in enumerate(FILMS):
                y = 82 + 52 * r
                if r == self.studio_row:
                    d.rectangle((16, y - 20, W - 16, y + 20), fill=HL)
                text(d, (36, y), name, 24, INK if r == self.studio_row else WHITE, 'lm')
        else:
            d.rectangle((0, 0, W, H), fill=BG)
            key = next((k for k in BLOCKED if SID[k] == sc), None)
            title, rows = BLOCKED_TEXT.get(key, ('Screen %04X' % sc, []))
            text(d, (W // 2, 30), title, 26, WHITE, 'mm')
            for r, label in enumerate(rows):
                y = 82 + 50 * r
                if r == 0:
                    d.rectangle((60, y - 16, W - 8, y + 16), fill=HL)
                text(d, (80, y), label, 24, INK if r == 0 else WHITE, 'lm')
        text(d, (W - 6, 4), 'MOCK', 11, (120, 120, 120, 255), 'ra', True)
        return img

    def _draw_shooting(self, d, dim=False):
        col = DIM if dim else WHITE
        sh, ap, ev = self.exposure()
        m = self.mode
        d.rectangle((8, 8, 48, 30), outline=col, width=2)
        text(d, (28, 19), 'IS', 14, col, 'mm', True)
        if self.info_mode < 2:
            for k, item in enumerate(('S-IS ON', 'ISO-A 200' if self.settings[6] == 0 else 'ISO %d' % self.settings[6],
                                      'WB AUTO', 'S-AF', '4:3', 'LF', '4K 30p')):
                text(d, (W - 10, 70 + 34 * k), item, 17, col, 'rm', True)
            text(d, (W - 10, 22), '25mm', 15, col, 'rm', True)
            if self._focus_bracket():
                d.rectangle((300, 8, 344, 30), outline=col, width=2)
                text(d, (322, 19), 'BKT', 13, col, 'mm', True)
            if self.settings[658]:
                text(d, (370, 19), 'STACK', 13, HL, 'lm', True)
        frame = HL if self.half else col
        cx, cy, bw, bh = W // 2, H // 2, 70, 52
        for sx in (-1, 1):
            for sy in (-1, 1):
                x0, y0 = cx + sx * bw, cy + sy * bh
                d.line((x0, y0, x0 - sx * 18, y0), fill=frame, width=3)
                d.line((x0, y0, x0, y0 - sy * 18), fill=frame, width=3)
        if self.info_mode < 2:
            d.rectangle((14, H - 52, 52, H - 12), fill=col)
            text(d, (33, H - 32), m, 24 if len(m) == 1 else 16, INK, 'mm', True)
            hot = {'A': 'ap', 'S': 'sh', 'M': 'both'}.get(m, '')
            text(d, (78, H - 32), sh, 26, HL if hot in ('sh', 'both') and not dim else col, 'lm', True)
            text(d, (170, H - 32), ap, 26, HL if hot in ('ap', 'both') and not dim else col, 'lm', True)
            text(d, (270, H - 32), ev, 26, HL if m != 'M' and not dim else col, 'lm', True)
            d.line((340, H - 32, 520, H - 32), fill=col, width=1)
            for k in range(-3, 4):
                d.line((430 + k * 28, H - 38, 430 + k * 28, H - 26), fill=col, width=2 if not k else 1)
            text(d, (W - 10, H - 46), '0:10:45', 16, col, 'rm', True)
            text(d, (W - 10, H - 22), '%d' % max(0, 103 - len(self.photos_taken)), 18, col, 'rm', True)
            if self.info_mode == 1:
                d.rectangle((W - 200, H - 170, W - 60, H - 80), outline=col, width=1)
                for k in range(28):
                    hgt = int(60 * math.exp(-((k - 15) / 6.0) ** 2))
                    d.line((W - 196 + k * 5, H - 84, W - 196 + k * 5, H - 84 - hgt), fill=col, width=3)

    def _draw_menu(self, d):
        title, icon, page, items = TABS[self.tab]
        if self.stack:
            ptitle, rows = SUBPAGES[self.stack[-1]['page']]
            text(d, (W // 2, 24), ptitle, 28, WHITE, 'mm')
            self._draw_rows(d, rows, self.stack[-1]['row'], x0=64, x1=640, sel=self.popup is None)
        else:
            text(d, (W // 2, 24), title, 28, WHITE, 'mm')
            for i, (_, k, _, _) in enumerate(TABS):
                y = ROW0 + 60 * i
                current = i == self.tab
                dim = self.popup is not None
                col = HL if current and self.focus == 'rail' else WHITE if current and not dim else DIM if dim else GREY
                self._tab_icon(d, k, 20, y, col)
            self._draw_rows(d, items, self.rows[self.tab], x0=64, x1=W - 8,
                            sel=self.focus == 'list' and self.popup is None)
        if self.popup:
            self._draw_popup(d)
        x = 10 + text_width('Back', 28)
        text(d, (10, H - 24), 'Back', 28, WHITE, 'lm')
        self._badge(d, x + 8 + (text_width('MENU', 15, True) + 8) / 2, H - 24, 'MENU')
        self._badge(d, W - 24, H - 24, 'OK')
        text(d, (W - 44, H - 24), 'Set', 28, WHITE, 'rm')

    def _draw_rows(self, d, rows, row, x0, x1, sel):
        dim_all = self.popup is not None
        top = max(0, row - 6)                         # seven rows fit, as on the camera
        for r, (label, vals, action) in enumerate(rows):
            if not top <= r < top + 7:
                continue
            y = ROW0 + PITCH_Y * (r - top)
            on = sel and r == row
            if on:
                d.rectangle((x0 + 8, y - BAR, x1, y + BAR - 1), fill=HL)
            open_row = self.popup is not None and r == self.popup['row']
            greyed = action == 'off' or dim_all and not open_row
            fg = INK if on else DIM if greyed else WHITE
            text(d, (x0 + 18, y), label, 30, fg, 'lm')
            if vals is not None:
                v = vals[self._value(r)] if not open_row else vals[0]
                vx = 600 if open_row else x1 - 8
                text(d, (vx, y), v, 30, INK if on else DIM if greyed else WHITE, 'rm')
            if action and action.startswith('page:') and on:
                d.polygon([(x1 + 2, y - 10), (x1 + 10, y), (x1 + 2, y + 10)], fill=HL)

    def _draw_popup(self, d):
        p = self.popup
        label, vals, action = self._items()[p['row']]
        x0, x1 = 464, 690
        y0 = ROW0 + PITCH_Y * min(6, p['row'])
        for k, v in enumerate(vals[1:], 1):        # the first value sits on the row itself (drawn with the row)
            y = y0 + PITCH_Y * k
            if y > H - 60:
                break
            if k == p['choice']:
                d.rectangle((x0, y - BAR, x1, y + BAR - 1), fill=HL)
                if action and action.startswith('page:') and v == 'On':
                    d.polygon([(x1 + 2, y - 10), (x1 + 10, y), (x1 + 2, y + 10)], fill=HL)
            else:
                d.rectangle((x0, y - BAR, x1, y + BAR - 1), fill=BG)
            text(d, (600, y), v, 30, INK if k == p['choice'] else WHITE, 'rm')
        if p['choice'] == 0:
            d.rectangle((x0, y0 - BAR, x1, y0 + BAR - 1), fill=HL)
            text(d, (600, y0), vals[0], 30, INK, 'rm')

    def _badge(self, d, x, y, label):
        w = font(15, True).getlength(label) + 8
        d.rectangle((x - w / 2, y - 11, x + w / 2, y + 11), fill=GREY)
        text(d, (x, y), label, 15, INK, 'mm', True)

    def _tab_icon(self, d, kind, cx, cy, col):
        if kind in ('cam1', 'cam2'):
            d.rectangle((cx - 13, cy - 7, cx + 9, cy + 9), outline=col, width=2)
            d.rectangle((cx - 6, cy - 11, cx + 2, cy - 7), fill=col)
            d.ellipse((cx - 6, cy - 4, cx + 3, cy + 5), outline=col, width=2)
            text(d, (cx + 15, cy + 8), kind[-1], 13, col, 'mm', True)
        elif kind == 'video':
            d.ellipse((cx - 12, cy - 10, cx - 2, cy), outline=col, width=2)
            d.ellipse((cx, cy - 10, cx + 10, cy), outline=col, width=2)
            d.rectangle((cx - 12, cy + 1, cx + 6, cy + 10), outline=col, width=2)
        elif kind == 'play':
            d.rectangle((cx - 12, cy - 10, cx + 12, cy + 10), outline=col, width=2)
            d.polygon([(cx - 4, cy - 6), (cx + 6, cy), (cx - 4, cy + 6)], fill=col)
        elif kind == 'gear':
            for i in range(8):
                a = i * math.pi / 4
                x, y = cx + math.cos(a) * 10, cy + math.sin(a) * 10
                d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=col)
            d.ellipse((cx - 9, cy - 9, cx + 9, cy + 9), fill=col)
            d.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill=BG)
        elif kind == 'wrench':
            d.line((cx - 9, cy + 11, cx + 3, cy - 3), fill=col, width=5)
            d.ellipse((cx - 1, cy - 13, cx + 11, cy - 1), fill=col)
            d.ellipse((cx + 3, cy - 10, cx + 9, cy - 4), fill=BG)

    def _draw_scp(self, d):
        d.rectangle((90, 120, W - 90, 360), fill=(20, 20, 20, 255), outline=GREY, width=1)
        text(d, (W // 2, 140), 'Super Control Panel', 18, GREY, 'mm', True)
        for k, (name, vals) in enumerate(SCP_ITEMS):
            cx, cy = 90 + 90 + (k % 3) * 180, 200 + (k // 3) * 90
            on = k == self.scp
            if on:
                d.rectangle((cx - 84, cy - 32, cx + 84, cy + 32), fill=HL)
            text(d, (cx, cy - 12), name, 15, INK if on else GREY, 'mm', True)
            text(d, (cx, cy + 12), vals[self.scp_values[k]], 20, INK if on else WHITE, 'mm', True)

    def _draw_playback(self, d):
        sc = self.w[37]
        if sc == SID['noimage'] or not self.photos_taken:
            text(d, (W // 2, H // 2), 'No Picture', 28, WHITE, 'mm')
            return
        name = self.photos_taken[self.play_index]
        d.rectangle((140, 70, W - 140, H - 70), outline=DIM, width=2)
        text(d, (W // 2, H // 2 - 12), 'image plane', 20, DIM, 'mm')
        text(d, (W // 2, H // 2 + 16), '(not in the OSD mirror)', 16, DIM, 'mm')
        text(d, (14, 22), '100-%s' % name[-8:-4], 20, WHITE, 'lm', True)
        text(d, (W - 14, 22), '%d/%d' % (self.play_index + 1, len(self.photos_taken)), 20, WHITE, 'rm', True)
        if sc == SID['playinfo']:
            sh, ap, ev = self.exposure()
            text(d, (14, H - 26), '%s   %s   %s   ISO 200   2026.12.15' % (sh, ap, ev), 18, WHITE, 'lm', True)


def _indexed(rgba):
    """RGBA -> (896x600 8-bit index buffer, 1024-byte RGBA palette, alpha 0..32). Index 0 is transparent."""
    rgb = rgba.convert('RGB')
    q = rgb.quantize(colors=255, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
    shifted = q.tobytes().translate(bytes(range(1, 256)) + b'\xff')
    idx = Image.frombytes('L', (W, H), shifted)
    opaque = rgba.getchannel('A').point(lambda v: 255 if v >= 16 else 0)
    idx = Image.composite(idx, Image.new('L', (W, H), 0), opaque)
    page = Image.new('L', (PITCH, ROWS), 0)
    page.paste(idx, (0, 0))
    pal = bytearray(1024)
    flat = q.getpalette() or []
    for k in range(min(255, len(flat) // 3)):
        r, g, b = flat[3 * k:3 * k + 3]
        pal[4 * (k + 1):4 * (k + 2)] = bytes((r, g, b, 32))
    return page.tobytes(), bytes(pal)


if __name__ == '__main__':
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else '.'
    cam = MockCamera()
    cam.w[9], cam.w[37] = 1, SID['shooting']
    for name, keys in (('shooting', []), ('menu', ['MENU']), ('shoot2', ['DOWN', 'RIGHT', 'DOWN', 'DOWN']),
                       ('popup', ['RIGHT']), ('bracketing', ['RIGHT']), ('focusbkt', ['RIGHT', 'RIGHT'])):
        for k in keys:
            cam._key_down(KEYS[k][0])
        cam.render().save(os.path.join(out, 'mock-%s.png' % name))
        print(name, '%04X page %d' % (cam.w[37], cam.w[32]))
    print('saved mock screens to', out)
