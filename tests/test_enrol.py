"""Busca de disciplinas e se da para se matricular sozinho."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moodlesync import app_api
from moodlesync.models import Config, MoodleError


class Stub:
    def site_info(self):
        return {"userid": 1}

    def courses(self, userid):
        return [{"id": 1}]

    def search_courses(self, query, page, per_page):
        ways = {1: ["self"], 2: ["self"], 3: ["self"], 4: ["self"], 5: ["manual", "guest"], 6: ["manual"], 7: ["self"]}
        return {"total": 20, "courses": [
            {"id": i, "fullname": "Curso %d" % i, "categoryname": "M1", "enrollmentmethods": w,
             "summary": "<p>Um <b>resumo</b></p>"} for i, w in ways.items()]}

    def enrolment_methods(self, course_id):
        if course_id == 7:
            raise MoodleError("accessexception", "nao")
        status = {4: "Inscrições <b>encerradas</b>"}.get(course_id, True)
        return [{"id": course_id * 10, "type": "self", "status": status}]

    def self_enrol_info(self, instance):
        return {"status": "1", "enrolpassword": "Chave"} if instance == 30 else {"status": True}

    def guest_open(self, course_id):
        return True


class Enrol(unittest.TestCase):
    def test_each_result_says_whether_one_can_join(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"MOODLESYNC_STATE_DIR": tmp}), \
                mock.patch.object(app_api, "_client", lambda cfg: Stub()):
            cfg = Config("https://x.test", Path(tmp) / "root", Path(tmp), ())
            out = app_api.search(cfg, {"query": " redes "})
            rows = {r["id"]: r for r in out["courses"]}
            self.assertEqual({i: r["enrol"] for i, r in rows.items()},
                             {1: "enrolled", 2: "open", 3: "key", 4: "closed", 5: "guest", 6: "no", 7: "unknown"})
            self.assertEqual(rows[4]["reason"], "Inscrições encerradas")
            self.assertEqual(rows[2]["summary"], "Um resumo")
            self.assertEqual(rows[2]["url"], "https://x.test/enrol/index.php?id=2")
            self.assertTrue(out["more"])
            self.assertTrue(app_api.enrol_check(cfg, {"course": 1})["enrolled"])
            with self.assertRaises(MoodleError):
                app_api.search(cfg, {"query": "a"})
