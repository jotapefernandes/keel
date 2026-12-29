import base64
import hashlib
import io
import json
import os
import re
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from moodlesync import cli
from moodlesync.store import Store
from tests.fake_moodle import COURSE_ID, FakeMoodle
from tests.test_ux_fakes import FakeRun


class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.state, self.root = self.tmp / "state", self.tmp / "Moodle"
        env = mock.patch.dict(os.environ, {
            "MOODLESYNC_STATE_DIR": str(self.state),
            "MOODLESYNC_AGENTS_DIR": str(self.tmp / "agents"),
            "HOME": str(self.tmp / "home")})
        env.start()
        self.addCleanup(env.stop)
        self.fake = FakeMoodle()
        self.addCleanup(self.fake.close)
        self.run_fake = FakeRun()

    def cli(self, *argv, getpass_fn=None):
        out, err = io.StringIO(), io.StringIO()
        self.out = out
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv), run=self.run_fake,
                            input_fn=lambda prompt: self.fake.password_login[0],
                            getpass_fn=getpass_fn or (lambda prompt: self.fake.password_login[1]))
        self.text = out.getvalue() + err.getvalue()
        self.assertNotIn(self.fake.token, self.text)
        return code

    def setup_course(self):
        self.assertEqual(self.cli("init", "--url", self.fake.base_url, "--root", str(self.root)), 0)
        self.assertEqual(self.cli("login"), 0, self.text)
        self.assertEqual(self.cli("courses", "--select", str(COURSE_ID)), 0, self.text)

    def pending(self):
        with Store(self.state / "state.db") as store:
            return store.pending_events()

    def test_end_to_end(self):
        self.setup_course()
        self.assertEqual(self.cli("sync", "--dry-run"), 0, self.text)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.run_fake.notifications, [])

        self.assertEqual(self.cli("sync"), 0, self.text)
        self.assertEqual(len(self.run_fake.notifications), 1)
        self.assertIn("primeira", self.run_fake.notifications[0][0])
        self.assertEqual(self.pending(), [])
        course = next(p for p in self.root.iterdir() if p.is_dir())
        html = (course / "_INDEX.html").read_text(encoding="utf-8")
        tree = html[html.index('<ul class="tree">'):]
        positions = [tree.index(t) for t in
                     ("Introduction", "Schedule", "Expressions and variables</", "Algorithms</a>")]
        self.assertEqual(positions, sorted(positions))
        self.assertNotIn(">NOVO<", html)
        for href in re.findall(r'href="(\./[^"]+)"', html):
            from urllib.parse import unquote
            self.assertTrue((course / unquote(href)).exists(), href)
        self.assertTrue((course / "_Novidades.md").exists())
        self.assertTrue((self.root / "_INDEX.html").exists())
        for path in list(self.state.iterdir()) + [course / "_INDEX.html"]:
            data = path.read_bytes()
            self.assertNotIn(self.fake.token.encode(), data, path)
            self.assertNotIn(self.fake.password_login[1].encode(), data, path)

        time.sleep(1.1)  # datas têm resolução de 1 s; separa da primeira importação
        self.fake.add_file(COURSE_ID, 2, 299, "Extra.pdf", b"extra")
        self.assertEqual(self.cli("sync", "--quiet"), 0, self.text)
        self.assertEqual(len(self.run_fake.notifications), 2)
        self.assertIn("Extra", self.run_fake.notifications[1][1])
        self.assertIn(">NOVO<", (course / "_INDEX.html").read_text(encoding="utf-8"))
        self.assertEqual(self.cli("open"), 0)
        self.assertEqual(self.run_fake.calls[-1][0][0], "/usr/bin/open")

    def test_event_stays_pending_when_notification_fails(self):
        self.setup_course()
        self.run_fake.notify_ok = False
        self.assertEqual(self.cli("sync"), 0, self.text)
        self.assertTrue(self.pending())
        self.run_fake.notify_ok = True
        self.assertEqual(self.cli("sync"), 0, self.text)
        self.assertEqual(self.pending(), [])

    def test_auth_error_notifies_once_until_next_success(self):
        self.setup_course()
        self.fake.fail = "invalidtoken"
        self.assertEqual(self.cli("sync"), 3, self.text)
        self.assertEqual(self.cli("sync"), 3)
        self.assertEqual(len(self.run_fake.notifications), 1)
        self.fake.fail = None
        self.assertEqual(self.cli("sync"), 0, self.text)
        self.run_fake.keychain.clear()
        before = len(self.run_fake.notifications)
        self.assertEqual(self.cli("sync"), 3)
        self.assertEqual(len(self.run_fake.notifications), before + 1)

    def test_exit_codes(self):
        self.assertEqual(self.cli("sync"), 2)
        self.assertEqual(self.cli("init", "--url", self.fake.base_url, "--root", str(self.root)), 0)
        self.assertEqual(self.cli("sync"), 2)  # nenhuma disciplina
        self.assertEqual(self.cli("courses"), 3)
        self.assertEqual(self.cli("login", getpass_fn=lambda p: "errada"), 3)
        self.assertEqual(self.cli("login"), 0)
        self.assertEqual(self.cli("courses", "--select", "999"), 1)
        self.assertEqual(self.cli("courses", "--select", str(COURSE_ID)), 0)
        self.fake.fail_courses.add(COURSE_ID)
        self.assertEqual(self.cli("sync"), 1, self.text)
        self.fake.fail = "servicedisabled"
        self.assertEqual(self.cli("sync"), 4, self.text)

    def test_sso_login(self):
        self.cli("init", "--url", self.fake.base_url)

        def paste(signature_ok):
            def fn(prompt):
                url = re.search(r"https?://\S+launch\.php\S+", self.out.getvalue()).group(0)
                passport = parse_qs(urlsplit(url).query)["passport"][0]
                base = self.fake.base_url if signature_ok else "https://other.test"
                raw = "%s:::%s" % (hashlib.md5((base + passport).encode()).hexdigest(), self.fake.token)
                return "moodlemobile://token=" + base64.b64encode(raw.encode()).decode()
            return fn

        self.assertEqual(self.cli("login", "--sso", getpass_fn=paste(False)), 3)
        self.assertEqual(self.run_fake.keychain, {})
        self.assertEqual(self.cli("login", "--sso", getpass_fn=paste(True)), 0, self.text)
        self.assertEqual(self.run_fake.keychain, {self.fake.base_url: self.fake.token})

    def test_probe_renumber_and_schedule(self):
        self.setup_course()
        self.assertEqual(self.cli("probe", str(COURSE_ID)), 0)
        self.assertEqual(json.loads(self.out.getvalue())["course_id"], COURSE_ID)
        self.cli("sync")
        self.assertEqual(self.cli("renumber", str(COURSE_ID)), 0, self.text)
        section = next(s for s in self.fake.contents[COURSE_ID] if s["id"] == 2)
        section["modules"].reverse()
        self.cli("sync")
        before = sorted(map(str, self.root.rglob("*.pdf")))
        self.assertEqual(self.cli("renumber", str(COURSE_ID)), 0, self.text)
        self.assertIn("->", self.text)
        self.assertEqual(sorted(map(str, self.root.rglob("*.pdf"))), before)
        self.assertEqual(self.cli("renumber", str(COURSE_ID), "--apply"), 0, self.text)
        self.assertNotEqual(sorted(map(str, self.root.rglob("*.pdf"))), before)

        with mock.patch.object(cli, "_project_dir", lambda: self.tmp / "app"):
            self.assertEqual(self.cli("schedule", "install"), 0, self.text)
        self.assertTrue(list((self.tmp / "agents").glob("*.plist")))
        self.assertEqual(self.cli("schedule", "status"), 0)
        self.assertEqual(self.cli("schedule", "uninstall"), 0)
        self.assertFalse(list((self.tmp / "agents").glob("*.plist")))
        with mock.patch.object(cli, "_project_dir", lambda: self.tmp / "home" / "Desktop" / "app"):
            self.assertEqual(self.cli("schedule", "install"), 1)

    def test_public_config_request_has_no_token(self):
        answer = io.BytesIO(b'[{"error":false,"data":{"typeoflogin":1}}]')
        with mock.patch("urllib.request.urlopen", return_value=answer) as opened:
            self.assertEqual(cli._public_config("https://x.test"), {"typeoflogin": 1})
        request = opened.call_args[0][0]
        self.assertEqual(request.full_url, "https://x.test/lib/ajax/service.php")
        self.assertIn(b"tool_mobile_get_public_config", request.data)
        self.assertNotIn(b"token", request.data)

    def test_doctor(self):
        self.setup_course()
        public = {"enablewebservices": 1, "enablemobilewebservice": 1, "typeoflogin": 2}
        with mock.patch.object(cli, "_public_config", lambda url: public):
            self.assertEqual(self.cli("doctor"), 0, self.text)
        self.assertIn("login --sso", self.text)
        with mock.patch.object(cli, "_public_config", lambda url: dict(public, enablemobilewebservice=0)):
            self.assertEqual(self.cli("doctor"), 4)
        self.assertEqual(self.cli("doctor"), 0)  # o falso não implementa a consulta pública
        self.assertIn("[?]", self.text)


if __name__ == "__main__":
    unittest.main()
