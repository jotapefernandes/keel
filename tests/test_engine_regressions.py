"""Falhas encontradas na validacao, para nao voltarem."""
import dataclasses
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from moodlesync import api, config, sync
from moodlesync.models import Config, MoodleError
from moodlesync.store import Store
from tests.fake_moodle import FakeMoodle

C = 101

KILLED = """
import os, signal, sys
from pathlib import Path
from moodlesync import sync
from moodlesync.models import Config
cfg = Config(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), (101,))
stop, real, count = int(sys.argv[4]), os.rename, [0]
def boom(a, b):
    count[0] += 1
    if count[0] == stop:
        os.kill(os.getpid(), signal.SIGKILL)
    real(a, b)
os.rename = boom
sync.renumber(cfg, 101, apply=True)
"""


class Regressions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        fake = FakeMoodle()
        self.fake = fake.__enter__()
        self.addCleanup(fake.__exit__, None, None, None)
        self.cfg = Config(self.fake.base_url, self.dir / "root", self.dir / "state", (C,))
        self.cfg.root.mkdir()

    def client(self):
        return api.MoodleClient(self.fake.base_url, self.fake.token)

    def sync(self, **kwargs):
        return sync.run(self.cfg, self.client(), **kwargs)

    def files(self):
        return sorted(str(p.relative_to(self.cfg.root)) for p in self.cfg.root.rglob("*"))

    def test_renumber_killed_midway_is_undone(self):
        self.sync()
        sections = self.fake.contents[C]
        sections.insert(0, sections.pop(2))
        self.sync()
        before = self.files()
        plan = sync.renumber(self.cfg, C)
        for stop_at in (3, 14):
            # processo novo (fork derruba o Python do macOS com caixa de erro)
            child = subprocess.run(
                [sys.executable, "-c", KILLED, self.cfg.base_url, str(self.cfg.root),
                 str(self.cfg.state_dir), str(stop_at)])
            self.assertEqual(child.returncode, -signal.SIGKILL)
            self.sync()
            self.assertEqual(self.files(), before)
            self.assertEqual(sync.renumber(self.cfg, C), plan)

    def test_renumber_oserror_is_undone(self):
        self.sync()
        sections = self.fake.contents[C]
        sections.insert(0, sections.pop(2))
        self.sync()
        before = self.files()
        real, count = os.rename, [0]

        def boom(a, b):
            count[0] += 1
            if count[0] == 5:
                raise PermissionError("travado")
            real(a, b)

        with mock.patch("os.rename", boom), self.assertRaises(PermissionError):
            sync.renumber(self.cfg, C, apply=True)
        self.assertEqual(self.files(), before)

    def test_linked_file_replaced_is_picked_up_next_day(self):
        entry = self.fake.file_entry(303, "td1.pdf", b"ONE", component="mod_label", filepath="/intro/")
        self.fake.module(C, 303)["description"] = '<a href="%s">td1</a>' % entry["fileurl"]
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.sync(now=start)
        self.fake.files[list(self.fake.files)[-1]] = b"TWO"
        later = self.sync(now=start + timedelta(hours=25))
        self.assertEqual([e.kind for e in later.events], ["updated"])
        found = sorted(p.read_bytes() for p in self.cfg.root.rglob("*td1*"))
        self.assertEqual(found, [b"ONE", b"TWO"])
        again = self.sync(now=start + timedelta(hours=50))
        self.assertEqual((again.downloaded, again.events), (0, ()))

    def test_missing_course_folder_is_an_error(self):
        self.sync()
        self.cfg = dataclasses.replace(self.cfg, root=self.dir / "other")
        report = self.sync()
        self.assertIn("nao existe", report.errors[0])
        with Store(self.cfg.state_dir / "state.db") as store:
            self.assertNotIn("deleted_locally", [i.status for i in store.items(C)])
        self.assertEqual(self.sync(restore=True).downloaded, 6)

    def test_entities_in_course_name(self):
        self.fake.courses[0]["fullname"] = "Algorithms &amp; Data"
        self.sync()
        self.assertTrue((self.cfg.root / "Algorithms & Data").is_dir())

    def test_different_siteurl_is_reported(self):
        client = self.client()
        real = client.site_info
        client.site_info = lambda: dict(real(), siteurl="https://outro.example")
        with self.assertRaises(MoodleError):
            sync.run(self.cfg, client)

    def test_second_file_in_resource_is_not_a_removal(self):
        self.sync()
        self.fake.add_file(C, 2, 201, "Annex.pdf", b"annex")
        report = self.sync()
        self.assertEqual([e.kind for e in report.events], ["new"])

    def test_page_url_is_rejected_as_base_url(self):
        for url in ("https://m.example/my/courses.php", "https://m.example/my/"):
            with self.assertRaises(ValueError):
                config.validate_base_url(url)


if __name__ == "__main__":
    unittest.main()
