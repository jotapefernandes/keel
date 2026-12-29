"""numbering, tree, auth, api, config."""
from __future__ import annotations

import base64
import hashlib
import stat
import tempfile
import unittest
from pathlib import Path

from moodlesync import api, auth, config, numbering, tree
from moodlesync.models import AuthError, Config, MoodleError, ServiceUnavailable
from tests.fake_moodle import COURSE_ID, FakeMoodle


def ordered(existing, keys):
    merged = dict(existing)
    merged.update(numbering.assign(existing, keys))
    return {k: numbering.label(*merged[k]) for k in keys}


class Numbering(unittest.TestCase):
    def test_first_time(self):
        self.assertEqual(ordered({}, list("abc")), {"a": "010", "b": "020", "c": "030"})

    def test_middle_start_end(self):
        old = {"a": (10, ""), "b": (20, "")}
        self.assertEqual(ordered(old, ["a", "x", "b"])["x"], "015")
        self.assertEqual(ordered(old, ["x", "a", "b"])["x"], "005")
        self.assertEqual(ordered(old, ["a", "b", "x"])["x"], "030")

    def test_several_together(self):
        got = ordered({"a": (10, ""), "b": (20, "")}, ["a", "x", "y", "z", "b"])
        self.assertEqual(list(got.values()), sorted(got.values()))
        self.assertEqual(len(set(got.values())), 5)

    def test_exhausted_interval_uses_letters(self):
        old = {"a": (19, ""), "b": (20, "")}
        self.assertEqual(ordered(old, ["a", "x", "b"])["x"], "019b")
        for count in (1, 3, 40):
            new = ["n%d" % i for i in range(count)]
            got = ordered({"a": (19, "b"), "b": (19, "c")}, ["a"] + new + ["b"])
            names = [v + " t" for v in got.values()]
            self.assertEqual(names, sorted(names))
            self.assertEqual(len(set(names)), count + 2)

    def test_before_first_possible_number(self):
        got = ordered({"a": (1, "")}, ["x", "y", "a"])
        self.assertLess(got["x"], got["y"])
        self.assertLess(got["y"] + " ", got["a"] + " ")

    def test_reorder_never_changes_old_numbers(self):
        old = {"a": (10, ""), "b": (20, ""), "c": (30, "")}
        new = numbering.assign(old, ["c", "x", "a", "b"])
        self.assertEqual(set(new), {"x"})
        self.assertNotIn(new["x"], old.values())
        self.assertEqual(old, {"a": (10, ""), "b": (20, ""), "c": (30, "")})


class Tree(unittest.TestCase):
    base = "https://m.example"

    def build(self):
        with FakeMoodle() as fake:
            return tree.build(fake.contents[COURSE_ID], fake.base_url)

    def test_order_and_subsection_in_place(self):
        root = self.build()
        self.assertEqual([n.title for n in root.children],
                         ["Généralités", "Python basics", "Algorithms"])
        basics = root.children[1]
        self.assertEqual([n.title for n in basics.children],
                         ["Introduction", "Schedule", "Expressions and variables"])
        sub = basics.children[2]
        self.assertEqual((sub.key, sub.kind), ("s:9", "section"))
        self.assertEqual([n.filename for n in sub.children], ["Expressions.pdf", "Variables.pdf"])
        self.assertEqual([n.kind for n in root.children[2].children], ["folder", "link", "label"])

    def test_restricted_stealth_and_embedded_links(self):
        contents = [
            {"id": 1, "name": "A &amp; B",
             "summary": '<a href="%s/pluginfile.php/5/course/section/1/a%%20b.pdf">x</a>'
                        '<a href="https://evil.example/pluginfile.php/1/c.pdf">y</a>' % self.base,
             "modules": [{"id": 2, "modname": "resource", "name": "Secret", "uservisible": False}]},
            {"id": -1, "name": "", "modules": [{"id": 3, "modname": "quiz", "name": "Q"}]},
        ]
        root = tree.build(contents, self.base)
        first, other = root.children
        self.assertEqual(first.title, "A & B")
        self.assertEqual([(n.filename, n.restricted) for n in first.children],
                         [("a b.pdf", False), (None, True)])
        self.assertEqual((other.title, other.key, other.children), ("Outros", "s:-1", []))


class Auth(unittest.TestCase):
    url = "https://m.example/moodle"

    def pasted(self, url, passport, scheme="moodlemobile"):
        raw = "%s:::abc123:::priv" % hashlib.md5((url + passport).encode()).hexdigest()
        return "%s://token=%s" % (scheme, base64.b64encode(raw.encode()).decode())

    def test_parse_launch_token(self):
        for scheme in ("moodlemobile", "univapp"):
            got = auth.parse_launch_token(" %s\n" % self.pasted(self.url, "42", scheme), self.url + "/", "42")
            self.assertEqual(got, "abc123")
        for bad in (self.pasted(self.url, "43"), self.pasted("https://other.example", "42"),
                    "moodlemobile://token=!!!", "nada"):
            with self.assertRaises(ValueError):
                auth.parse_launch_token(bad, self.url, "42")

    def test_launch_url(self):
        got = auth.launch_url(self.url, "42", "moodle_mobile_app")
        self.assertIn("/moodle/admin/tool/mobile/launch.php?service=moodle_mobile_app&passport=42", got)

    def test_password_login_and_errors(self):
        with FakeMoodle() as fake:
            user, password = fake.password_login
            self.assertEqual(auth.token_from_password(
                fake.base_url, user, password, "moodle_mobile_app"), fake.token)
            self.assertEqual([r for r in fake.requests if password in r[1]], [])
            with self.assertRaises(AuthError):
                auth.token_from_password(fake.base_url, user, "wrong", "moodle_mobile_app")
            client = api.MoodleClient(fake.base_url, fake.token)
            fake.fail = "invalidtoken"
            with self.assertRaises(AuthError):
                client.site_info()
            fake.fail = "servicedisabled"
            with self.assertRaises(ServiceUnavailable):
                client.site_info()
            with self.assertRaises(ServiceUnavailable):
                api.MoodleClient(fake.base_url + "/nowhere", fake.token).site_info()


class Api(unittest.TestCase):
    def test_flatten(self):
        self.assertEqual(api.flatten({"a": [1, {"b": True}], "c": None}),
                         [("a[0]", "1"), ("a[1][b]", "1")])

    def test_pluginfile_url(self):
        base = "https://m.example/sub"
        self.assertEqual(
            api.pluginfile_url(base, base + "/pluginfile.php/1/a b.pdf?token=zzz&forcedownload=1"),
            base + "/webservice/pluginfile.php/1/a%20b.pdf?forcedownload=1")
        for bad in ("https://evil.example/sub/webservice/pluginfile.php/1/a",
                    "http://m.example/sub/webservice/pluginfile.php/1/a",
                    "https://m.example:444/sub/webservice/pluginfile.php/1/a",
                    "https://u@m.example/sub/webservice/pluginfile.php/1/a",
                    "https://m.example/sub/mod/url/view.php?id=1"):
            self.assertIsNone(api.pluginfile_url(base, bad), bad)

    def test_download_limit_leaves_nothing(self):
        with FakeMoodle() as fake, tempfile.TemporaryDirectory() as tmp:
            url = fake.contents[COURSE_ID][1]["modules"][0]["contents"][0]["fileurl"]
            dest = Path(tmp) / "x"
            with self.assertRaises(MoodleError) as caught:
                api.MoodleClient(fake.base_url, fake.token).download(url, dest, max_bytes=3)
            self.assertEqual(caught.exception.code, "toolarge")
            self.assertFalse(dest.exists())


class ConfigFile(unittest.TestCase):
    def test_roundtrip_and_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            with self.assertRaises(FileNotFoundError):
                config.load(state)
            cfg = Config("https://m.example", Path(tmp) / "root", state, (1, 2))
            config.save(cfg)
            self.assertEqual(config.load(state), cfg)
            self.assertEqual(stat.S_IMODE((state / "config.json").stat().st_mode), 0o600)

    def test_validate_base_url(self):
        self.assertEqual(config.validate_base_url("https://m.example/x/"), "https://m.example/x")
        config.validate_base_url("http://127.0.0.1:8000")
        for bad in ("http://m.example", "ftp://m.example", "m.example", "https://a:b@m.example",
                    "https://m.example/?x=1"):
            with self.assertRaises(ValueError):
                config.validate_base_url(bad)


if __name__ == "__main__":
    unittest.main()
