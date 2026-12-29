"""Com o app em ingles, nenhuma mensagem, pasta ou arquivo gerado fica so em portugues."""
import ast
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from moodlesync import app_api, config, report
from moodlesync.i18n import set_language
from moodlesync.layout import semester_label

ENGINE = Path(__file__).parent.parent / "moodlesync"
# acentos e palavras que so aparecem em texto em portugues
PORTUGUESE = re.compile(r"[ãõçáéíóúâêô]|\b(nao|não|arquivos?|pasta|disciplinas?|falha|erro|servidor|sem|para|com|calendario)\b", re.I)
NOT_SHOWN = {"cli.py"}  # ferramenta de terminal, fora do app


def untranslated(path: Path) -> list:
    tree = ast.parse(path.read_text("utf-8"))
    skip = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr":
            skip.update(id(child) for child in ast.walk(node))
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            skip.add(id(node.value))  # docstring
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") in ("NEWS_NAMES", "NO_SEMESTER") for t in node.targets):
            skip.update(id(child) for child in ast.walk(node))  # par pt/en, escolhido com tr
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skip:
            text = node.value
            if " " in text and PORTUGUESE.search(text) and not re.match(r"\s*(SELECT|UPDATE|CREATE|INSERT|DELETE|PRAGMA|ALTER)", text):
                found.append("%s:%d %r" % (path.name, node.lineno, text))
    return found


class English(unittest.TestCase):
    def test_engine_has_no_portuguese_only_message(self):
        found = []
        for path in sorted(ENGINE.glob("*.py")):
            if path.name not in NOT_SHOWN:
                found += untranslated(path)
        # nomes fixos que sao iguais nos dois idiomas ou so reconhecidos (nunca mostrados)
        found = [f for f in found if "Versão nova" not in f]
        self.assertEqual(found, [])

    def test_hand_picked_semester_follows_the_language(self):
        chosen = {1: "2º semestre", 2: "Semester 3", 3: "M1 S1"}
        try:
            set_language("en")
            self.assertEqual([semester_label({"id": i}, None, chosen) for i in (1, 2, 3)],
                             ["Semester 2", "Semester 3", "M1 S1"])
            set_language("pt")
            self.assertEqual(semester_label({"id": 2}, None, chosen), "3º semestre")
        finally:
            set_language("pt")

    def test_first_run_uses_the_language_of_the_mac(self):
        for given, wanted in (("en", "en"), ("pt", "pt"), ("", "pt")):
            with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"HOME": home, "MOODLESYNC_LANG": given}), \
                    mock.patch.object(config, "default_state_dir", return_value=Path(home) / "state"):
                self.assertEqual(app_api._cfg().language, wanted, given)
        set_language("pt")


class NewsFile(unittest.TestCase):
    def test_only_our_leftover_in_the_other_language_is_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            ours, theirs = Path(folder) / "_News.md", Path(folder) / "_Novidades.md"
            ours.write_text(report.MARKER + "\nx", "utf-8")
            theirs.write_text("minhas notas", "utf-8")
            report._drop_generated(ours)
            report._drop_generated(theirs)
            self.assertFalse(ours.exists())
            self.assertTrue(theirs.exists())


if __name__ == "__main__":
    unittest.main()
