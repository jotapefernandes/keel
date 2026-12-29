"""Semestres, outras disciplinas (visitante), idioma e mudanca de lugar."""
import dataclasses
import json
import tempfile
import unittest
from pathlib import Path

from moodlesync import api, config, layout, prefetch, report, sync, update
from moodlesync.models import MoodleError
from moodlesync.models import Config
from moodlesync.store import Store
from tests.fake_moodle import FakeMoodle

C = 101


class Groups(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        fake = FakeMoodle()
        self.fake = fake.__enter__()
        self.addCleanup(fake.__exit__, None, None, None)
        self.cfg = Config(self.fake.base_url, self.dir / "root", self.dir / "state", (C,))

    def client(self, category="IT-M1-S1", open_guest=True):
        client = api.MoodleClient(self.fake.base_url, self.fake.token)
        client.courses_by_field = lambda ids=None: [
            dict(c, categoryname=category) for c in self.fake.courses]
        client.guest_open = lambda course_id: open_guest
        return client

    def test_group_moves_existing_folder_without_download(self):
        sync.run(self.cfg, self.client())
        name = "Example Course (X-101)"
        note = self.cfg.root / name / "minhas notas.txt"
        note.write_text("x")
        self.cfg = dataclasses.replace(self.cfg, group=True)
        report = sync.run(self.cfg, self.client())
        self.assertEqual((report.downloaded, report.events), (0, ()))
        moved = self.cfg.root / "Minhas disciplinas" / "M1 S1" / name
        self.assertEqual((moved / "minhas notas.txt").read_text(), "x")
        with Store(self.cfg.state_dir / "state.db") as store:
            for item in store.items(C):
                if item.kind in ("file", "link") and item.status == "ok":
                    self.assertTrue((self.cfg.root / item.relpath).exists(), item.relpath)
        override = dataclasses.replace(self.cfg, semesters=((C, "Outro"),))
        sync.run(override, self.client())
        self.assertTrue((self.cfg.root / "Minhas disciplinas" / "Outro" / name).is_dir())
        self.assertFalse((self.cfg.root / "Minhas disciplinas" / "M1 S1").exists())

    def test_other_courses_only_while_open(self):
        self.fake.courses.append({"id": 500, "shortname": "O", "fullname": "Open one"})
        real = self.fake.courses
        client = self.client(category="Redes")
        client.courses = lambda userid: [c for c in real if c["id"] == C]
        self.fake.contents[500] = []
        self.fake.add_section(500, 900, "Aulas")
        self.fake.add_file(500, 900, 901, "a.pdf", b"a")
        cfg = dataclasses.replace(self.cfg, course_ids=(), extra_ids=(500,), group=True, language="en")
        self.assertEqual(sync.run(cfg, client).downloaded, 0)  # sem others nao toca
        self.assertEqual(sync.run(cfg, client, others=True).downloaded, 1)
        self.assertTrue((cfg.root / "Other courses" / "Redes" / "Open one").is_dir())
        client.guest_open = lambda course_id: False
        self.assertIn("no longer open", sync.run(cfg, client, others=True).errors[0])

    def test_no_empty_folders(self):
        self.fake.courses.append({"id": 600, "shortname": "E", "fullname": "Empty one"})
        self.fake.contents[600] = []
        self.fake.add_section(600, 700, "Nothing here")
        cfg = dataclasses.replace(self.cfg, course_ids=(C, 600))
        sync.run(cfg, self.client())
        with Store(cfg.state_dir / "state.db") as store:
            report.write_all(cfg, store)
        self.assertFalse((cfg.root / "Empty one").exists())
        empty = [p for p in cfg.root.rglob("*") if p.is_dir() and not any(p.iterdir())]
        self.assertEqual(empty, [])

    def test_prune_keeps_folders_with_user_files(self):
        sync.run(self.cfg, self.client())
        folder = next(p for p in self.cfg.root.rglob("*Algorithms") if p.is_dir())
        stale = folder.parent / "900 Old"
        stale.mkdir()
        sync.run(self.cfg, self.client())
        self.assertTrue(stale.is_dir())  # pasta criada pelo usuario nao e tocada

    def test_semester_label(self):
        self.assertEqual(layout.semester_label({"id": 1, "startdate": 0}, "IT-M1-S2", {}), "M1 S2")
        self.assertEqual(layout.semester_label({"id": 1, "startdate": 1788220800}, "A", {}), "2026-2027 S1")


if __name__ == "__main__":
    unittest.main()


class Parallel(unittest.TestCase):
    def test_many_files_arrive_intact_with_progress(self):
        with tempfile.TemporaryDirectory() as tmp, FakeMoodle() as fake:
            for i in range(30):
                fake.add_file(C, 2, 700 + i, "n%02d.pdf" % i, b"x" * (i + 1))
            cfg = Config(fake.base_url, Path(tmp) / "root", Path(tmp) / "state", (C,))
            seen = []
            report = sync.run(cfg, api.MoodleClient(fake.base_url, fake.token),
                              progress=lambda i, n, name, extra: seen.append(extra))
            self.assertEqual(report.errors, ())
            for i in range(30):
                found = list(cfg.root.rglob("* n%02d.pdf" % i))
                self.assertEqual([p.read_bytes() for p in found], [b"x" * (i + 1)])
            self.assertEqual(list(cfg.root.rglob("*.part")), [])
            self.assertFalse((cfg.root / ".ms-espera").exists())
            self.assertEqual(seen[-1]["done"], seen[-1]["total"])


class Optional_(unittest.TestCase):
    def test_others_flag_defaults_off_and_migrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config("https://x.test", Path(tmp) / "r", Path(tmp) / "s", (1,))
            config.save(cfg)
            self.assertFalse(config.load(cfg.state_dir).others_enabled)
            path = cfg.state_dir / "config.json"
            data = json.loads(path.read_text())
            del data["others_enabled"]
            data["extra_ids"] = [7]
            path.write_text(json.dumps(data))
            self.assertTrue(config.load(cfg.state_dir).others_enabled)

    def test_retries_when_server_pushes_back(self):
        calls = []

        class Flaky:
            def download(self, url, dest, max_bytes, on_chunk=None):
                calls.append(url)
                if len(calls) == 1:
                    raise MoodleError("http429", "calma")
                Path(dest).write_bytes(b"ok")
                return "sha", 2

        with tempfile.TemporaryDirectory() as tmp:
            node = type("N", (), {"fileurl": "u"})()
            fetcher = prefetch.Prefetcher(Flaky(), Path(tmp), [node], 10)
            self.assertEqual(fetcher.get(node, Path(tmp) / "f"), ("sha", 2))
            self.assertLess(fetcher.gate.limit, prefetch.WORKERS)
            fetcher.close()


class Resume(unittest.TestCase):
    def test_cancelled_download_is_reused(self):
        calls = []

        class Client:
            def download(self, url, dest, max_bytes, on_chunk=None):
                calls.append(url)
                Path(dest).write_bytes(b"abc")
                return "sha", 3

        node = type("N", (), {"fileurl": "u", "filesize": 3, "timemodified": 5})()
        with tempfile.TemporaryDirectory() as tmp:
            first = prefetch.Prefetcher(Client(), Path(tmp), [node], 10)
            first.pool.shutdown(wait=True)
            first.close(finished=False)  # cancelado antes de salvar na disciplina
            (first.folder / ".ms-meio.part").write_bytes(b"a")
            second = prefetch.Prefetcher(Client(), Path(tmp), [node], 10)
            second.get(node, Path(tmp) / "f")
            self.assertEqual((len(calls), (Path(tmp) / "f").read_bytes()), (1, b"abc"))
            second.close()
            self.assertFalse(first.folder.exists())


class Updates(unittest.TestCase):
    def test_installs_only_a_newer_tag(self):
        calls = []

        def run(args, cwd):
            calls.append(args[:2])
            return "v1.0.0\nv1.2.0\n" if args[1] == "tag" else "abc\n"

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            self.assertIsNone(update.check(source, run=run, require_signature=False))  # nao e um clone
            (source / ".git").mkdir()
            (source / ".installed").write_text("1.2.0")
            self.assertIsNone(update.check(source, run=run, require_signature=False))
            (source / ".installed").write_text("1.1.0")
            self.assertIsNone(update.check(source, run=run))  # sem chaves, nada entra
            self.assertEqual(update.check(source, run=run, require_signature=False), "1.2.0")
            self.assertIn(["bash", "app/build.sh"], calls)

    def test_empty_address_is_allowed_until_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config("", Path(tmp) / "r", Path(tmp) / "s", ())
            config.save(cfg)
            self.assertEqual(config.load(cfg.state_dir).base_url, "")
