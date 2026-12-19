"""Build-time compiler for the WPD allowlist. Keep the verified profile and binary together."""
from pathlib import Path
import hashlib,json,sys,re

def header(raw):
    p=json.loads(raw)
    def codes(values):
        codes=sorted(set(map(int,values)))
        if not codes or any(x<1 or x>65535 for x in codes):raise ValueError('invalid identifier')
        return ' || '.join('a==%d'%x for x in codes)
    def number(n):
        if type(n)!=int or not 0<n<=16777216:raise ValueError('invalid bound')
        return str(n)
    dev=p['device']
    if not all(re.fullmatch('[a-f0-9]{4}',dev[k]) for k in ('vid','pid')) or not re.fullmatch('[a-f0-9-]{36}',dev['interface']):
        raise ValueError('invalid device')
    exp=[]
    for key,rows in p['exposure'].items():
        n=len(rows)
        if not 1<=n<256 or sorted(z[0] for z in rows.values())!=list(range(1,n+1)):raise ValueError('bad property table')
        exp.append('(sid==%d && value<=%d)'%(int(key),n))
    if p['writes'] or not exp or len(p['osd']['sizes'])!=8:raise ValueError('unsupported profile')
    return '\n'.join([
        '// Generated from profile.json. Rebuild and test after every edit.',
        '#pragma once',
        'static constexpr char BODY_SHA[]="'+hashlib.sha256(raw).hexdigest()+'";',
        r'static constexpr wchar_t DEV_HEAD[]=LR"(\\?\usb#vid_'+dev['vid']+'&pid_'+dev['pid']+'#)";',
        'static constexpr wchar_t DEV_TAIL[]=L"#{'+dev['interface']+'}";',
        'static constexpr DWORD BODY_FIXED[]={'+','.join(map(number,p['osd']['sizes']))+'};',
        'static constexpr DWORD PIXELS='+number(p['osd']['page'])+', CHUNK='+number(p['osd']['chunk'])+', FRAME_MAX='+number(p['lv']['max'])+';',
        'static bool allowedRate(DWORD a){return a==0 || '+codes(map(int,p['lv']['rates'][1:]))+';}',
        'static bool allowedKey(DWORD a){return '+codes(p['keys'].values())+';}',
        'static bool allowedRead(DWORD a){return '+codes(p['sids'])+';}',
        'static bool allowedMode(DWORD a){return '+(codes(p['modes'].values()) if p['modes'] else 'false')+';}',
        'static bool allowedWrite(DWORD sid,DWORD value){return value>=1 && ('+' || '.join(exp)+');}',
        ''])
if __name__=='__main__':
    root=Path(sys.argv[1])
    dst=root/'pc/profile.h'
    dst.write_bytes(header((root/'profile.json').read_bytes()).encode('ascii'))
