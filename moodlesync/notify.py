"""Notificações nativas do macOS via `osascript`."""
from __future__ import annotations

import subprocess

from .i18n import tr

MAX_NOTIFICATIONS = 5
_SCRIPT = (
    "on run argv",
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)
def _words():
    return (
        ("new", tr("novo", "new"), tr("novos", "new")),
        ("updated", tr("com versão nova", "with new version"), tr("com versão nova", "with new version")),
        ("removed", tr("removido", "removed"), tr("removidos", "removed")),
        ("announcement", tr("aviso", "announcement"), tr("avisos", "announcements")),
        ("failed", tr("com falha", "failed"), tr("com falha", "failed")),
    )


def _counts(events) -> str:
    parts = []
    for kind, one, many in _words():
        n = sum(1 for e in events if e.kind == kind)
        if n:
            parts.append("%d %s" % (n, one if n == 1 else many))
    return ", ".join(parts)


def _course_message(events):
    titles = [e.title for e in events]
    body = "%s: %s" % (_counts(events), "; ".join(titles[:3]))
    if len(titles) > 3:
        body += " (+%d)" % (len(titles) - 3)
    return (events[0].course_name, body)


def group(events, first_sync_course_ids):
    """Lista de (título, corpo, ids dos eventos cobertos)."""
    first_ids = set(first_sync_course_ids)
    first, per_course = [], {}
    for event in events:
        if event.course_id in first_ids:
            first.append(event)
        else:
            per_course.setdefault(event.course_id, []).append(event)

    groups = []
    if first:
        n = len({e.course_id for e in first})
        body = tr("%d %s, %d %s. Abra o índice para ver a ordem.", "%d %s, %d %s. Open the index to see the order.") % (
            n, tr("disciplina", "course") if n == 1 else tr("disciplinas", "courses"),
            len(first), "item" if len(first) == 1 else tr("itens", "items"),
        )
        failed = sum(1 for e in first if e.kind == "failed")
        if failed:
            body += tr(" %d com falha.", " %d failed.") % failed
        groups.append((tr("Moodle: primeira sincronização", "Moodle: first sync"), body, [e.id for e in first]))

    courses = list(per_course.values())
    room = MAX_NOTIFICATIONS - len(groups)
    rest = []
    if len(courses) > room:
        courses, rest = courses[: room - 1], courses[room - 1 :]
    for evs in courses:
        title, body = _course_message(evs)
        groups.append((title, body, [e.id for e in evs]))
    if rest:
        merged = [e for evs in rest for e in evs]
        body = tr("Em %d disciplinas: %s", "In %d courses: %s") % (len(rest), _counts(merged))
        groups.append((tr("Moodle: mais novidades", "Moodle: more news"), body, [e.id for e in merged]))
    return groups


def summarize(events, first_sync_course_ids):
    return [(title, body) for title, body, _ in group(events, first_sync_course_ids)]


def _clean(text: str, limit: int) -> str:
    text = "".join(c if c.isprintable() else " " for c in text)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def send(title, body, *, run=subprocess.run) -> bool:
    argv = ["/usr/bin/osascript"]
    for line in _SCRIPT:
        argv += ["-e", line]
    # O texto vem do servidor: passa como argumento, nunca dentro do script.
    argv += ["--", _clean(title, 100), _clean(body, 250)]
    try:
        return run(argv, capture_output=True, text=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
