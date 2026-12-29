import unittest

from moodlesync import notify
from moodlesync.models import Event
from tests.test_ux_fakes import FakeRun


def event(n, course=1, kind="new", title=None):
    return Event(n, kind, course, "Disciplina %d" % course, title or "Arquivo %d" % n,
                 None, "2026-01-01T00:00:00+00:00")


class NotifyTest(unittest.TestCase):
    def test_hostile_text_is_passed_as_argv(self):
        run = FakeRun()
        hostile = 'x" ; "; do shell script "rm -rf ~'
        self.assertTrue(notify.send(hostile, hostile, run=run))
        argv = run.calls[0][0]
        self.assertEqual(argv[-3:], ["--", hostile, hostile])
        script = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
        self.assertFalse(any("rm -rf" in line for line in script))

    def test_control_characters_are_removed(self):
        run = FakeRun()
        notify.send("a\x00b", "c\nd", run=run)
        self.assertEqual(run.notifications, [("a b", "c d")])

    def test_one_per_course_max_five(self):
        events = [event(n, course=n % 8) for n in range(16)]
        groups = notify.group(events, ())
        self.assertEqual(len(groups), 5)
        self.assertEqual(sorted(i for _, _, ids in groups for i in ids), list(range(16)))
        self.assertEqual(len(notify.summarize(events[:2], ())), 2)

    def test_counts_by_kind(self):
        ((title, body),) = notify.summarize([event(1), event(2, kind="updated")], ())
        self.assertEqual(title, "Disciplina 1")
        self.assertIn("1 novo, 1 com versão nova", body)

    def test_first_sync_is_a_single_summary(self):
        events = [event(n, course=1 + n % 3) for n in range(30)]
        result = notify.summarize(events, (1, 2, 3))
        self.assertEqual(len(result), 1)
        self.assertIn("3 disciplinas, 30 itens", result[0][1])

    def test_nothing_to_say(self):
        self.assertEqual(notify.summarize([], (1,)), [])


if __name__ == "__main__":
    unittest.main()
