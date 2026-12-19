"""Exercise CI pin replacement and source validation without changing the release."""
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'PC'))
import build_bridge as b
import run


class ReleaseTests(unittest.TestCase):
    def test_current(self):
        files, old = b.sources(ROOT)
        self.assertNotIn(b.BRIDGE, files)
        actual = (ROOT/b.BRIDGE).read_bytes()
        self.assertEqual(b.sha(actual), old)
        self.assertEqual(b.repack(files, old, actual)['SHA256SUMS'], (ROOT/'SHA256SUMS').read_bytes())
        self.assertEqual(run.verify((ROOT/b.BODY).resolve())['entrypoints']['bridge'], b.BINARY)

    def test_different_compiler_output(self):
        files, old = b.sources(ROOT)
        fake = b'non-executable pin fixture'
        result = b.repack(files, old, fake)
        new = b.sha(fake)
        self.assertNotEqual(old, new)
        self.assertEqual(json.loads(result[b.MANIFEST])['files'][b.BINARY], new)
        sums = {n:h for h,n in (r.split('  ') for r in result['SHA256SUMS'].decode().splitlines())}
        self.assertEqual(sums, {k:b.sha(v) for k,v in result.items() if k!='SHA256SUMS'})
        for name in ('checks/results.json',):
            self.assertIn(new.encode(), result[name])
        with self.assertRaises(ValueError):
            b.repack(files, '0'*64, fake)

    def test_gate_and_status(self):
        source = (ROOT/b.BODY/'pc/live1-wpd.cpp').read_text('utf8')
        self.assertEqual(source.count('->SendCommand('), 1)
        self.assertNotIn('EXECUTE_COMMAND_WITH_DATA_TO_WRITE', source)
        self.assertIn('gate(op, true, params.size())', source)
        self.assertIn('gate(op, false, params.size())', source)
        info = json.loads((ROOT/'checks/results.json').read_bytes())
        self.assertEqual(info['version'], '1.0')


if __name__ == '__main__':
    unittest.main()
