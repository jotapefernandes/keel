import plistlib
import tempfile
import unittest
from pathlib import Path

from moodlesync import schedule
from tests.test_ux_fakes import FakeRun


class ScheduleTest(unittest.TestCase):
    def test_plist_is_valid_with_absolute_paths(self):
        data = plistlib.loads(schedule.plist("/usr/bin/python3", Path("/opt/a b"), Path("/opt/state"), 17))
        self.assertEqual(data["ProgramArguments"],
                         ["/usr/bin/python3", "-m", "moodlesync", "sync", "--quiet"])
        self.assertEqual(data["StartCalendarInterval"], {"Minute": 17})
        self.assertNotIn("StartInterval", data)
        for value in (data["WorkingDirectory"], data["StandardOutPath"],
                      data["EnvironmentVariables"]["MOODLESYNC_STATE_DIR"]):
            self.assertTrue(value.startswith("/"))
        with self.assertRaises(ValueError):
            schedule.plist("python3", Path("/a"), Path("/b"))

    def test_install_and_uninstall_use_only_the_fake(self):
        run = FakeRun()
        with tempfile.TemporaryDirectory() as tmp:
            agents = Path(tmp) / "agents"
            path = schedule.install("/usr/bin/python3", Path(tmp), Path(tmp) / "state",
                                    agents_dir=agents, run=run)
            self.assertEqual(path.parent, agents)
            self.assertEqual([c[0][1] for c in run.calls], ["bootout", "bootstrap"])
            schedule.uninstall(agents_dir=agents, run=run)
            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
