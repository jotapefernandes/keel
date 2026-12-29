"""sync, probe, renumber contra o FakeMoodle, so em diretorios temporarios."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from moodlesync import sync
from moodlesync.api import MoodleClient
from moodlesync.models import AuthError, Config, ServiceUnavailable, SyncLocked
from moodlesync.store import Store
from tests.fake_moodle import COURSE_ID as C
from tests.fake_moodle import FakeMoodle

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)
NAME = "Example Course (X-101)"
BASICS = NAME + "/020 Python basics"
INTRO = BASICS + "/010 Introduction.pdf"
SCHEDULE = BASICS + "/020 Schedule.pdf"
SUB = BASICS + "/030 Expressions and variables"
TREE = [
    INTRO, SCHEDULE, SUB + "/010 Expressions.pdf", SUB + "/020 Variables.pdf",
    NAME + "/030 Algorithms/010 Exercises/010 ex1.py",
    NAME + "/030 Algorithms/010 Exercises/020 solutions/010 sol1.py",
    NAME + "/030 Algorithms/020 Python docs.webloc",
]


class Base(unittest.TestCase):
    def setUp(self):
        self.fake = FakeMoodle()
        self.addCleanup(self.fake.close)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cfg = Config(self.fake.base_url, self.tmp / "root", self.tmp / "state", (C,))
        self.client = MoodleClient(self.fake.base_url, self.fake.token)

    def sync(self, **kw):
        kw.setdefault("now", NOW)
        return sync.run(self.cfg, self.client, **kw)

    def files(self):
        root = self.cfg.root
        return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())

    def read(self, relpath):
        return (self.cfg.root / relpath).read_bytes()

    def rows(self):
        with Store(self.cfg.state_dir / "state.db") as store:
            return {r.key: r for r in store.items(C)}

    def downloads(self):
        return [r for r in self.fake.requests if "pluginfile" in r[1]]


class Sync(Base):
    def test_first_then_nothing(self):
        report = self.sync()
        self.assertEqual(report.errors, ())
        self.assertEqual(self.files(), sorted(TREE))
        self.assertFalse((self.cfg.root / NAME / "010 Généralités").exists())  # sem arquivos
        self.assertEqual((report.downloaded, report.first_sync_course_ids), (6, (C,)))
        self.assertEqual({e.kind for e in report.events}, {"new"})
        self.assertEqual(len(report.events), 7)
        label = self.rows()["l:303"]
        self.assertEqual((label.kind, label.relpath, label.number, label.title), ("label", None, 0, "Week 1"))

        self.fake.requests.clear()
        again = self.sync()
        self.assertEqual((again.downloaded, again.events, again.errors, again.first_sync_course_ids),
                         (0, (), (), ()))
        self.assertEqual(self.downloads(), [])
        self.assertEqual(self.files(), sorted(TREE))

    def test_new_version_keeps_annotated_file(self):
        self.sync()
        (self.cfg.root / SCHEDULE).write_bytes(b"my notes")
        self.fake.add_file(C, 2, 202, "Schedule.pdf", b"%PDF schedule v2", timemodified=2)
        report = self.sync()
        new = BASICS + "/020 Schedule (VERSÃO NOVA 2026-12-28).pdf"
        self.assertEqual([(e.kind, e.relpath) for e in report.events], [("updated", new)])
        self.assertEqual(self.read(SCHEDULE), b"my notes")
        self.assertEqual(self.read(new), b"%PDF schedule v2")
        self.assertEqual(self.rows()["f:202:main"].relpath, new)

    def test_same_bytes_is_not_news(self):
        self.sync()
        self.fake.add_file(C, 2, 202, "Schedule.pdf", b"%PDF schedule", timemodified=2)
        self.assertEqual(self.sync().events, ())
        self.assertEqual(self.files(), sorted(TREE))
        self.fake.requests.clear()
        self.sync()
        self.assertEqual(self.downloads(), [])

    def test_renamed_main_file_is_new_version(self):
        self.sync()
        module = self.fake.module(C, 202)
        module["contents"] = []
        self.fake.add_file(C, 2, 202, "Calendar.pdf", b"%PDF calendar")
        self.sync()
        self.assertIn(BASICS + "/020 Schedule (VERSÃO NOVA 2026-12-28).pdf", self.files())
        self.assertIn(SCHEDULE, self.files())

    def test_insert_reorder_rename_keep_numbers(self):
        self.sync()
        self.fake.add_file(C, 2, 210, "Between.pdf", b"b", index=1)
        modules = self.fake.section(C, 2)["modules"]
        modules.reverse()
        self.fake.module(C, 201)["name"] = "Renamed"
        self.fake.section(C, 2)["name"] = "Python"
        report = self.sync()
        self.assertEqual(len(report.events), 1)
        self.assertTrue(set(TREE) <= set(self.files()))
        rows = self.rows()
        self.assertNotIn(rows["f:210:main"].number, (10, 20, 30))
        self.assertLess(rows["f:202:main"].remote_pos, rows["f:201:main"].remote_pos)

    def test_moved_between_sections_stays_put(self):
        self.sync()
        module = self.fake.section(C, 2)["modules"].pop(0)
        self.fake.section(C, 1)["modules"].append(module)
        self.assertEqual(self.sync().events, ())
        self.assertEqual(self.files(), sorted(TREE))
        moves = sync.renumber(self.cfg, C, apply=True)
        self.assertIn(NAME + "/010 Généralités/010 Introduction.pdf", self.files())
        self.assertIn("f:201:main", [m.key for m in moves])

    def test_removed_and_deleted_locally(self):
        self.sync()
        self.fake.section(C, 2)["modules"].pop(0)
        (self.cfg.root / SCHEDULE).unlink()
        report = self.sync()
        self.assertEqual([(e.kind, e.relpath) for e in report.events], [("removed", INTRO)])
        self.assertEqual(self.read(INTRO), b"%PDF introduction")
        self.assertEqual(self.rows()["f:201:main"].status, "removed")
        self.assertEqual(self.rows()["f:202:main"].status, "deleted_locally")
        self.assertEqual(self.sync().events, ())
        self.assertNotIn(SCHEDULE, self.files())
        self.sync(restore=True)
        self.assertEqual(self.read(SCHEDULE), b"%PDF schedule")
        self.assertEqual(self.rows()["f:202:main"].status, "ok")

    def test_update_of_deleted_file_notifies_without_download(self):
        self.sync()
        (self.cfg.root / SCHEDULE).unlink()
        self.fake.add_file(C, 2, 202, "Schedule.pdf", b"new", timemodified=2)
        self.assertEqual([(e.kind, e.relpath) for e in self.sync().events], [("updated", None)])
        self.assertEqual(self.sync().events, ())
        self.assertNotIn(SCHEDULE, self.files())
        self.sync(restore=True)
        self.assertEqual(self.read(SCHEDULE), b"new")

    def test_restricted(self):
        self.fake.module(C, 201)["uservisible"] = False
        self.sync()
        self.assertEqual(self.rows()["r:201"].status, "restricted")
        self.assertNotIn(INTRO, self.files())
        self.fake.module(C, 201)["uservisible"] = True
        self.sync()
        self.assertNotIn("r:201", self.rows())
        intro = self.rows()["f:201:main"]
        self.assertLess(intro.number, self.rows()["f:202:main"].number)

        section = self.fake.section(C, 2)
        section.update(uservisible=False, modules=[])
        self.fake.section(C, 9).update(uservisible=False, modules=[])
        report = self.sync()
        self.assertEqual(report.events, ())
        rows = self.rows()
        self.assertEqual({rows[k].status for k in ("s:2", "f:201:main", "s:9", "f:204:main")},
                         {"restricted"})

    def test_failed_download_leaves_nothing_and_retries(self):
        for mode in ("download500", "truncated"):
            with self.subTest(mode=mode):
                self.cfg = Config(self.fake.base_url, self.tmp / mode, self.tmp / (mode + "-s"), (C,))
                self.fake.fail = mode
                report = self.sync()
                self.assertEqual(report.downloaded, 0)
                self.assertEqual(self.files(), [NAME + "/030 Algorithms/020 Python docs.webloc"])
                self.assertEqual(sum(e.kind == "failed" for e in report.events), 6)
                self.assertEqual(self.sync().events, ())  # avisa a falha uma vez so
                self.fake.fail = None
                report = self.sync()
                self.assertEqual((report.errors, report.downloaded), ((), 6))
                self.assertEqual(self.files(), sorted(TREE))

    def test_course_failure_does_not_remove(self):
        self.fake.courses.append({"id": 102, "shortname": "B", "fullname": "Other"})
        self.fake.contents[102] = []
        self.cfg = Config(self.cfg.base_url, self.cfg.root, self.cfg.state_dir, (C, 102, 999))
        self.sync()
        self.fake.fail_courses.add(C)
        self.fake.add_section(102, 50, "S")
        self.fake.add_file(102, 50, 501, "x.txt", b"x")
        report = self.sync()
        self.assertEqual(len(report.errors), 2)
        self.assertEqual([e.kind for e in report.events], ["new"])
        self.assertEqual({r.status for r in self.rows().values()}, {"ok"})

    def test_global_errors_propagate(self):
        self.fake.fail = "invalidtoken"
        with self.assertRaises(AuthError):
            self.sync()
        self.fake.fail = "servicedisabled"
        with self.assertRaises(ServiceUnavailable):
            self.sync()

    def test_malicious_names_stay_inside_root(self):
        self.fake.courses[0]["fullname"] = "../../escape"
        self.fake.section(C, 2)["name"] = ".."
        names = ["../../evil", "/etc/passwd", "a\x00b\nc", "é" * 300 + ".pdf", "dup.txt", "DUP.txt", "..."]
        for i, name in enumerate(names):
            module = self.fake.add_module(C, 1, 900 + i, "resource", name, contents=[])
            entry = self.fake.file_entry(900 + i, "f%d" % i, b"data %d" % i)
            entry["filename"] = name
            module["contents"] = [entry]
        folder = self.fake.add_module(C, 1, 950, "folder", "../f", contents=[
            self.fake.file_entry(950, "a", b"1"), self.fake.file_entry(950, "b", b"2")])
        folder["contents"][0]["filepath"] = "/../../"
        folder["contents"][1]["filename"] = "a"
        self.assertEqual(self.sync().errors, ())
        inside = [p for p in self.tmp.rglob("*") if p.is_file()]
        for path in inside:
            self.assertIn(path.relative_to(self.tmp).parts[0], ("root", "state"))
            self.assertLessEqual(len(path.name.encode("utf-8")), 255)
        self.assertFalse([p for p in self.cfg.root.rglob(".*")])
        self.assertEqual(len([r for r in self.rows().values() if r.status != "ok"]), 0)

    def test_user_file_is_never_overwritten(self):
        (self.cfg.root / BASICS).mkdir(parents=True)
        (self.cfg.root / INTRO).write_bytes(b"mine")
        (self.cfg.root / SCHEDULE).write_bytes(b"%PDF schedule")  # identico: adota
        self.sync()
        self.assertEqual(self.read(INTRO), b"mine")
        self.assertEqual(self.read(BASICS + "/010 Introduction (2).pdf"), b"%PDF introduction")
        self.assertEqual(self.rows()["f:202:main"].relpath, SCHEDULE)

    def test_size_limit_skips(self):
        self.cfg = Config(self.cfg.base_url, self.cfg.root, self.cfg.state_dir, (C,), max_file_mb=0)
        report = self.sync()
        self.assertEqual(report.errors, ())
        self.assertEqual(self.rows()["f:201:main"].status, "skipped")
        self.assertEqual(self.downloads(), [])

    def test_assignment_attachments(self):
        self.fake.add_module(C, 1, 800, "assign", "TP 1")
        entry = self.fake.file_entry(800, "sujet.pdf", b"tp", component="mod_assign")
        self.fake.assignments[C] = [{"cmid": 800, "introattachments": [entry]}]
        self.sync()
        self.assertIn(NAME + "/010 Généralités/010 TP 1/010 sujet.pdf", self.files())

    def test_announcements(self):
        self.assertNotIn("announcement", [e.kind for e in self.sync().events])
        self.fake.announcements[C].append({"id": 2, "subject": "Exam", "modified": 5})
        self.assertEqual([(e.kind, e.title) for e in self.sync().events], [("announcement", "Exam")])
        self.assertEqual(self.sync().events, ())

    def test_events_stay_pending_until_marked(self):
        report = self.sync()
        with Store(self.cfg.state_dir / "state.db") as store:
            pending = store.pending_events()
            self.assertEqual(tuple(pending), report.events)
            self.assertEqual(len(store.recent_events(C, 2)), 2)
            self.assertEqual(store.courses()[0].dirname, NAME)
            store.mark_notified([e.id for e in pending])
        with Store(self.cfg.state_dir / "state.db") as store:
            self.assertEqual(store.pending_events(), [])


class Safety(Base):
    def test_token_never_leaks(self):
        with FakeMoodle() as other:
            module = self.fake.module(C, 201)
            module["contents"][0]["fileurl"] = other.base_url + "/webservice/pluginfile.php/1/a.pdf"
            self.fake.section(C, 1)["summary"] = (
                '<a href="%s/webservice/pluginfile.php/1/b.pdf?token=%s">b</a> a@b.fr'
                % (other.base_url, self.fake.token))
            module["contents"][0]["author"] = "Some Person"
            report = self.sync()
            self.assertEqual(other.requests, [])
        self.assertIn(BASICS + "/010 Introduction.webloc", self.files())
        for method, path, params in self.fake.requests:
            self.assertEqual(method, "POST")
            self.assertNotIn(self.fake.token, path)
        dump = json.dumps(sync.probe(self.client, C))
        for secret in (self.fake.token, "Some Person", "a@b.fr"):
            self.assertNotIn(secret, dump)
        self.fake.fail = "download500"
        self.fake.add_file(C, 2, 202, "Schedule.pdf", b"v2", timemodified=2)
        report = self.sync()
        self.assertTrue(report.errors)
        self.assertNotIn(self.fake.token, repr(report) + repr(self.client))
        for path in self.tmp.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.fake.token.encode(), path.read_bytes(), str(path))

    def test_query_of_url_never_has_token(self):
        self.sync()
        import urllib.parse
        for method, path, params in self.fake.requests:
            self.assertEqual(urllib.parse.urlsplit(path).query, "")

    def test_redirect_is_not_followed(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import threading
        hits = []

        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                hits.append(self.path)
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(307 if "rest" in self.path else 302)
                self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = do_POST

        server = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        client = MoodleClient("http://127.0.0.1:%d" % server.server_address[1], "tok")
        with self.assertRaises(Exception):
            client.site_info()
        with self.assertRaises(Exception):
            client.download(client.base_url + "/pluginfile.php/1/a", self.tmp / "a", max_bytes=10)
        self.assertNotIn("/elsewhere", hits)


class DryRunRenumberLock(Base):
    def snapshot(self):
        return {str(p.relative_to(self.tmp)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.tmp.rglob("*")}

    def test_dry_run_writes_nothing(self):
        report = self.sync(dry_run=True)
        self.assertEqual(self.snapshot(), {})
        self.assertEqual((report.dry_run, report.downloaded, len(report.events)), (True, 0, 7))
        self.assertIn(INTRO, [e.relpath for e in report.events])
        self.sync()
        self.fake.add_file(C, 2, 210, "New.pdf", b"n")
        before = self.snapshot()
        self.assertEqual([e.kind for e in self.sync(dry_run=True).events], ["new"])
        self.assertEqual(self.snapshot(), before)

    def test_renumber(self):
        self.sync()
        self.assertEqual(sync.renumber(self.cfg, C), [])
        self.fake.add_file(C, 2, 202, "Schedule.pdf", b"v2", timemodified=2)
        self.sync()
        note = self.cfg.root / SUB / "my note.txt"
        note.write_bytes(b"note")
        modules = self.fake.section(C, 2)["modules"]
        modules[:] = [modules[2], modules[1], modules[0]]
        self.sync()
        before = self.snapshot()
        planned = sync.renumber(self.cfg, C)
        self.assertTrue(planned)
        self.assertEqual(self.snapshot(), before)

        contents = sorted(self.read(f) for f in self.files())
        moves = sync.renumber(self.cfg, C, apply=True)
        self.assertEqual(sorted(moves, key=repr), sorted(planned, key=repr))
        self.assertEqual(sorted(self.read(f) for f in self.files()), contents)
        sub = BASICS + "/010 Expressions and variables"
        self.assertEqual(self.read(sub + "/my note.txt"), b"note")
        for expected in (sub + "/010 Expressions.pdf", BASICS + "/020 Schedule.pdf",
                         BASICS + "/020 Schedule (VERSÃO NOVA 2026-12-28).pdf", BASICS + "/030 Introduction.pdf"):
            self.assertIn(expected, self.files())
        self.assertEqual(sync.renumber(self.cfg, C), [])
        self.fake.requests.clear()
        report = self.sync()
        self.assertEqual((report.events, report.errors, self.downloads()), ((), (), []))

    def test_concurrent_lock(self):
        with sync._lock(self.cfg.state_dir):
            with self.assertRaises(SyncLocked):
                self.sync()
        self.sync()


if __name__ == "__main__":
    unittest.main()
