"""Photo list and copy tests.
Offline only: an in-memory camera; no device, card, flash or network.

New photos are found by comparing handle lists, and anything surprising about the other files is written to events.jsonl while the copy carries on. Copy checks that
still stop: wrong size, wrong JPEG start or end, or a file that does not decode."""
import contextlib, io, json, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pc"))
import ep7live1 as live  # noqa: E402
import test_controls  # noqa: E402


def make_jpeg(seed=1, size=(64, 48)):
    out = io.BytesIO()
    Image.new("RGB", size, ((seed * 37) % 256, (seed * 73) % 256, 90)).save(out, "JPEG", quality=85)
    return out.getvalue()


class Inventory(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(live.subprocess, "Popen", side_effect=AssertionError("no devices")).start()
        patch.object(time, "sleep", lambda n: None).start()

    def make(self, n_files=444):
        cam = test_controls.Buttons()
        cam.folder = Path(tempfile.mkdtemp(prefix="u5-inv-"))
        sample = make_jpeg(1)
        cam.blobs[test_controls.SAMPLE] = sample
        cam.files[test_controls.SAMPLE] = len(sample)
        base = make_jpeg(2)
        for i in range(2, n_files - 1):
            p = "/DCIM/100OLYMP/PC14%04d.JPG" % i
            cam.blobs[p] = base
            cam.files[p] = len(base)
            cam.dates[p] = "20261215T12%02d%02d|20261215T12%02d%02d" % ((i // 60) % 60, i % 60, (i // 60) % 60, i % 60)
        return cam, live.Session(cam)

    def run_cmd(self, s, cmd):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = s.command(cmd)
        self.assertEqual(0, rc)
        return buf.getvalue()

    def got(self, out):
        line = [l for l in out.splitlines() if l.startswith("GOT_PHOTOS ")][-1]
        return json.loads(line[len("GOT_PHOTOS "):])

    def events(self, s):
        p = s.folder / "events.jsonl"
        return [json.loads(l)["kind"] for l in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def add_body_photo(self, cam, seed=50):
        path = "/DCIM/100OLYMP/PC18%04d.JPG" % seed
        cam.blobs[path] = make_jpeg(seed)
        cam.files[path] = len(cam.blobs[path])
        cam.dates[path] = "20261218T0102%02d|20261218T0102%02d" % (seed % 60, seed % 60)
        cam.session_files += 1                     # the camera counts photos from either side
        return path

    def test_deleted_original_is_logged_not_fatal(self):
        cam, s = self.make()
        self.run_cmd(s, "connect")
        victim = "/DCIM/100OLYMP/PC140250.JPG"
        cam.files.pop(victim); cam.blobs.pop(victim)
        self.run_cmd(s, "shoot")
        m = self.got(self.run_cmd(s, "get-photos"))
        self.assertEqual(1, m["observed"])
        self.assertIn("handles_removed_before_copy", self.events(s))

    def test_body_photo_found_by_comparing_file_lists(self):
        cam, s = self.make(40)
        self.run_cmd(s, "connect")
        self.run_cmd(s, "shoot")
        self.add_body_photo(cam)
        out = self.run_cmd(s, "session")
        self.assertIn('"files_saved": 2', out)          # "2 new photos" comes from word 10
        m = self.got(self.run_cmd(s, "get-photos"))
        self.assertEqual((2, 2), (m["expected"], m["observed"]))
        self.assertNotIn("photo_count_mismatch", self.events(s))

    def test_count_mismatch_is_logged_not_fatal(self):
        cam, s = self.make(40)
        self.run_cmd(s, "connect")
        self.add_body_photo(cam)
        cam.session_files += 3                          # the camera claims more than the card shows
        m = self.got(self.run_cmd(s, "get-photos"))
        self.assertEqual(1, m["observed"])
        self.assertIn("photo_count_mismatch", self.events(s))

    def test_changed_existing_file_is_not_a_new_photo(self):
        cam, s = self.make(40)
        self.run_cmd(s, "connect")
        target = "/DCIM/100OLYMP/PC140010.JPG"
        cam.blobs[target] = make_jpeg(7, (80, 60)); cam.files[target] = len(cam.blobs[target])
        self.run_cmd(s, "shoot")
        m = self.got(self.run_cmd(s, "get-photos"))
        self.assertEqual(1, m["observed"])

    def test_undecodable_copy_stops(self):
        cam, s = self.make(40)
        self.run_cmd(s, "connect")
        path = self.add_body_photo(cam)
        cam.blobs[path] = b"\xff\xd8" + b"junk" * 40 + b"\xff\xd9"
        cam.files[path] = len(cam.blobs[path])
        cam.lax = True                                  # the transport's own checks pass; the decode check must catch it
        with self.assertRaises(Exception):
            self.run_cmd(s, "get-photos")

    def test_five_shots_copy_without_scanning_originals(self):
        cam, s = self.make(444)
        self.run_cmd(s, "connect")
        for _ in range(5):
            self.run_cmd(s, "shoot")
        before = len(cam.sent)
        m = self.got(self.run_cmd(s, "get-photos"))
        self.assertEqual((5, 5), (m["expected"], m["observed"]))
        o_handles = sum(len(x.split()) - 1 for x in cam.sent[before:] if x.startswith("O "))
        self.assertLess(o_handles, 20)                  # only the new files and the folders, never the 440 originals
        self.assertEqual(1, sum(1 for x in cam.sent if x == "L"))      # one cold list for the whole run
        self.assertEqual(1, cam.w[9])                   # reconnected by itself
        self.assertEqual(0, cam.session_files)

    def test_reread_option(self):
        cam, s = self.make(40)
        self.run_cmd(s, "connect")
        self.run_cmd(s, "shoot")
        m = self.got(self.run_cmd(s, "get-photos --verify-reread"))
        self.assertEqual(m["files"][0]["reread_sha256"], m["files"][0]["sha256"])

    def test_not_available_word_10(self):
        cam, s = self.make(40)
        cam.na_words = (10,)
        self.run_cmd(s, "connect")
        out = self.run_cmd(s, "shoot")
        self.assertIn("Photo saved.", out)               # no total shown, no stop
        info = s.read_session_block()
        self.assertIsNone(info["files_saved"])
        self.run_cmd(s, "get-photos")                    # carries on and finds the file by comparing lists

    def test_every_not_available_word_decodes(self):
        import struct
        words = [live.SESSION_MAGIC, 3, 0x7] + [0xFFFFFFFF] * 29
        info = live.decode_session_block(struct.pack("<32I", *words))
        for key in ("frames_published", "none_count", "none_reason", "files_saved", "rec_errors", "mem13", "mem19",
                    "tick_now", "last_frame_tick", "units_l1", "units_l2"):
            self.assertIsNone(info[key], key)
        self.assertEqual(0, info["photo_records_avail"])
        self.assertEqual(0.0, info["save_elapsed_s"])


if __name__ == "__main__":
    unittest.main()
