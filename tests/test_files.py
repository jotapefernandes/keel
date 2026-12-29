"""Lista de arquivos do app, com quem enviou cada um."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from moodlesync import api, app_api, sync
from moodlesync.models import Config
from moodlesync.store import SCHEMA, Store

from tests.fake_moodle import FakeMoodle


class Files(unittest.TestCase):
    def test_author_reaches_the_list_even_for_files_already_there(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            cfg = Config(fake.base_url, Path(tmp) / "root", Path(tmp) / "state", (101,))
            client = api.MoodleClient(fake.base_url, fake.token)
            sync.run(cfg, client)
            self.assertTrue(all(f["author"] == "" for f in app_api.files(cfg, {})["files"]))
            fake.module(101, 201)["contents"][0]["author"] = "Marie <b>Dubois</b>"
            self.assertEqual(sync.run(cfg, client).downloaded, 0)
            rows = {f["name"]: f for f in app_api.files(cfg, {})["files"]}
            self.assertEqual(rows["Introduction.pdf"]["author"], "Marie Dubois")
            self.assertEqual(rows["Introduction.pdf"]["course"], next(c["fullname"] for c in fake.courses if c["id"] == 101))

    def test_database_from_an_older_version_is_upgraded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.db"
            old = sqlite3.connect(str(path))
            old.executescript(SCHEMA)
            old.close()
            with Store.snapshot(path) as store:
                self.assertEqual(store.files(1), [])
            with Store(path) as store:
                self.assertEqual(store.files(1), [])
