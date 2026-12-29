"""install.sh compila o commit assinado, mesmo com um branch de nome igual ao da etiqueta."""
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "install.sh"


class InstallBuildsWhatWasSigned(unittest.TestCase):
    def test_branch_named_like_the_tag_is_ignored(self):
        for branch in ("v1.0.0", "refs/tags/v1.0.0"):
            with self.subTest(branch=branch), tempfile.TemporaryDirectory() as tmp:
                tmp = Path(tmp)
                home, origin = tmp / "home", tmp / "origin"
                home.mkdir()
                (origin / "app").mkdir(parents=True)
                env = dict(os.environ, HOME=str(home), KEEL_REPO=str(origin), KEEL_NO_OPEN="1")
                subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp / "k")],
                               check=True)

                def git(*args):
                    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                                    "gpg.format=ssh", "-c", "user.signingkey=%s" % (tmp / "k")] + list(args),
                                   cwd=str(origin), env=env, check=True, capture_output=True)

                def script(text):
                    (origin / "app/build.sh").write_text('echo %s >> "$HOME/result"\n' % text)

                git("init", "-q", "-b", "main")
                script("dono")
                git("add", "-A")
                git("commit", "-qm", "1")
                git("tag", "-s", "-m", "x", "v1.0.0")
                script("invasor")
                git("commit", "-qam", "2")
                git("update-ref", "refs/heads/" + branch, "refs/heads/main")
                git("symbolic-ref", "HEAD", "refs/heads/" + branch)

                key = " ".join((tmp / "k.pub").read_text().split()[:2])
                text, changed = re.subn(r"ssh-ed25519 [A-Za-z0-9+/=]+", lambda _: key, SCRIPT.read_text())
                self.assertEqual(changed, 1)
                (tmp / "install.sh").write_text(text)
                done = subprocess.run(["/bin/bash", str(tmp / "install.sh")], cwd=str(tmp), env=env,
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual((home / "result").read_text().split(), ["dono"])
