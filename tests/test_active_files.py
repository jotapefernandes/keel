"""Arquivo do professor nao pode virar pagina com script nem tela de login falsa."""
import unittest

from moodlesync import agenda, safehtml


class ActiveFiles(unittest.TestCase):
    def test_types_the_browser_runs_open_as_text(self):
        for name in ("x.svg", "X.SVG", "a.xhtml", "a.xhtm", "a.mhtml", "a.webarchive"):
            self.assertEqual(safehtml.inert(name), name + ".txt")
        for name in ("aula.pdf", "a.html", "b.xml", "notes"):
            self.assertEqual(safehtml.inert(name), name)

    def test_frames_only_from_video_sites(self):
        rule = safehtml.POLICY.split(b"frame-src")[1].split(b";")[0]
        self.assertNotIn(b" https:;", rule + b";")
        self.assertNotIn(b"http:", rule.replace(b"https://", b""))
        self.assertIn(b"https://www.youtube.com", rule)

    def test_a_page_protected_by_an_older_version_is_tightened(self):
        old = safehtml.POLICY.replace(b"frame-src https://www.youtube.com", b"frame-src https:") + b"<p>x</p>"
        new = safehtml.protect(old)
        self.assertTrue(new.startswith(safehtml.POLICY))
        self.assertEqual(new.count(b"http-equiv"), 1)  # a regra antiga fica desligada
        self.assertEqual(safehtml.protect(new), new)

    def test_huge_calendar_is_refused(self):
        text = "BEGIN:VCALENDAR\n" + "BEGIN:VEVENT\nEND:VEVENT\n" * (agenda.MAX_EVENTS + 1)
        with self.assertRaises(agenda.CalendarError):
            agenda.parse_ics(text)


if __name__ == "__main__":
    unittest.main()
