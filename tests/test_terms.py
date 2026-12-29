"""Semestres do ponto de vista do aluno."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from moodlesync import api, app_api, config, i18n, layout, sync
from moodlesync.models import Config

from tests.fake_moodle import FakeMoodle


def stamp(year, month):
    return int(datetime(year, month, 15).timestamp())


class Terms(unittest.TestCase):
    def test_semester_counts_from_the_first_one(self):
        def label(start, seen):
            return layout.semester_label({"id": 1, "startdate": start}, "IT-M1-S1", {}, "2026-08", seen)

        i18n.set_language("pt")
        self.assertEqual(label(stamp(2019, 9), stamp(2026, 12)), "1º semestre")  # disciplina reaproveitada
        self.assertEqual(label(stamp(2019, 9), stamp(2027, 1)), "1º semestre")
        self.assertEqual(label(stamp(2027, 2), stamp(2027, 1)), "2º semestre")  # matricula antecipada
        self.assertEqual(label(0, stamp(2027, 2)), "2º semestre")
        self.assertEqual(label(0, stamp(2027, 8)), "3º semestre")
        self.assertEqual(layout.semester_label({"id": 1}, "IT-M1-S1", {}), "M1 S1")

    def test_first_seen_is_remembered(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("time.time", return_value=1000):
                layout.first_seen(Path(tmp), [1])
            self.assertEqual(layout.first_seen(Path(tmp), [1, 2])[1], 1000)

    def test_folders_move_on_the_next_sync_without_downloading_again(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            tmp = Path(tmp)
            cfg = Config(fake.base_url, tmp / "root", tmp / "state", (101,), group=True)
            client = api.MoodleClient(fake.base_url, fake.token)
            client.courses_by_field = lambda ids=None: [{"id": 101, "categoryname": "IT-M1-S1"}]
            sync.run(cfg, client)
            before = sorted(p.name for p in cfg.root.rglob("*") if p.is_file())
            now = datetime.now()
            cfg = Config(fake.base_url, tmp / "root", tmp / "state", (101,), group=True,
                         term_start="%d-%02d" % (now.year, now.month))
            self.assertEqual(sync.run(cfg, client).downloaded, 0)
            self.assertEqual([p.name for p in (cfg.root / layout.my_folder()).iterdir()],
                             [i18n.tr("%dº semestre", "Semester %d") % 1])
            self.assertEqual(sorted(p.name for p in cfg.root.rglob("*") if p.is_file()), before)
