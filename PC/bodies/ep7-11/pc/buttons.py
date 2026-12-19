"""E-P7 USB buttons. Decode current focus before any committing input."""
SAFE = (264, 514, 516, 517, 1026, 1027, 1028, 1029, 1031, 1032, 1033, 1034, 1035, 1036, 1037, 1038, 1039, 1040, 1041, 1042, 1043, 1044, 1045, 1046, 1047, 1048, 1049, 1050, 1051, 1052, 1053)
# Screens the camera draws over a running live picture: opening (201, 401, 406), ISO / flash / drive (202), focus points (405),
# the function menu (41C) and the profile page (41D). Live view carries on there while the camera says its picture runs.
LIVE = (0x201, 0x202, 0x401, 0x405, 0x406, 0x41c, 0x41d)
PLAY = (0x104, 1541, 1542, 1543, 1544, 1545, 1547, 1549, 1550, 1552, 1553, 0x616, 0x617, 0x618, 0x619, 0x61a, 1794, 1795, 1796, 1797, 1798, 2054, 2056)
# 3270 Slideshow opens screen 1202, which the PC may not press keys on: only a person could close it [camera, U5f].
RISK = (3270, 21, 82, 89, 269, 564, 861, 1463, 1642, 1688, 3009, 3239, 3252, 3254, 3290, 3320, 3321, 3420, 3493, 3494, 3551, 3554, 5008, 5029, 5030, 5093, 5094, 5099, 10003)
ROWS = {80: [10003, 111, 34, 1, 1038, 650], 81: [157, 650, 17, 605, 267, 478, 5011, 180], 82: [102, 652, 291, 826, 651, 1441, 1442], 83: [3270, 89, 3252, 3239, 3321, 3554, 3551], 84: [3324, 3325, 3326, 5067, 3327, 5068, 3328, 3329, 3330, 3332], 86: [5099, 20, 3009, 31, 19, 5008, 3290], 27: [860], 29: [267, 268, 269], 30: [479, 480, 481, 482, 5042], 122: [167, 765, 766, 5052], 117: [3270, 110, 101, 288, 283], 87: [65, 241, 5009, 81, 6000, 15131], 90: [3476, 1465, 37], 91: [3452, 3390, 36, 460, 155, 566], 92: [1043, 3447, 82], 93: [273, 112, 1147, 143, 35], 94: [173, 435, 436, 648], 97: [114, 174, 113, 317], 100: [234, 9, 428, 60], 101: [21, 3320, 3478], 104: [3254, 3420, 426, 32, 5060], 69: [564, 1642, 1688, 1463, 5029, 5030], 2: [297, 296, 298, 311, 299], 3: [118, 117, 119, 312], 4: [121, 120, 122, 313], 5: [124, 123, 125, 314], 6: [182, 181, 183, 315], 7: [127, 126, 128, 129, 316], 8: [211, 206, 205, 207, 208, 309, 209, 210], 9: [363, 370, 873], 10: [374], 11: [366, 375, 874], 12: [378], 13: [364, 371, 461, 463, 875, 887, 889], 14: [365, 372, 876, 877], 15: [595, 379, 878], 16: [367, 376, 879], 17: [377], 18: [368, 373, 880, 888, 890], 19: [369, 380, 881], 20: [468, 467, 882], 21: [661, 662, 883, 884], 22: [663, 664, 885, 886], 23: [1454, 1455, 1456], 24: [1461], 143: [909, 912], 144: [910, 913], 145: [911, 914], 146: [1651, 1653], 148: [974, 977, 981, 984], 149: [975, 978, 982, 985], 150: [976, 979, 983, 986], 151: [1652, 1654, 1678, 1679], 152: [370], 153: [873], 154: [375], 155: [874], 156: [371, 461, 463], 157: [875, 887, 889], 158: [372], 159: [876], 160: [877], 161: [379], 162: [878], 163: [376], 164: [879], 165: [373], 166: [880, 888, 890], 167: [380], 168: [881], 169: [467], 170: [882], 171: [662], 172: [883], 173: [884], 174: [664], 175: [885], 176: [886], 177: [1455], 178: [1456], 139: [658, 862, 865, 1086], 142: [1027, 1028, 1029], 70: [284, 567], 112: [1149, 1303, 865, 861], 42: [47, 48, 53, 51], 45: [1469, 1466, 1467, 1468], 44: [289, 305], 67: [273, 274, 275], 66: [361, 3487, 3488], 180: [1150, 1157], 181: [111], 182: [9]}
POPUPS = (18, 19, 20, 21, 22, 23, 24, 25, 29, 30, 31, 32, 37, 41, 60, 61, 62, 70, 73, 75, 76, 77, 78, 79, 80, 81, 82, 83, 84, 85, 86, 87, 88, 89, 90, 93, 98, 99, 107, 123, 125, 160, 161, 162, 185, 188, 189, 192, 199, 238, 317, 318, 328, 348, 358, 366, 370, 371, 372, 373, 374, 375, 376, 377, 378, 379, 380, 381, 382, 383, 384, 385, 386, 387, 388, 389, 390, 391, 392, 393, 394, 395, 396, 397, 398, 399, 400, 401, 402, 403, 404, 405, 406, 407, 408, 409, 410, 412, 413, 414, 416, 422, 424, 426, 431, 448, 449, 450, 451, 455)
NAMES = {3200: 'Off', 3453: 'AEL/AFL', 46: 'AEL', 69: 'AFL', 44: 'RECORDING_MOVIE', 3209: 'STOP_AF', 453: 'CHANGE_LV_STATE', 106: 'PREVIEW', 84: 'OTWB', 3340: 'AF_HOME', 88: 'MF_CHANGE', 22: 'RAW_CHANGE', 3317: 'TEST_TAKE', 3470: 'MYSET_1', 3471: 'MYSET_2', 3472: 'MYSET_3', 3473: 'MYSET_4', 285: 'TFT_BACKLIGHT', 15130: 'ACCESSORIES', 15132: 'LIVE_GUIDE', 3474: 'LV_MAGNIFY', 3550: 'MOVIE_TELECON', 473: 'HDR_BKT', 530: 'AE_BKT', 532: 'ART_BKT', 605: 'Bracketing', 568: 'PEAKING', 3557: 'FINDER_WATER_LEVEL', 1149: 'FOCUS_LIMIT_CHANGE', 1303: 'FIXED_FOCUS_CHANGE', 437: 'EVF_FN', 34: 'DIGITAL_ZOOM', 385: 'DIAL_LOCK', 426: 'TOUCH_PANEL_LOCK', 686: 'DIGITAL_SHIFT', 3558: 'SELECT_MODE_POWER_ZOOM', 6: 'SELECT_MODE_ISO', 9: 'SELECT_MODE_WB', 3552: 'SELECT_MODE_ISO_WB', 3553: 'SELECT_MODE_WB_ISO', 665: 'Multi-function', 3461: 'SELECT_MODE_EXPREV', 85: 'SELECT_MODE_AF_FRAME', 16: 'SELECT_MODE_STROBE', 3281: 'SELECT_MODE_TAKE_DRIVE', 295: 'SELECT_MODE_ANTI_SHAKE', 3560: 'Shortcut / mode guide', 3562: 'SELECT_MODE_AE_AF', 3561: 'SELECT_MODE_STB_MANUALSTB', 770: 'NATURAL_VIEW', 1078: 'OLD_LENS_REGISTRATION', 157: 'ANTISHAKE_CHANGE', 826: 'ANTISHAKE_CHANGE'}
MENU=0x1102
def custom(path):
    """Menu rows a custom firmware added, from PC/custom-menus.json: {"rows":{"80":[12001]},"danger":[12002]}. It can add rows to
    the six menus' known pages and mark rows as dangerous. It can never unblock a row om-usb already refuses."""
    import json
    if not path.is_file():return {},()
    try:
        d=json.loads(path.read_text('utf-8'));rows={int(k):[int(x) for x in v] for k,v in d.get('rows',{}).items()};danger=tuple(int(x) for x in d.get('danger',[]))
    except (ValueError,TypeError,AttributeError) as e:raise ValueError('custom-menus.json cannot be read: %s'%e)
    if set(d)-{'rows','danger','note'}:raise ValueError('custom-menus.json: only rows, danger and note are allowed')
    for pg,ids in rows.items():
        if pg not in ROWS:raise ValueError('custom-menus.json: page %d is not a known page'%pg)
        bad=[x for x in ids if not 0<x<=65535 or x in RISK]
        if bad:raise ValueError('custom-menus.json: row %d on page %d cannot be allowed'%(bad[0],pg))
    return rows,danger
CUSTOM=({},())
def _load():
    global RISK,CUSTOM
    from pathlib import Path
    rows,danger=custom(Path(__file__).resolve().parents[3]/'custom-menus.json')
    CUSTOM=rows,danger
    for pg,ids in rows.items():ROWS[pg]=ROWS[pg]+[x for x in ids if x not in ROWS[pg]]
    RISK=RISK+danger
_load()
NAV=(5,6,7,8,137,256,0x1205)
def menu_focus(page):
    # Returns validity and whether selecting or turning a dial is safe.
    if not 0<page<=0xffffffff:return False,False
    pg,level,item=page&255,(page>>8)&255,page>>16
    if level==3 and pg==255:return (item in POPUPS,)*2
    if pg not in ROWS:return False,False
    if level==0:return (pg in (80,81,82,83,84,86) and not item,)*2
    if level==2 and pg==81 and item in (0,1):return True,True
    if level not in (1,2) or not 0<item<=65535:return False,False
    if item not in ROWS[pg]:return True,False
    return True,item not in RISK
def permitted(screen,page,key):
    if key==135:return False  # USB PLAY is disabled.
    if key in (0x1208,0x1224):return screen==0x108
    if key not in (*NAV,4):return False
    if screen in SAFE:return True
    if screen in PLAY:return key in (7,8,256,0x1205)
    if screen!=MENU:return False
    if key==256 or key==137 and page in (27,139):return True
    valid,select=menu_focus(page)
    return valid and (select or key not in (4,8))
def dial_ok(screen,page):
    return screen in SAFE or screen in PLAY or screen==MENU and menu_focus(page)[1]
def exit_route(screen,page,sent):
    # Caller must see two stable receipts and independently verify the held leg.
    if screen==0x108:return None
    for key in ((256,135) if screen in PLAY else (256,137)):
        if ((screen,page),key) not in sent and permitted(screen,page,key):return key
    return None
def labels(v):
    valid=(v[9]==1 and v[4] in (2,4) and (v[37]==MENU or not v[33])
           and v[36]>>31 and not v[35])
    def detail(raw):
        return dict(code=raw,label=NAMES.get(raw,'Assignment '+str(raw))) if valid else dict(code=None,label='Unavailable')
    return {'Fn':detail((v[36]>>16)&32767),'AEL':detail(v[36]&65535)}
