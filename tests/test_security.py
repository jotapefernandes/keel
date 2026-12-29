import dataclasses
import subprocess
import tempfile
import unittest
from pathlib import Path

from moodlesync import api, app_api, sync
from moodlesync.models import Config

from tests.fake_moodle import FakeMoodle

C = 101


class Hostile(unittest.TestCase):
    """Nomes e enderecos maliciosos vindos do servidor."""

    def test_server_names_stay_inside_root_and_are_quarantined(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            fake.courses[0]["fullname"] = "../../../fora"
            for i, name in enumerate(["../../escapa.terminal", "/etc/passwd", "..", ".zshrc"]):
                fake.add_file(C, 2, 800 + i, name, b"x%d" % i)
            root = Path(tmp) / "a" / "root"
            cfg = Config(fake.base_url, root, Path(tmp) / "state", (C,))
            sync.run(cfg, api.MoodleClient(fake.base_url, fake.token))
            files = [p for p in Path(tmp).rglob("*") if p.is_file() and Path(tmp) / "state" not in p.parents]
            self.assertTrue(files)
            for path in files:
                self.assertIn(root, path.parents, path)
                self.assertFalse(path.name.startswith(".z"), path)
            downloaded = [p for p in files if p.suffix != ".webloc"]
            for path in downloaded:
                done = subprocess.run(["/usr/bin/xattr", "-p", "com.apple.quarantine", str(path)],
                                      capture_output=True)
                self.assertEqual(done.returncode, 0, path)

    def test_only_web_and_mail_links(self):
        for url in ("javascript:alert(1)", "file:///etc/passwd", "ssh://x", "x-apple.systempreferences:a"):
            self.assertIsNone(sync.webloc(url), url)

    def test_old_login_link_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config("https://x.test", Path(tmp) / "r", Path(tmp), ())
            app_api._write(cfg, "passport.json", {"value": "abc", "at": 0})
            with self.assertRaises(app_api.AuthError):
                app_api.login_finish(cfg, {"url": "moodlesync://token=AAAA"})
