"""Onde cada disciplina fica: Minhas disciplinas/<semestre>/ ou Outras/<categoria>/."""
from __future__ import annotations

import re
from datetime import datetime

from .i18n import tr


def semester_label(course: dict, category: str | None, overrides: dict) -> str:
    """Rotulo do semestre. A categoria (ex.: IT-M1-S1) vale mais que a data de inicio,
    porque disciplinas reaproveitadas guardam datas antigas."""
    chosen = overrides.get(int(course["id"]))
    if chosen:
        return chosen
    match = re.search(r"\b(M\d)[- _]?(S\d)\b", category or "")
    if match:
        return "%s %s" % match.groups()
    start = int(course.get("startdate") or 0)
    if not start:
        return tr("Sem semestre", "No semester")
    when = datetime.fromtimestamp(start)
    year = when.year if when.month >= 8 else when.year - 1
    half = "S1" if when.month >= 8 else "S2"
    return "%d-%d %s" % (year, year + 1, half)


def my_folder() -> str:
    return tr("Minhas disciplinas", "My courses")


def others_folder() -> str:
    return tr("Outras disciplinas", "Other courses")
