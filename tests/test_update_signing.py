import subprocess
import tempfile
import unittest
from pathlib import Path

from moodlesync import update


class Signed(unittest.TestCase):
    """Com release_signers instalado, so entra etiqueta assinada pela chave certa."""

    def test_only_properly_signed_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for name in ("dono", "invasor"):
                subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp / name)],
                               check=True)
            origin, clone = tmp / "origin", tmp / "clone"
            origin.mkdir()

            def git(*args, cwd=origin, key="dono"):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                                "-c", "gpg.format=ssh", "-c", "user.signingkey=%s" % (tmp / key)] + list(args),
                               cwd=str(cwd), check=True, capture_output=True)

            git("init", "-q")
            (origin / "app").mkdir()
            (origin / "app/build.sh").write_text("true\n")
            (origin / update.SIGNERS).write_text("dono %s" % (tmp / "dono.pub").read_text())
            git("add", "-A")
            git("commit", "-qm", "1")
            git("tag", "-s", "-m", "v1.0.0", "v1.0.0")
            subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
            (clone / ".installed").write_text("1.0.0")

            git("commit", "-q", "--allow-empty", "-m", "2")
            git("tag", "v1.1.0")  # sem assinatura
            git("tag", "-s", "-m", "x", "v1.2.0", key="invasor")  # chave errada
            old = subprocess.run(["git", "rev-parse", "v1.0.0"], cwd=str(origin), capture_output=True,
                                 text=True).stdout.strip()
            git("update-ref", "refs/tags/v1.3.0", old)  # versao antiga com numero novo
            self.assertIsNone(update.check(clone))

            git("tag", "-s", "-m", "ok", "v1.4.0")
            self.assertEqual(update.check(clone), "1.4.0")
