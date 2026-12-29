"""Ataques encontrados na auditoria de 29/12/2026."""
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from moodlesync import api, report, safehtml, tree, update
from moodlesync.models import Config


class TokenStaysInMoodle(unittest.TestCase):
    BASE = "https://univ.test/moodle"

    def test_climbing_paths_are_refused(self):
        for tail in ("../../../~prof/x.pdf", "%2e%2e/%2E%2e/x.pdf", "%252e%252e/x.pdf", "a/..%2fx.pdf",
                     "..%5cx.pdf", "..;/x.pdf", "./x.pdf", "1/..", "%25252525252525252e"):
            for prefix in ("/pluginfile.php/", "/webservice/pluginfile.php/"):
                self.assertIsNone(api.pluginfile_url(self.BASE, self.BASE + prefix + tail), tail)

    def test_ordinary_names_still_work(self):
        for tail in ("1/mod/content/0/aula..final.pdf", "1/100%25.pdf", "1/...pdf", "1/a%20b%20%C3%A9.pdf", "1/.x/y"):
            self.assertEqual(api.pluginfile_url(self.BASE, self.BASE + "/pluginfile.php/" + tail),
                             self.BASE + "/webservice/pluginfile.php/" + tail)


class HostileHtml(unittest.TestCase):
    def test_policy_quoted_in_the_page_does_not_count(self):
        for page in (b"<!doctype html><!--" + safehtml.POLICY + b"--><script>x()</script>",
                     b"<!--" + safehtml.POLICY + b"-->", b"\x0b<!doctype html><script>x()</script>"):
            out = safehtml.protect(page)
            self.assertTrue(out.startswith((safehtml.POLICY, b"<!doctype html>" + safehtml.POLICY)), out[:60])
            self.assertEqual(safehtml.protect(out), out)

    def test_refresh_is_disabled_however_it_is_written(self):
        for tag in (b'<meta x=a"b http-equiv=refresh content="0;url=//e.test">', b"<META HTTP-EQUIV = 'refresh'>",
                    b"<meta/http-equiv\n=\n&#114;efresh>", b"<meta http-equiv=refresh http-equiv=content-type>",
                    b'<meta http-equiv="content-type&#0;refresh">', b"<meta http-\x1b(Bequiv=refresh>",
                    safehtml.POLICY + b"<meta http-equiv=refresh>"):
            rest = safehtml.protect(tag).split(safehtml.POLICY, 1)[1].lower()
            self.assertNotRegex(rest, rb"http-equiv\s*=\s*[\"']?(?!content-type[\"'\s>/])", tag)

    def test_old_charset_declaration_is_kept(self):
        tag = b'<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1">'
        self.assertIn(tag, safehtml.protect(tag))

    def test_index_does_not_link_files_that_run_scripts(self):
        cfg = Config("https://x.test", Path("/r"), Path("/s"), ())
        self.assertIsNone(report._href(cfg, Path("/r/c"), "c/010 a.SVG"))
        self.assertEqual(report._href(cfg, Path("/r/c"), "c/a.pdf"), "./a.pdf")

    def test_index_links_only_inert_files(self):
        cfg = Config("https://x.test", Path("/r"), Path("/s"), ())
        for name in ("a.xhtm", "a.rss", "a.xhtml", "a.jhtml", "semextensao"):
            self.assertIsNone(report._href(cfg, Path("/r/c"), "c/" + name), name)
        for name in ("a.PDF", "a.html", "a.py", "a.webloc"):
            self.assertIsNotNone(report._href(cfg, Path("/r/c"), "c/" + name), name)
        with tempfile.TemporaryDirectory() as tmp:  # pasta com ponto no nome continua ligada
            (Path(tmp) / "c" / "010 Aula 1.5").mkdir(parents=True)
            cfg = Config("https://x.test", Path(tmp), Path("/s"), ())
            self.assertIsNotNone(report._href(cfg, Path(tmp) / "c", "c/010 Aula 1.5"))

    def test_large_hostile_input_is_quick(self):
        start = time.monotonic()
        size = 1 << 20
        for piece in ('<meta "" ', "<", "<a ", "<a b='", "<!--", "<![", "http-equiv ", "<a '>", '<a "">', "<a>"):
            text = (piece * size)[:size]
            safehtml.protect(text.encode())
            tree._name(text)
            tree._parse(text)
            tree._parse(text + ">")
        self.assertLess(time.monotonic() - start, 40)

    def test_descriptions_are_still_read(self):
        got = tree._parse('<p title="a > b">Um &amp; dois</p><!-- <a href="no"> --><A class=x HREF="u?a=1&amp;b=2">x</a>'
                          "<video src='v'></video> 1 < 2 <![CDATA[")
        self.assertEqual(got.links, ["u?a=1&b=2", "v"])
        self.assertEqual(" ".join("".join(got.text).split()), "Um & doisx 1 < 2")


class UpdateBuildsWhatWasSigned(unittest.TestCase):
    def test_branch_named_like_the_tag_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp / "k")], check=True)
            origin, clone = tmp / "origin", tmp / "clone"
            origin.mkdir()

            def git(*args, cwd=origin):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                                "gpg.format=ssh", "-c", "user.signingkey=%s" % (tmp / "k")] + list(args),
                               cwd=str(cwd), check=True, capture_output=True)

            def script(text):
                (origin / "app/build.sh").write_text("echo %s > ../result\n" % text)

            git("init", "-q", "-b", "main")
            (origin / "app").mkdir()
            script("um")
            (origin / update.SIGNERS).write_text("dono %s" % (tmp / "k.pub").read_text())
            git("add", "-A")
            git("commit", "-qm", "1")
            git("checkout", "-q", "-b", "v1.1.0")
            script("invasor")
            git("commit", "-qam", "x")
            git("clone", "-q", str(origin), str(clone), cwd=tmp)
            (clone / ".installed").write_text("1.0.0")
            git("checkout", "-q", "main")
            git("branch", "-qD", "v1.1.0")
            script("dono")
            git("commit", "-qam", "2")
            git("tag", "-s", "-m", "x", "v1.1.0")
            self.assertEqual(update.check(clone), "1.1.0")
            self.assertEqual((tmp / "result").read_text().strip(), "dono")


class PgpSignaturesNeverReachGpg(unittest.TestCase):
    def test_configured_gpg_is_not_called(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            fake = tmp / "gpg"  # aprovaria qualquer assinatura
            fake.write_text('#!/bin/sh\ncat >/dev/null\n: > "%s"\n'
                            'printf "[GNUPG:] NEWSIG\\n[GNUPG:] GOODSIG 0 x\\n[GNUPG:] VALIDSIG 0 0 0\\n"\n' % (tmp / "used"))
            fake.chmod(0o755)

            def git(*args, **kw):
                return subprocess.run(["/usr/bin/git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
                                      + list(args), cwd=str(tmp), check=True, capture_output=True,
                                      text=True, **kw).stdout.strip()

            git("init", "-q")
            git("commit", "-qm", "x", "--allow-empty")
            body = ("object %s\ntype commit\ntag v9.0.0\ntagger t <t@example.invalid> 0 +0000\n\nm\n"
                    "-----BEGIN PGP SIGNATURE-----\n\nAAAA\n-----END PGP SIGNATURE-----\n" % git("rev-parse", "HEAD"))
            git("update-ref", "refs/tags/v9.0.0", git("hash-object", "-t", "tag", "-w", "--stdin", input=body))
            git("config", "gpg.program", str(fake))
            git("config", "gpg.openpgp.program", str(fake))
            (tmp / "signers").write_text("ninguem ssh-ed25519 AAAA\n")
            self.assertFalse(update._signed("v9.0.0", tmp / "signers", tmp, update._run))
            self.assertFalse((tmp / "used").exists())

