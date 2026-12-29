"""Calendario da escola: leitura, casamento com disciplinas e pasta de finalizadas."""
import dataclasses
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from moodlesync import agenda, api, app_api, config, layout, sync
from moodlesync.models import Config

from tests.fake_moodle import FakeMoodle

NOW = datetime.now(timezone.utc)


def event(title, days, zone="Europe/Paris"):
    start = NOW + timedelta(days=days)
    return {"title": title, "start": start.isoformat(), "end": (start + timedelta(hours=1)).isoformat(),
            "location": "A1", "zone": zone}


ICS = ("BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Coastal Biology - Exa\r\n men\r\nLOCATION:Room\\, 1\r\n"
       "DTSTART;TZID=Europe/Paris:20270118T140000\r\nDTEND:20270118T140000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def _reply_numbers() -> set:
    """Campos que o app le como numero em toda resposta, antes de olhar o resto."""
    source = (Path(__file__).parent.parent / "app" / "main.swift").read_text("utf-8")
    body = source[source.index("struct Reply: Decodable {"):]
    return set(re.findall(r"var (\w+): Int(?:64)?\?", body[:body.index("}")]))


class Reading(unittest.TestCase):
    def test_ics(self):
        (e,) = agenda.parse_ics(ICS)
        self.assertEqual((e["title"], e["location"], e["start"]),
                         ("Coastal Biology - Examen", "Room, 1", "2027-01-18T14:00:00+01:00"))
        with self.assertRaises(agenda.CalendarError):  # repeticoes nao expandidas enganariam
            agenda.parse_ics(ICS.replace("LOCATION", "RRULE:FREQ=WEEKLY\r\nLOCATION"))
        with self.assertRaises(agenda.CalendarError):
            agenda.parse_ics("<html>fora do ar</html>")

    def test_errors_never_show_the_link(self):
        with self.assertRaises(agenda.CalendarError) as caught:
            agenda.fetch("https://127.0.0.1:1/cal?login=eu&check=segredo")
        self.assertNotIn("segredo", str(caught.exception))

    def test_exam_is_read_from_the_session_name(self):
        self.assertTrue(agenda.is_exam("Coastal Biology - Soutenance TPs"))
        for title in ("Biology - Contrôle des populations", "Fieldwork - Fieldwork Lecture", "Test Engineering - Lecture"):
            self.assertFalse(agenda.is_exam(title), title)


class Matching(unittest.TestCase):
    COURSES = [{"id": 1, "name": "Foundations of Marine and Coastal Biology (F-1)"},
               {"id": 2, "name": "Coastal Biology (CB-2)"},
               {"id": 3, "name": "CHEMOR - Organic chemistry principles"}]

    def test_only_clear_matches(self):
        for name, wanted in (("Coastal Biology", 2), ("Organic chemistry principles", 3),
                             ("Foundations of Marine and Coastal Biology", 1),
                             ("Marine Physics", None), ("Fieldwork", None)):
            self.assertEqual(agenda.match(name, self.COURSES, {}), wanted, name)
        self.assertEqual(agenda.match("Fieldwork", self.COURSES, {"Fieldwork": 2}), 2)
        self.assertIsNone(agenda.match("Coastal Biology", self.COURSES, {"Coastal Biology": 0}))

    def test_finished_only_while_the_semester_still_runs(self):
        data = {"links": {}, "events": [event("Coastal Biology - a", -9), event(
            "Organic chemistry principles - b", 9)]}
        state = agenda.states(data, self.COURSES)
        self.assertEqual(state, {2: "finished", 3: "ongoing"})
        self.assertEqual(agenda.set_aside({1: "1", 2: "1", 3: "1"}, state), {2})
        self.assertEqual(agenda.set_aside({2: "1", 3: "2"}, state), set())  # semestre encerrado: tudo junto


class Commands(unittest.TestCase):
    def test_link_first_mac_as_backup_and_never_erased(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"MOODLESYNC_STATE_DIR": tmp}):
            cfg = Config("https://x.fr", Path(tmp) / "root", Path(tmp), ())
            app_api._write(cfg, "courses.json", [{"id": 2, "name": "Coastal Biology"}])
            mac = [event("Coastal Biology - Examen", 3, ""), event("Geology - a", 1, ""), event("Geology - b", 2, "")]
            broken = mock.patch.object(agenda, "fetch", side_effect=agenda.CalendarError("fora do ar"))
            with mock.patch.object(agenda, "get_link", return_value="https://x.fr/c"):
                with broken:
                    out = app_api.agenda_refresh(cfg, {"events": mac + [{"title": "sem data"}]})
                self.assertEqual((out["source"], out["count"], out["linkError"]), ("mac", 3, "fora do ar"))
                with broken:
                    self.assertEqual(app_api.agenda_refresh(cfg, {"events": []})["count"], 0)
                view = app_api.agenda_view(cfg, {})
                self.assertEqual(view["count"], 3)
                self.assertFalse(set(view) & _reply_numbers(), "o app descartaria a resposta inteira")
                self.assertEqual([e["course"] for e in view["exams"]], [2])
                self.assertEqual([u["key"] for u in view["unknown"]], ["Geology"])
                self.assertEqual(view["zone"], "Europe/Paris")
                with mock.patch.object(agenda, "fetch", return_value=[agenda.clean(event("Do link - a", 1))]):
                    self.assertEqual(app_api.agenda_refresh(cfg, {"events": mac})["source"], "link")


class Folders(unittest.TestCase):
    def test_finished_course_moves_aside_and_comes_back(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            tmp = Path(tmp)
            fake.courses.append({"id": 102, "shortname": "DB", "fullname": "Databases"})
            fake.contents[102] = []
            fake.add_section(102, 1, "Intro")
            fake.add_file(102, 1, 401, "sql.pdf", b"%PDF sql")
            cfg = Config(fake.base_url, tmp / "root", tmp / "state", (101, 102), group=True)
            client = api.MoodleClient(fake.base_url, fake.token)
            client.courses_by_field = lambda ids=None: [{"id": i, "categoryname": "IT-M1-S1"} for i in (101, 102)]
            sync.run(cfg, client)
            names = {c["id"]: agenda.subject(c["fullname"]) for c in fake.courses}
            files = sorted(p.name for p in cfg.root.rglob("*") if p.is_file())
            term = cfg.root / layout.my_folder() / "M1 S1"
            agenda.save(cfg.state_dir, {"events": [event(names[101] + " - a", -9), event(names[102] + " - b", 9)]})
            self.assertEqual(sync.run(cfg, client).downloaded, 0)
            self.assertEqual([p.name for p in (term / layout.finished_folder()).iterdir()],
                             [sync.sanitize(names[101], 120)])
            agenda.save(cfg.state_dir, {"events": [event(names[101] + " - a", -9), event(names[102] + " - b", -5)]})
            self.assertEqual(sync.run(cfg, client).downloaded, 0)
            self.assertFalse((term / layout.finished_folder()).exists())
            self.assertEqual(sorted(p.name for p in cfg.root.rglob("*") if p.is_file()), files)

    def test_hand_marked_course_moves_without_calendar_and_beats_it(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            tmp = Path(tmp)
            fake.courses.append({"id": 102, "shortname": "DB", "fullname": "Databases"})
            fake.contents[102] = []
            fake.add_section(102, 1, "Intro")
            fake.add_file(102, 1, 401, "sql.pdf", b"%PDF sql")
            cfg = Config(fake.base_url, tmp / "root", tmp / "state", (101, 102), group=True)
            client = api.MoodleClient(fake.base_url, fake.token)
            client.courses_by_field = lambda ids=None: [{"id": i, "categoryname": "IT-M1-S1"} for i in (101, 102)]
            sync.run(cfg, client)
            term = cfg.root / layout.my_folder() / "M1 S1"
            done = term / layout.finished_folder()
            marked = dataclasses.replace(cfg, closed=((101, True),))
            sync.run(marked, client)
            self.assertEqual(len(list(done.iterdir())), 1)
            sync.run(dataclasses.replace(cfg, closed=((101, True), (102, True))), client)
            self.assertEqual(len(list(done.iterdir())), 2)  # marcada a mao: aparece mesmo sendo todas
            over = dataclasses.replace(cfg, closed=((101, True), (102, True)), term_start="2020-02")
            self.assertEqual(agenda.set_aside({101: layout.tr("%dº semestre", "Semester %d") % 1},
                                              {101: "finished"}, dict(over.closed),
                                              layout.past_labels(over.term_start)), set())  # semestre passado
            sync.run(cfg, client)
            sync.run(dataclasses.replace(cfg, closed=((101, True),), semesters=((101, "M2 S1"),)), client)
            alone = cfg.root / layout.my_folder() / "M2 S1" / layout.finished_folder()
            self.assertEqual(len(list(alone.iterdir())), 1)  # sozinha no grupo, ainda assim vai
            sync.run(cfg, client)
            names = {c["id"]: agenda.subject(c["fullname"]) for c in fake.courses}
            agenda.save(cfg.state_dir, {"events": [event(names[101] + " - a", -9), event(names[102] + " - b", 9)]})
            sync.run(dataclasses.replace(cfg, closed=((101, False),)), client)
            self.assertFalse(done.exists())  # "em andamento" vale mais que o calendario
            config.save(marked)
            self.assertEqual(config.load(cfg.state_dir).closed, ((101, True),))
            for wanted, saved in ((True, (101,)), (True, (101,)), (False, ())):
                app_api.settings(config.load(cfg.state_dir), {"hide": [101, wanted]})
                self.assertEqual(config.load(cfg.state_dir).hidden, saved)

