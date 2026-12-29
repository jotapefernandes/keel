"""Professores de cada disciplina, para a busca do app."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moodlesync import app_api, config
from moodlesync.models import Config


class Stub:
    def site_info(self):
        return {"userid": 1}

    def courses(self, userid):
        return [{"id": 1, "fullname": "Redes"}, {"id": 2, "fullname": "Grafos"}]

    def courses_by_field(self, ids=None):
        return [{"id": 1, "categoryname": "M1", "contacts": [
            {"id": 7, "fullname": "Ana <b>Souza</b>"}, {"id": 7, "fullname": "Ana Souza"},
            {"id": 8, "fullname": "Jo\u202eão"}, {"id": 9, "fullname": ""}]}, {"id": 2}]


class Teachers(unittest.TestCase):
    def test_list_keeps_teachers_and_old_lists_say_unknown(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"MOODLESYNC_STATE_DIR": tmp}), \
                mock.patch.object(app_api, "_client", lambda cfg: Stub()), \
                mock.patch.object(app_api.keychain, "get_token", lambda url: None):
            cfg = Config("https://x.test", Path(tmp) / "root", Path(tmp), ())
            config.save(cfg)
            app_api.courses(cfg, {})
            rows = {r["id"]: r for r in app_api.status(app_api._cfg(), {})["courses"]}
            self.assertEqual(rows[1]["teachers"], ["Ana Souza", "João"])
            self.assertEqual(rows[2]["teachers"], [])
            app_api._write(cfg, "courses.json", [{"id": 1, "name": "Redes", "startdate": 0, "category": ""}])
            self.assertIsNone(app_api.status(app_api._cfg(), {})["courses"][0]["teachers"])
