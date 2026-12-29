"""Onde cada disciplina fica: Minhas disciplinas/<semestre>/ ou Outras/<categoria>/."""
from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime

from .i18n import tr


def first_seen(state_dir, ids: list, save: bool = True) -> dict:
    """Quando cada disciplina apareceu pela primeira vez na sua conta (seen.json)."""
    path = state_dir / "seen.json"
    try:
        known = {int(k): int(v) for k, v in json.loads(path.read_text("utf-8")).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        known = {}
    new = [int(i) for i in ids if int(i) not in known]
    known.update({i: int(time.time()) for i in new})
    if new and save:
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        temp = state_dir / "seen.json.tmp"
        temp.write_text(json.dumps(known), "utf-8")
        os.chmod(str(temp), 0o600)
        os.replace(str(temp), str(path))
    return known


NO_SEMESTER = ("Sem semestre", "No semester")


def _in_language(label: str) -> str:
    """Um semestre escolhido a mao num idioma aparece no idioma atual (nao vira pasta dupla)."""
    numbered = re.fullmatch(r"(\d+)º semestre|Semester (\d+)", label)
    if numbered:
        return tr("%dº semestre", "Semester %d") % int(numbered.group(1) or numbered.group(2))
    if label in NO_SEMESTER:
        return tr(*NO_SEMESTER)
    return label


def semester_label(course: dict, category: str | None, overrides: dict,
                   term_start: str = "", seen: int = 0) -> str:
    """Rotulo do semestre. A categoria (ex.: IT-M1-S1) vale mais que a data de inicio,
    porque disciplinas reaproveitadas guardam datas antigas."""
    chosen = overrides.get(int(course["id"]))
    if chosen:
        return _in_language(chosen)
    if term_start:  # os semestres do aluno: 6 meses cada, a partir do primeiro
        year, month = (int(x) for x in term_start.split("-"))
        # a data do Moodle pode ser antiga (disciplina reaproveitada): vale a mais recente
        when = datetime.fromtimestamp(max(int(course.get("startdate") or 0), seen or int(time.time())))
        number = max(0, (when.year - year) * 12 + when.month - month) // 6 + 1
        return tr("%dº semestre", "Semester %d") % number
    match = re.search(r"\b(M\d)[- _]?(S\d)\b", category or "")
    if match:
        return "%s %s" % match.groups()
    start = int(course.get("startdate") or 0)
    if not start:
        return tr(*NO_SEMESTER)
    when = datetime.fromtimestamp(start)
    year = when.year if when.month >= 8 else when.year - 1
    half = "S1" if when.month >= 8 else "S2"
    return "%d-%d %s" % (year, year + 1, half)


def past_labels(term_start: str) -> set:
    """Rotulos dos semestres do aluno que ja acabaram (sem 1o semestre definido, nenhum)."""
    if not term_start:
        return set()
    year, month = (int(x) for x in term_start.split("-"))
    now = datetime.now()
    current = max(0, (now.year - year) * 12 + now.month - month) // 6 + 1
    return {tr("%dº semestre", "Semester %d") % n for n in range(1, current)}


def my_folder() -> str:
    return tr("Minhas disciplinas", "My courses")


def finished_folder() -> str:
    return tr("Finalizadas", "Finished")


def others_folder() -> str:
    return tr("Outras disciplinas", "Other courses")
