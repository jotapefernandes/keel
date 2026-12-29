import tempfile
import unittest
from pathlib import Path

from moodlesync import api, safehtml, sync
from moodlesync.models import Config

from tests.fake_moodle import FakeMoodle

PAGE = (b'<!DOCTYPE html><html><head><meta http-equiv="&#82;efresh" content="0;url=https://evil.test">'
        b'<meta charset="utf-8"></head><body><script>x()</script>'
        b'<iframe src="https://video.test/1"></iframe></body></html>')


class SafeHtml(unittest.TestCase):
    def test_policy_goes_first_and_refresh_is_removed(self):
        out = safehtml.protect(PAGE)
        self.assertTrue(out.startswith(b"<!DOCTYPE html><meta http-equiv=\"Content-Security-Policy\""))
        self.assertIn(b'<meta data-equiv="&#82;efresh"', out)  # desligada, nao apagada
        self.assertIn(b'<meta charset="utf-8">', out)
        self.assertIn(b"https://video.test/1", out)
        self.assertEqual(safehtml.protect(out), out)

    def test_utf16_page_is_also_covered(self):
        out = safehtml.protect("<script>x()</script>".encode("utf-16"))
        self.assertIn(safehtml.POLICY, out)
        self.assertIn(b"<script>", out)

    def test_downloaded_pages_are_protected_once(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            fake.add_file(101, 2, 900, "aula.html", PAGE)
            cfg = Config(fake.base_url, Path(tmp) / "root", Path(tmp) / "state", (101,))
            client = api.MoodleClient(fake.base_url, fake.token)
            sync.run(cfg, client)
            pages = [p for p in cfg.root.rglob("*.html") if p.name != "_INDEX.html"]
            self.assertEqual(len(pages), 1)
            self.assertIn(safehtml.POLICY, pages[0].read_bytes())
            pages[0].write_bytes(PAGE)  # como ficou quem baixou antes
            again = sync.run(cfg, client)
            self.assertEqual(again.downloaded, 0)
            self.assertIn(safehtml.POLICY, pages[0].read_bytes())
