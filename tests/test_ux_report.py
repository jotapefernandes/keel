import plistlib
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from moodlesync import report
from moodlesync.models import Config, Course, Event, ItemRow

NOW = datetime(2026, 1, 10, tzinfo=timezone.utc)
OLD = "2025-09-01T00:00:00+00:00"


def item(key, parent, kind, number, title, relpath, pos, status="ok"):
    return ItemRow(key, 1, parent, kind, number, "", title, relpath, pos, status, OLD, OLD)


class FakeStore:
    def __init__(self, items, events=()):
        self._items, self._events = items, list(events)

    def courses(self):
        return [Course(1, "ALG", "Algoritmos <b>", "Algoritmos")]

    def items(self, course_id):
        return sorted(self._items, key=lambda i: i.remote_pos)

    def recent_events(self, course_id, limit=100):
        return self._events[:limit]


class ReportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Moodle"
        self.cfg = Config("https://x.test", self.root, Path(tmp.name) / "s", (1,))
        self.index = self.root / "Algoritmos" / "_INDEX.html"

    def build(self, items, events=()):
        report.write_all(self.cfg, FakeStore(items, events), now=NOW)
        return self.index.read_text(encoding="utf-8")

    def test_order_follows_remote_pos_not_number(self):
        items = [
            item("s:1", None, "section", 10, "Secao", "Algoritmos/010 S", 0),
            item("f:2", "s:1", "file", 20, "Segundo", "Algoritmos/010 S/020.pdf", 1),
            item("f:1", "s:1", "file", 10, "Primeiro", "Algoritmos/010 S/010.pdf", 2),
        ]
        html = self.build(items)
        self.assertLess(html.index("Segundo"), html.index("Primeiro"))
        self.assertIn("(disciplina 1)", html)

    def test_escapes_and_encodes(self):
        items = [item("f:1", None, "file", 10, '<script>alert("x")</script>',
                      "Algoritmos/010 a#b?c%.pdf", 0)]
        event = Event(1, "new", 1, "A", items[0].title, items[0].relpath, "2026-01-09T00:00:00+00:00")
        html = self.build(items, [event])
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn('href="./010%20a%23b%3Fc%25.pdf"', html)
        self.assertNotIn("Algoritmos <b>", html)
        news = (self.root / "Algoritmos" / "_Novidades.md").read_text(encoding="utf-8")
        self.assertNotIn("<script>", news.replace("\\<", ""))

    def test_highlights_only_recent_events(self):
        items = [item("f:1", None, "file", 10, "Novo", "Algoritmos/010.pdf", 0),
                 item("f:2", None, "file", 20, "Antigo", "Algoritmos/020.pdf", 1)]
        events = [Event(1, "new", 1, "A", "Novo", "Algoritmos/010.pdf", "2026-01-09T00:00:00+00:00"),
                  Event(2, "new", 1, "A", "Antigo", "Algoritmos/020.pdf", OLD)]
        html = self.build(items, events)
        self.assertEqual(html.count(">NOVO<"), 1)

    def test_first_import_is_not_highlighted(self):
        items = [item("f:1", None, "file", 10, "A", "Algoritmos/010.pdf", 0)]
        stamp = "2026-01-09T00:00:00Z"
        items = [ItemRow(**dict(items[0].__dict__, first_seen=stamp))]
        html = self.build(items, [Event(1, "new", 1, "A", "A", "Algoritmos/010.pdf", stamp)])
        self.assertNotIn(">NOVO<", html)

    def test_no_external_resources(self):
        html = self.build([item("f:1", None, "file", 10, "A", "Algoritmos/010.pdf", 0)])
        for bad in ("<script", "<link", "<img", "src=", "@import", "url("):
            self.assertNotIn(bad, html)

    def test_webloc_links_to_http_only(self):
        (self.root / "Algoritmos").mkdir(parents=True)
        for name, url in (("a.webloc", "https://example.test/x"), ("b.webloc", "javascript:alert(1)")):
            (self.root / "Algoritmos" / name).write_bytes(plistlib.dumps({"URL": url}))
        html = self.build([item("l:1", None, "link", 10, "A", "Algoritmos/a.webloc", 0),
                           item("l:2", None, "link", 20, "B", "Algoritmos/b.webloc", 1)])
        self.assertIn('href="https://example.test/x"', html)
        self.assertNotIn("javascript:", html)

    def test_path_outside_root_is_not_linked(self):
        html = self.build([item("f:1", None, "file", 10, "A", "../../etc/passwd", 0)])
        self.assertNotIn("etc/passwd", html)

    def test_does_not_overwrite_user_file(self):
        self.index.parent.mkdir(parents=True)
        self.index.write_text("meu arquivo", encoding="utf-8")
        written = report.write_all(self.cfg, FakeStore([]), now=NOW)
        self.assertNotIn(self.index, written)
        self.assertEqual(self.index.read_text(encoding="utf-8"), "meu arquivo")

    def test_overwrites_own_file(self):
        (self.root / "Algoritmos").mkdir(parents=True)
        self.build([])
        self.assertIn("Depois", self.build([item("f:1", None, "file", 10, "Depois", None, 0)]))


if __name__ == "__main__":
    unittest.main()
