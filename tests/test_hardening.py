import dataclasses
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moodlesync import api, app_api, config, report, sync
from moodlesync.models import Config, MoodleError

from tests.fake_moodle import FakeMoodle

C = 101


class Hardening(unittest.TestCase):
    def test_odd_addresses_are_refused(self):
        for url in ("https://a b.test", "https://x.test\\@evil.test", "https://x.test/\x00", "http://localhost.evil.test"):
            with self.assertRaises(ValueError, msg=url):
                config.validate_base_url(url)

    def test_huge_server_reply_is_refused(self):
        with FakeMoodle() as fake, mock.patch.object(api, "MAX_REPLY", 10):
            with self.assertRaises(MoodleError):
                api.MoodleClient(fake.base_url, fake.token).site_info()

    def test_hostile_titles_are_escaped_in_the_index(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            fake.add_file(C, 2, 900, "a\u202eexe.pdf", b"1")
            fake.module(C, 900)["name"] = '"><script>alert(1)</script>'
            cfg = Config(fake.base_url, Path(tmp) / "root", Path(tmp) / "state", (C,))
            sync.run(cfg, api.MoodleClient(fake.base_url, fake.token))
            from moodlesync.store import Store
            with Store(cfg.state_dir / "state.db") as store:
                report.write_all(cfg, store)
            pages = "".join(p.read_text() for p in cfg.root.rglob("_INDEX.html"))
            self.assertNotIn("<script>", pages)
            self.assertFalse([p for p in cfg.root.rglob("*") if "\u202e" in p.name])

    def test_no_space_stops_before_downloading(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            cfg = Config(fake.base_url, Path(tmp) / "root", Path(tmp) / "state", (C,))
            with mock.patch.object(sync, "SPARE", 10 ** 18), self.assertRaises(MoodleError):
                sync.run(cfg, api.MoodleClient(fake.base_url, fake.token))
            self.assertFalse([p for p in cfg.root.rglob("*") if p.is_file()])

    def test_changing_site_forgets_the_old_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            cfg = Config("https://old.test", state / "r", state, (1, 2), extra_ids=(3,))
            config.save(cfg)
            (state / "courses.json").write_text("[]")
            (state / "state.db").write_bytes(b"x")
            gone = []
            with mock.patch.object(app_api.keychain, "delete_token", gone.append):
                app_api.settings(cfg, {"url": "new.test"})
            new = config.load(state)
            self.assertEqual((new.base_url, new.course_ids, new.extra_ids), ("https://new.test", (), ()))
            self.assertEqual(gone, ["https://old.test"])
            self.assertFalse((state / "courses.json").exists() or (state / "state.db").exists())
            self.assertEqual(len(list(state.glob("state-*.db"))), 1)
