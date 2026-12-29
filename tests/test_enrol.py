"""Lista de disciplinas e se da para se matricular sozinho."""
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

    def courses_by_field(self, ids=None):
        ways = {1: ["self"], 2: ["self"], 3: ["self"], 4: ["self"], 5: ["manual", "guest"], 6: ["manual"], 7: ["self"]}
        return [{"id": 99, "fullname": "Site", "format": "site"}] + [
            {"id": i, "fullname": "Curso %d" % i, "categoryname": "M1", "enrollmentmethods": w,
             "contacts": [{"fullname": "Ana Souza"}], "summary": "<p>Um <b>resumo</b></p>"} for i, w in ways.items()]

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
    def test_every_course_is_listed_and_checked_only_on_demand(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"MOODLESYNC_STATE_DIR": tmp}), \
                mock.patch.object(app_api, "_client", lambda cfg: Stub()):
            cfg = Config("https://x.test", Path(tmp) / "root", Path(tmp), ())
            rows = {r["id"]: r for r in app_api.browse(cfg, {})["courses"]}
            self.assertEqual({i: r["enrol"] for i, r in rows.items()},
                             {1: "enrolled", 2: "check", 3: "check", 4: "check", 5: "checkguest", 6: "no", 7: "check"})
            self.assertEqual(rows[2]["teachers"], ["Ana Souza"])
            self.assertEqual(rows[2]["summary"], "Um resumo")
            self.assertEqual(rows[2]["url"], "https://x.test/enrol/index.php?id=2")
            states = {s["id"]: s for s in app_api.enrol_status(cfg, {"courses": [2, 3, 4, 5, 7, 555]})["states"]}
            self.assertEqual({i: s["enrol"] for i, s in states.items()},
                             {2: "open", 3: "key", 4: "closed", 5: "guest", 7: "unknown"})
            self.assertEqual(states[4]["reason"], "Inscrições encerradas")
            with mock.patch.object(app_api, "_client", lambda cfg: self.fail("a lista guardada basta")):
                self.assertEqual(len(app_api.browse(cfg, {})["courses"]), 7)
            self.assertTrue(app_api.enrol_check(cfg, {"course": 1})["enrolled"])
