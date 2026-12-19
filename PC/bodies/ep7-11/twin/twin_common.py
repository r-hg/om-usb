"""E-P7 Twin controls and eligibility checks for the bundled camera profile."""
from __future__ import annotations
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0,str(_Path(__file__).resolve().parents[1]))

import math
import re

# ---------------------------------------------------------------- keys (docs/PROTOCOL.md host allowlist)
# name -> (camera key code, label). The helper maps names to these codes itself.
KEYS = {
    'S1': (256, 'Shutter half-press'),
    'OK': (4, 'OK'),
    'UP': (5, 'Arrow up'),
    'DOWN': (6, 'Arrow down'),
    'LEFT': (7, 'Arrow left'),
    'RIGHT': (8, 'Arrow right'),
    'MENU': (137, 'MENU'),
    'INFO': (0x1205, 'INFO'),
    'PLAY': (135, 'Playback (disabled)'),
    'AEL': (0x1208, 'AEL/AFL'),             # only from the shooting screen
    'FN': (0x1224, 'Fn (Shortcut)'),
}
KEY_ALIASES = {
    'HALF': 'S1', 'SHUTTER': 'S1', 'ENTER': 'OK', 'SET': 'OK', 'PLAYBACK': 'PLAY', 'DISP': 'INFO',
    'U': 'UP', 'D': 'DOWN', 'L': 'LEFT', 'R': 'RIGHT',
    'AFL': 'AEL', 'AELAFL': 'AEL', 'SHORTCUT': 'FN', 'FN1': 'FN',
}
SHOOTING_KEYS = ('AEL', 'FN')
CAMERA_SCREEN = 'Camera in use. Wait for the shooting screen.'
CLOSE_ON_CAMERA = 'Stop streaming. Close it on the camera with MENU where available or wait. Then check Status.'
NOT_CAPTURED = ('This screen\'s picture isn\'t in the captured layers: the capture is blank. It may draw on the GPU '
                'image layer, which the snap does not read (the snap reads the three OSD planes only).')
STALE_CAPTURE = ('The capture still shows the previous screen\'s picture: this screen\'s own picture may not be in the '
                 'captured layers (the snap reads the three OSD planes only).')
SHOOTING_ONLY = 'AEL and Fn work only from the shooting screen (0108).'
MENU_OPEN = 'No PC menu control here. ' + CLOSE_ON_CAMERA
CURSOR_UNKNOWN = 'Menu cursor unknown. ' + CLOSE_ON_CAMERA
# Why the camera did not name the highlighted row (its status word 31).
CURSOR_REASONS = {
    0: 'accepted',
    1: 'remote settings occupy the slot',
    2: 'the screen changed',
    3: 'missing or invalid column',
    4: 'unexpected vtable (column class)',
    5: 'unsupported page or subpage cache mismatch',
    6: 'main viewer',
    7: 'child viewer',
    8: 'current column binding or kind',
    9: 'focus, index or count',
    10: 'row-list pointer',
    11: 'not the expected picker object or parent',
    12: 'the open picker is not the Bracketing one (its setting ID is not 605)',
    13: 'the column changed during the read',
    14: 'the picker does not have exactly 2 options (Off and On)',
    15: 'the picker\'s highlighted option is not Off or On (index outside 0-1)',
}
CURSOR_HINTS = {
    5: ('Reason 5 means an unsupported page or a page cache that disagrees on a subpage (27 or 139). '
        'Wait for the shooting screen.'),
}


def cursor_text(reason=None):
    """The unknown-cursor instruction, with the camera's own reason when there is one."""
    if reason is None:
        return CURSOR_UNKNOWN
    text = CURSOR_UNKNOWN + ' Camera reason %d: %s.' % (reason, CURSOR_REASONS.get(reason, 'unknown reason'))
    return text + (' ' + CURSOR_HINTS[reason] if reason in CURSOR_HINTS else '')


S1_TAP_ONLY = 'This input is unavailable in the menu. ' + CLOSE_ON_CAMERA


# Controls the PC never presses, with the reason the twin shows.
REFUSED = {
    'S2': 'Full press is not a key: use the Shoot button or command to take a photo.',
    'FULL': 'Full press is not a key: use the Shoot button or command to take a photo.',
    'POWER': 'Never: the power switch is not on the PC\'s list.',
    'ONOFF': 'Never: the power switch is not on the PC\'s list.',
    'ERASE': 'Refused: delete. The PC never deletes anything on the card.',
    'DEL': 'Refused: delete. The PC never deletes anything on the card.',
    'DELETE': 'Refused: delete. The PC never deletes anything on the card.',
    'TRASH': 'Refused: delete. The PC never deletes anything on the card.',
    'MOVIE': 'Refused: REC starts recording, and card use while held is not covered.',
    'REC': 'Refused: REC starts recording, and card use while held is not covered.',
    'MODE': 'The mode dial is not a key: turn it on the camera.',
    'MODEDIAL': 'The mode dial is not a key: turn it on the camera.',
    'LEVER': 'Refused: the profile lever is not on the PC\'s list.',
    'PROFILE': 'Refused: the profile lever is not on the PC\'s list.',
    'FLASH': 'Refused: the flash pop-up button is not on the PC key map.',
    'CARD': 'Refused: the card switch is never pressed from the PC.',
}
DIALS = ('front', 'rear')
DIAL_STEP_MAX = 5          # helper range -5..+5 excluding zero; larger turns are split by the engine
HOLD_LIMIT_S = 10.0        # helper range 1..10,000 ms per key; the PC releases a little earlier
MODES = {'P': 3, 'A': 4, 'S': 5, 'M': 6, 'AP': 216}       # SID 24 values (216 = AP, display only)
MODE_NAMES = {v: k for k, v in MODES.items()}
MODES_DIAL = ('P', 'A', 'S', 'M', 'B', 'MOVIE', 'ART', 'AP', 'SCN', 'AUTO')
MODE_OFF = 'PC mode changes are off in this version. Turn the mode dial on the camera after handing back.'
AP_TEXT = {'LiveComp': 'Live Composite', 'LiveTime': 'Live Time', 'MultiExposure': 'Multiple Exposure',
           'HDR': 'HDR', 'Silent': 'Silent', 'Panorama': 'Panorama', 'Keystone': 'Keystone', 'AEBKT': 'AE BKT',
           'FocusBKT': 'Focus BKT'}


# ---------------------------------------------------------------- settings (docs/PROTOCOL.md)
SIDS = {2: 'exposure compensation', 3: 'aperture', 4: 'shutter', 6: 'ISO', 9: 'white balance', 24: 'shooting mode',
        111: 'picture mode', 290: 'stills AF', 3281: 'drive'}


def fit_live(im):
    """Live view is 640x480. During video the camera sends another shape: centre it on black at the same scale."""
    if im.size==(640,480):
        return im
    if not (160<=im.width<=640 and 120<=im.height<=480):
        raise ValueError('unexpected live-view geometry %dx%d'%im.size)
    from PIL import Image
    out=Image.new('RGB',(640,480))
    out.paste(im,((640-im.width)//2,(480-im.height)//2))
    return out


# setting ID -> {property value: (table index, the raw number the camera reads back)}
EXPOSURE = {3: {240: (1, 700), 430: (2, 1113), 500: (3, 1471), 900: (4, 1883)}, 4: {160000: (1, 64512), 130000: (2, 64598), 100000: (3, 64683), 80000: (4, 64768), 60000: (5, 64854), 50000: (6, 64939), 40000: (7, 65024), 30000: (8, 65152), 25000: (9, 65195), 20000: (10, 65280), 16000: (11, 65366), 13000: (12, 65451), 10000: (13, 0), 8000: (14, 85), 6250: (15, 170), 5000: (16, 256), 4000: (17, 341), 3000: (18, 426), 2500: (19, 512), 2000: (20, 597), 1600: (21, 682), 1250: (22, 768), 1000: (23, 853), 769: (24, 938), 666: (25, 1024), 500: (26, 1109), 400: (27, 1194), 333: (28, 1280), 250: (29, 1365), 200: (30, 1450), 166: (31, 1536), 125: (32, 1621), 100: (33, 1706), 80: (34, 1792), 62: (35, 1877), 50: (36, 1962), 40: (37, 2048), 31: (38, 2133), 25: (39, 2218), 20: (40, 2304), 16: (41, 2389), 13: (42, 2474), 10: (43, 2560)}, 6: {65535: (1, 0), 25: (2, 768), 30: (3, 853), 40: (4, 938), 50: (5, 1024), 60: (6, 1109), 80: (7, 1194), 100: (8, 1280), 125: (9, 1365), 160: (10, 1450), 200: (11, 1536), 250: (12, 1621), 320: (13, 1706), 400: (14, 1792), 500: (15, 1877), 640: (16, 1962), 800: (17, 2048), 1000: (18, 2133), 1250: (19, 2218), 1600: (20, 2304), 2000: (21, 2389), 2500: (22, 2474), 3200: (23, 2560), 4000: (24, 2645), 5000: (25, 2730)}}
EXPOSURE_NAMES = {3: 'Aperture', 4: 'Shutter', 6: 'ISO'}
_STOPS = (2, 3, 4, 5, 6, 8, 10, 13, 15, 20, 25, 30, 40, 50, 60, 80, 100, 125, 160, 200, 250, 320, 400, 500, 640,
          800, 1000, 1250, 1600, 2000, 2500, 3200, 4000, 5000, 6400, 8000)


# Aperture. The camera's SID 3 scalar is APEX Av x 256: the scale the helper's own shutter and ISO tables follow
# exactly (ISO 400 -> 1792 = Sv 7, 1/60 -> 1536 = Tv 6, 1 s -> 0). The aperture property numbers (240/430/500/900) are
# only wire names, not f-numbers: property 430 reads back raw 1113 and the camera shows F4.5, not F4.3.
APERTURE_SEEN = {1536: 'F8.0', 1113: 'F4.5'}        # raw number -> what the camera's own screen showed
F_THIRDS = (1.0, 1.1, 1.2, 1.4, 1.6, 1.8, 2.0, 2.2, 2.5, 2.8, 3.2, 3.5, 4.0, 4.5, 5.0, 5.6, 6.3, 7.1, 8.0, 9.0, 10,
            11, 13, 14, 16, 18, 20, 22, 25, 29, 32)        # the camera's 1/3-stop f-numbers


def f_text(f):
    """The camera's way of writing an f-number: F4.5, F8.0, F11."""
    return 'F%.1f' % f if f < 10 else 'F%d' % round(f)


def aperture_estimate(raw):
    """Nearest 1/3-stop f-number for a raw scalar, read as Av = raw / 256 (it gives F8.0 for 1536 and F4.5 for 1113,
    both as the camera showed them). An estimate for any other scalar until the camera has shown it."""
    av = (int(raw) & 0xFFFF) / 256.0
    return min(F_THIRDS, key=lambda n: abs(2 * math.log2(n) - av))


def aperture_label(raw, in_table=True):
    """What the page calls an aperture scalar: the camera-seen text, else the Av estimate marked (est.). A scalar
    outside the property table also carries its raw number, so it can never match a table choice by label."""
    raw = int(raw) & 0xFFFF
    if raw in APERTURE_SEEN:
        return APERTURE_SEEN[raw]
    est = f_text(aperture_estimate(raw))
    return '%s (est.)' % est if in_table else '%s (est., raw %d)' % (est, raw)


def property_label(sid, value):
    """A standard property value as the camera shows it: F4.5, 1/60, 2.5", ISO 400, ISO Auto."""
    value = int(value)
    if sid == 3:
        if value in EXPOSURE[3]:
            return aperture_label(EXPOSURE[3][value][1])
        return 'property %d' % value
    if sid == 4:
        if value >= 3000:
            return '%g"' % round(value / 10000, 1)
        return '1/%d' % min(_STOPS, key=lambda d: abs(d - 10000 / value))
    if sid == 6:
        return 'ISO Auto' if value == 65535 else 'ISO %d' % value
    return str(value)


def exposure_choices(sid):
    """[(property value, label)] in camera order, for the page's pickers (never free typing)."""
    return [(v, property_label(sid, v)) for v, _ in sorted(EXPOSURE[sid].items(), key=lambda kv: kv[1][0])]


def exposure_from_read(sid, raw):
    """What a 'get' of SID 3/4/6 means as a property value, or None. On the camera get 3/4 return the raw scalar
    (1113 after set 3 430) and get 6 the ISO number (400; 0 = Auto)."""
    raw = int(raw)
    if sid == 6:
        if raw == 0:
            return 65535
        if raw in EXPOSURE[6]:
            return raw
    for prop, (_, scalar) in EXPOSURE.get(sid, {}).items():
        if scalar == raw & 0xFFFF:
            return prop
    return None


def exposure_label(sid, raw):
    prop = exposure_from_read(sid, raw)
    if prop is not None:
        return property_label(sid, prop)
    if sid == 3:                     # a lens value outside the table, e.g. the original F8.0 (raw 1536)
        return aperture_label(raw, in_table=False)
    return 'raw %d' % int(raw)


class Refused(Exception):
    """Refused before or by the camera. Carries the screen when known."""

    def __init__(self, reason, screen=None, sent=False, gate=None, page=None):
        super().__init__(reason)
        self.reason, self.screen, self.sent, self.gate, self.page = reason, screen, sent, gate, page


def key_name(raw):
    """Normalise a key name. Returns (name, None) or (None, reason)."""
    n = str(raw).strip().upper().replace('-', '').replace('_', '')
    n = KEY_ALIASES.get(n, n)
    if n in KEYS:
        return n, None
    if n in REFUSED:
        return None, REFUSED[n]
    return None, 'Unknown key %r: not on the PC allowlist (%s).' % (raw, ', '.join(KEYS))


# ---------------------------------------------------------------- screens (docs/PROTOCOL.md GUI table)
# id -> (name, kind, source). kind: mtp | shooting | panel | playback | menu | blocked.
# source "camera" = seen on the camera; "profile" = from the camera profile's screen list; "mock" = the simulator's own
# stand-ins for screens the PC must never press on (any unlisted ID is refused).
SCREENS = {
    0x0406: ('Opening', 'opening', 'camera'),                            # 0108 + UP -> 0406 -> 0202
    0x0201: ('Opening', 'opening', 'camera'),
    0x0401: ('Opening', 'opening', 'camera'),
    0x0202: ('ISO, flash or drive', 'arrows', 'camera'),                 # the arrow keys' screens, over the live picture
    0x0405: ('Focus points', 'arrows', 'camera'),
    0x041C: ('Function menu', 'arrows', 'camera'),
    0x041D: ('Profile settings', 'arrows', 'camera'),
    0x0105: ('MTP (not held)', 'mtp', 'camera'),
    0x0108: ('Shooting', 'shooting', 'camera'),
    0x0402: ('Control panel', 'panel', 'profile'),
    0x0403: ('Super Control Panel', 'panel', 'profile'),
    0x0407: ('Control panel', 'panel', 'profile'),
    0x0605: ('Playback, no image', 'playback', 'profile'),
    0x0608: ('Playback', 'playback', 'profile'),
    0x060B: ('Playback info', 'playback', 'profile'),
    0x0301: ('Menu', 'menu', 'profile'),
    0x1101: ('Menu', 'menu', 'profile'),
    0x1102: ('Menu', 'menu', 'profile'),
    0x0E01: ('Card Setup (format)', 'blocked', 'mock'),
    0x0E02: ('Reset confirmation', 'blocked', 'mock'),
    0x0E03: ('Wi-Fi/Bluetooth pairing', 'blocked', 'mock'),
    0x0E04: ('Firmware', 'blocked', 'mock'),
    0x0E05: ('Erase confirmation', 'blocked', 'mock'),
}
# Menu pages. The cursor word holds the page in its low byte, the level next and the shown item in the upper half
# (docs/PROTOCOL.md).
PAGES = {80: 'Shooting Menu 1', 81: 'Shooting Menu 2', 82: 'Video Menu', 83: 'Playback Menu',
         84: 'Custom Menu', 86: 'Setup Menu', 27: 'Bracketing', 139: 'Focus BKT'}
NO_ENTER_PAGES = (80, 83, 86)         # Reset, erase/device entries, card/setup: no OK or RIGHT
SCREEN_ALIASES = {
    'mtp': 0x0105, 'idle': 0x0105, 'shooting': 0x0108, 'shoot': 0x0108, 'liveview': 0x0108,
    'menu': 0x1102, 'submenu': 0x1102, 'page': 0x1102, 'scp': 0x0403, 'panel': 0x0403,
    'playback': 0x0608, 'play': 0x0608, 'noimage': 0x0605, 'playinfo': 0x060B,
    'cardsetup': 0x0E01, 'format': 0x0E01, 'reset': 0x0E02, 'pairing': 0x0E03, 'wifi': 0x0E03,
    'firmware': 0x0E04, 'erase': 0x0E05,
}


def screen_info(sid):
    """(name, kind, source) for a screen ID; unlisted IDs are 'unknown' (refused like blocked ones)."""
    if sid is None:
        return ('not read', 'unread', '')
    return SCREENS.get(sid, ('Unknown screen %04X' % sid, 'unknown', ''))


def screen_label(sid, page=None):
    if sid is None:
        return 'screen not read'
    s = '%04X %s' % (sid, screen_info(sid)[0])
    if page and screen_info(sid)[1] == 'menu':
        s += ', page %d %s' % (page, PAGES.get(page, '(not on the list)'))
    return s


def parse_screen(text):
    """'0x0108', '0108', '264d' (decimal needs a 'd' suffix) or an alias -> int."""
    t = str(text).strip().lower().replace('-', '').replace('_', '')
    if t in SCREEN_ALIASES:
        return SCREEN_ALIASES[t]
    if re.fullmatch(r'\d+d', t):
        return int(t[:-1])
    if re.fullmatch(r'(0x)?[0-9a-f]{1,4}', t):
        return int(t, 16)
    raise ValueError('Unknown screen %r (use a hex ID such as 0108, or one of: %s)'
                     % (text, ', '.join(sorted(SCREEN_ALIASES))))


def live_over(sid):
    """A screen the camera draws over its running live picture (pc/buttons.py LIVE)."""
    from pc.buttons import LIVE
    return sid in LIVE


def is_blocked(sid):
    """Blocked, unknown or a picker: the PC presses nothing and a run stops."""
    return screen_info(sid)[1] in ('blocked', 'unknown', 'picker')


def helper_permitted(screen, page, key):
    from pc.buttons import permitted as permit
    code=KEYS[key][0] if isinstance(key,str) else key
    return code!=135 and not is_blocked(screen) and permit(screen,page or 0,code)


OSD_PROVEN = {0x0108: 'shooting', 0x1102: 'menu'}        # screens whose picture always reads cleanly
OSD_BODY = {                           # opened from the camera body; read only where a failed read is a refusal, not a stop
    0x0109: 'control panel', 0x0201: 'menu transition', 0x0401: 'picker',
    0x0403: 'control panel', 0x0405: 'picker', 0x041d: 'film page',
    0x1101: 'the menu opened with MENU on the body (the PC\'s MENU lands on 1102)',
}


def no_picture(screen):
    """The mirror's text for a screen whose picture the helper can't read."""
    if screen is None:
        return 'camera screen not read'
    name = SCREENS.get(screen, (None,))[0]
    return 'camera screen %04X%s (no picture on this screen yet)' % (screen, ', %s' % name if name else '')


NO_PICTURE_NOTE = ('Current display unavailable. Stop streaming. Wait for the panel to close. Check Status before Recover.')

# Keys that open a screen the PC can't close: never offered. OK on the Super Control Panel opens the chosen item's own
# setting screen. The arrows on the shooting screen (ISO, flash, drive, focus points) are fine: OK or a half press closes
# what they open.
PICKER_KEYS = {
    (0x0403, 'OK'): ('setting screen', 'Wait for the shooting screen. Nothing sent.'),
}


def snap_safe(screen, page=0, snap_refuses=False):
    """May the PC snap this screen? osd_safe, plus the body-opened screens (OSD_BODY) when the helper's snap turns any
    failed read on an unchanged hold into a refusal (PC helper snapshot -> checked_osd): there a wrong
    geometry is refused, the session goes on, and the mirror keeps polling the screen ID."""
    return osd_safe(screen, page) or bool(snap_refuses and screen in OSD_BODY)


def osd_safe(screen, page=0):
    """May the PC read the OSD (snap, wait_change) on this screen without risking a helper STOP?"""
    if screen is None:
        return False
    return screen in OSD_PROVEN or torn_safe(screen, page)


def torn_safe(screen, page):
    """The helper's own test after a failed screen read (ep7live1.checked_screen): a read error on a screen and page
    where MENU is permitted becomes a refusal (the session continues); anywhere else it is re-raised as a STOP that
    stops the helper session. The live mirror settles before snapping where this is False."""
    if screen is None:
        return False
    return helper_permitted(screen, page or 0, KEYS['MENU'][0])


def permitted(screen, page, key):
    """What the PC offers: the helper's rule, minus the keys that open a screen it can't close (PICKER_KEYS)."""
    code = KEYS[key][0] if isinstance(key, str) else key
    if (screen, key_by_code(code)) in PICKER_KEYS:
        return False                      # it opens a picker the helper can't read or close (PICKER_KEYS)
    return helper_permitted(screen, page, key)


def key_by_code(code):
    return next((n for n, (c, _) in KEYS.items() if c == code), None)


def cursor_unknown(screen, page):
    """Held on the menu (1102) with cursor word 0: the camera does not name the highlighted row."""
    return screen == 0x1102 and not (page or 0)


def dials_permitted(screen):
    return screen in (0x0108, 0x0403, 0x0202, 0x0405)


def why_not(screen, page, key):
    """A short reason for a greyed key (the page's tooltip)."""
    kind = screen_info(screen)[1]
    if kind == 'mtp':
        return 'The camera is not connected: press Connect first.'
    if kind == 'unknown':
        return 'Screen %04X is not on the PC\'s list: %s. The PC presses nothing here.' % (screen, CAMERA_SCREEN)
    if kind == 'picker':
        return ('Screen %04X (%s): PC keys are disabled here. Stop the stream. '
                'Close it on the camera with MENU where available or wait.' % (screen, screen_info(screen)[0]))
    if (screen, key) in PICKER_KEYS:
        return PICKER_KEYS[(screen, key)][1]
    if kind == 'opening':
        return 'The camera is opening a screen.'
    if kind == 'blocked':
        return 'Screen %04X is not on the PC\'s list: nothing is pressed here.' % screen
    if cursor_unknown(screen, page):
        return cursor_text()
    if key in SHOOTING_KEYS:
        return SHOOTING_ONLY
    if kind == 'playback':
        return 'OK is refused in playback (helper list).'
    if kind == 'menu' and key in ('PLAY', 'INFO'):
        return 'PLAY and INFO are refused in the menus (helper list).'
    if kind == 'menu' and page in NO_ENTER_PAGES:
        return 'OK and RIGHT are refused on page %d (%s): it leads to reset, erase or card screens.' % (
            page, PAGES.get(page, ''))
    if kind == 'menu':
        return 'Menu page %s is not on the helper list.' % page
    return 'Refused on this screen (helper list).'
