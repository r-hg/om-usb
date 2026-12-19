"""Menu pages are read with 896-byte rows, also when a page record says 720 x 480 (design section 5).
The saved camera layers (first 345,600 bytes of each page, folder named by OMUSB_MENU_LAYOUT_DATA) are not in the kit; without them the
data test is skipped. The mock part always runs."""
import os, sys, unittest
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'pc'))
import ep7twin as twin  # noqa: E402

DATA = Path(os.environ.get('OMUSB_MENU_LAYOUT_DATA', 'menu-layout-data'))


def streak(raw, pitch, rows=380):
    a = np.frombuffer(raw[:pitch * rows], np.uint8).reshape(rows, pitch)[:, :700].astype(int)
    return float(np.abs(a[1:] - a[:-1]).mean())


class MenuLayout(unittest.TestCase):
    @unittest.skipUnless((DATA / 'plane_9_0.bin').is_file(), 'saved camera layers not present')
    def test_saved_layers_are_clean_at_896_not_720(self):
        for n in (11, 13):       # planes with content (plane 9 is one flat colour)
            raw = (DATA / ('plane_%d_0.bin' % n)).read_bytes() + (DATA / ('plane_%d_262144.bin' % n)).read_bytes()
            self.assertEqual(345600, len(raw))
            self.assertLess(streak(raw, 896), streak(raw, 720), n)

    def test_720x480_record_still_reads_with_896_rows(self):
        page = dict(slot=0, layer=0, dc_width=800, dc_height=600, bpp=8, stride=896, address=0, plane=0,
                    pitch=720, rows=480, x=0, y=0, row_stride=896)
        self.assertEqual((896, 8), twin.layout_of(page, 'vram'))
        raw = bytes(896 * 480)
        img = twin.decoded(raw, bytes(1024), page, (0, 0, 720, 480), 'vram', 'RGB', 32)
        self.assertEqual((720, 480), img.size)
        with self.assertRaisesRegex(Exception, 'unavailable rows'):
            twin.decoded(raw[:345600], bytes(1024), page, (0, 0, 720, 480), 'vram', 'RGB', 32)


if __name__ == '__main__':
    unittest.main()
