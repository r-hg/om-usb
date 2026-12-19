"""Opt-in E-P7 1.1 download. No redirects, cookies, disk cache or URL logging."""
import hashlib
import http.client
import re
import ssl
import time
import urllib.parse
import xml.etree.ElementTree as ET
from contextlib import contextmanager

CATALOG = 'fw01.om-digitalsolutions.net'
HOST = 'dl01.om-digitalsolutions.net'
NAME = 'OLY_E_142_1100_0000_0000.BIN'
PATH = '/OMDS/FIRMWARES/0001/1420/' + NAME
SIZE = 111017984
BLOCK = 8 * 1024 * 1024
MAX_XML = 256 * 1024
CLIENT = 'FirmwareClient/1.0'


def request_xml():
    # Fixed model and prior release. The request never reads device or PC identity.
    return ("""<?xml version="1.0" encoding="UTF-8"?>
<firmware_demand><revision>0001</revision><mac_address>00:00:00:00:00:00</mac_address>
<time>{}</time><language>ENU</language><application>FWUT</application>
<type>0000</type><version>00005000</version><os>WIN</os><country_code>0001</country_code>
<hardwares><firmup_mode>0</firmup_mode><hardware_info>
<hard_code>OLYE142000000000</hard_code><firmware_version>00001000</firmware_version>
<serial_no>000000000</serial_no></hardware_info></hardwares></firmware_demand>"""
            .format(time.strftime('%Y%m%d%H%M%S', time.gmtime())).encode('ascii'))


@contextmanager
def _request(host, method, path, headers, data=None):
    link = http.client.HTTPSConnection(host, timeout=40, context=ssl.create_default_context())
    try:
        link.request(method, path, body=data, headers={
            'User-Agent': CLIENT, 'Accept-Encoding': 'identity', 'Connection': 'close', **headers})
        with link.getresponse() as response:
            yield response
    finally:
        link.close()


def _path(request):
    with request(CATALOG, 'POST', '/ww_inform/fcache.do',
                 {'Content-Type': 'application/xml; charset=UTF-8'}, request_xml()) as reply:
        if reply.status != 200:
            raise ValueError('catalog unavailable')
        data = reply.read(MAX_XML + 1)
    if len(data) > MAX_XML or b'<!' in data.upper().replace(b'<![CDATA[', b'') or b'\0' in data:
        raise ValueError('unexpected catalog')
    root = ET.fromstring(data)
    expected = dict(maker_code='OLY', model_id='1420', model_name='E-P7', hardware_kind='E',
                    version='1100', file_name=NAME, file_size=str(SIZE))
    rows = [row for row in root.findall('./firmwares/firmware_info')
            if all(len(row.findall(k)) == 1 and row.findtext(k) == v for k, v in expected.items())]
    if root.tag != 'firmware_result' or len(rows) != 1 or len(rows[0].findall('url')) != 1:
        raise ValueError('no unique E-P7 1.1 entry')
    url = rows[0].findtext('url') or ''
    if not re.fullmatch(r'[!-~]{1,8192}', url) or '#' in url:
        raise ValueError('invalid catalog URL')
    parts = urllib.parse.urlsplit(url)
    keys = urllib.parse.parse_qs(parts.query, strict_parsing=True, max_num_fields=6)
    if (parts.scheme != 'https' or parts.netloc != HOST or parts.path != PATH
            or not all(len(keys.get(k, [])) == 1 for k in ('Expires', 'Signature', 'Key-Pair-Id'))):
        raise ValueError('expected signed maker download')
    return PATH + '?' + parts.query


def download(digest, request=_request):
    """Resume from the first unread byte. Never use an unverified partial file."""
    try:
        path = _path(request)
        buf = bytearray()
        failures = 0
        while len(buf) < SIZE:
            start = len(buf)
            end = min(SIZE, start + BLOCK) - 1
            try:
                with request(HOST, 'GET', path, {'Range': 'bytes=%d-%d' % (start, end)}) as reply:
                    if (reply.status != 206 or reply.getheader('Content-Range') !=
                            'bytes %d-%d/%d' % (start, end, SIZE)
                            or reply.getheader('Content-Encoding', 'identity') != 'identity'
                            or reply.getheader('Content-Length') not in (None, str(end-start+1))):
                        raise ValueError('server did not confirm the requested range')
                    while len(buf) <= end:
                        piece = reply.read(min(65536, end+1-len(buf)))
                        if not piece:
                            raise EOFError()
                        if len(buf) + len(piece) > end+1:
                            raise ValueError('oversized response')
                        buf.extend(piece)
            except ssl.SSLError:
                raise
            except (OSError, http.client.HTTPException, EOFError):
                failures += 1
                if failures > 32:
                    raise ValueError('too many interrupted downloads')
        if len(buf) != SIZE or hashlib.sha256(buf).hexdigest() != digest:
            raise ValueError('official file hash mismatch')
        return bytes(buf)
    except (OSError, ValueError, http.client.HTTPException, ET.ParseError, LookupError) as exc:
        # Transport exceptions may include temporary signed URLs.
        reason = 'SHA-256 mismatch' if str(exc) == 'official file hash mismatch' else 'download failed'
        raise ValueError(reason + '. Stopped before build. Use the verified manual file.') from None
