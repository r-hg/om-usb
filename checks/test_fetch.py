"""Static examples and an in-memory HTTPS substitute. No network or firmware required."""
import hashlib
import io
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'firmware'))
import build
import fetch as f

PAYLOAD = bytes(range(240))
GOOD = hashlib.sha256(PAYLOAD).hexdigest()
URL = 'https://' + f.HOST + f.PATH + '?Expires=1&amp;Key-Pair-Id=example&amp;Signature=temporary'
ROW = ('<firmware_info><model_name>E-P7</model_name><hardware_kind>E</hardware_kind>'
       '<model_id>1420</model_id><maker_code>OLY</maker_code><version>1100</version>'
       '<file_name>' + f.NAME + '</file_name><file_size>240</file_size><url>' + URL +
       '</url></firmware_info>')


class Reply(io.BytesIO):
    def __init__(self, data, status=200, **headers):
        super().__init__(data)
        self.status = status
        self.getheader = headers.get


class FetchTests(unittest.TestCase):
    def setUp(self):
        for p in (patch.object(f, 'SIZE', len(PAYLOAD)), patch.object(f, 'BLOCK', 80),
                  patch('http.client.HTTPSConnection', side_effect=AssertionError('network'))):
            p.start()
            self.addCleanup(p.stop)
        self.requests = []
        self.row = ROW
        self.mode = ''

    def request(self, host, verb, path, headers, body=None):
        if verb == 'POST':
            self.assertEqual((host, path), (f.CATALOG, '/ww_inform/fcache.do'))
            xml = ET.fromstring(body)
            for key, value in dict(hard_code='OLYE142000000000', firmware_version='00001000',
                                   mac_address='00:00:00:00:00:00', serial_no='000000000').items():
                self.assertEqual(xml.findtext('.//' + key), value)
            return Reply(('<firmware_result><firmwares>' + self.row +
                          '</firmwares></firmware_result>').encode())
        self.assertEqual((host, verb), (f.HOST, 'GET'))
        self.assertTrue(path.startswith(f.PATH + '?'))
        start, end = map(int, re.fullmatch(r'bytes=(\d+)-(\d+)', headers['Range']).groups())
        self.requests.append(start)
        part = PAYLOAD[start:end+1]
        fields = {'Content-Range': 'bytes %d-%d/240' % (start, end), 'Content-Length': str(len(part))}
        if self.mode == 'short' and start == 0:
            part = part[:19]
        if self.mode == 'disconnect' and start == 80 and self.requests.count(80) == 1:
            raise ConnectionResetError()
        if self.mode == 'empty':
            part = b''
        if self.mode == 'offset':
            fields['Content-Range'] = 'bytes 1-80/240'
        if self.mode == 'oversize':
            fields['Content-Length'] = '500'
        return Reply(part, {'redirect': 302, 'ignored': 200}.get(self.mode, 206), **fields)

    def test_success_and_resume(self):
        for mode, positions in [('', [0, 80, 160]), ('short', [0, 19, 99, 179]),
                                ('disconnect', [0, 80, 80, 160])]:
            self.mode, self.requests = mode, []
            self.assertEqual(f.download(GOOD, self.request), PAYLOAD)
            self.assertEqual(self.requests, positions)

    def test_bad_catalog(self):
        for row in ('', ROW * 2, '<', ROW.replace('1100', 'new'), ROW.replace('240', '241'),
                    ROW.replace('1420', '1250'), ROW.replace('https:', 'http:'),
                    ROW.replace(f.HOST, 'other.invalid'), ROW.replace('Signature=', 'wrong='),
                    ROW.replace(f.PATH, '/other'), '<!DOCTYPE bad>'):
            self.row = row
            with self.assertRaises(ValueError) as err:
                f.download(GOOD, self.request)
            self.assertNotIn('temporary', str(err.exception))
        self.assertFalse(self.requests)

    def test_bad_transport(self):
        for self.mode in ('redirect', 'ignored', 'offset', 'oversize', 'empty'):
            self.requests.clear()
            with self.assertRaises(ValueError):
                f.download(GOOD, self.request)
            self.assertLessEqual(len(self.requests), 33)

    def test_digest(self):
        with self.assertRaisesRegex(ValueError, 'SHA-256 mismatch'):
            f.download('wrong', self.request)

    def test_cli_refuses_conflict_or_missing(self):
        for opts in ([], ['--f'], ['--fetch', 'local.bin']):
            with patch.object(sys, 'argv', ['build.py'] + opts), patch.object(sys, 'stderr', io.StringIO()):
                with self.assertRaises(SystemExit) as error:
                    build.main()
                self.assertEqual(error.exception.code, 2)

    def test_cli_never_builds_bad_data(self):
        with patch.object(sys, 'argv', ['build.py', '--fetch', '--write']), \
             patch.object(f, 'download', return_value=PAYLOAD) as get, patch.object(build, 'build') as run:
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                build.main()
            get.assert_called_once_with(build.STOCK)
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
