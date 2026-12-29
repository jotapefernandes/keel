"""Gera o índice (linha do tempo) e o arquivo de novidades de cada disciplina."""
from __future__ import annotations

import os
import plistlib
import tempfile
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from urllib.parse import quote

from .i18n import set_language, tr
from .numbering import label
from .safehtml import LINKABLE

MARKER = "<!-- moodle-sync:generated -->"
INDEX_NAME = "_INDEX.html"
NEWS_NAMES = ("_Novidades.md", "_News.md")  # portugues, ingles
RECENT_DAYS = 7

def _status(status):
    return {
        "removed": tr("removido do Moodle", "removed from Moodle"),
        "deleted_locally": tr("apagado por você", "deleted by you"),
        "restricted": tr("ainda bloqueado", "still locked"),
        "skipped": tr("não baixado (grande demais ou ignorado)", "not downloaded (too big or ignored)"),
        "failed": tr("falhou, tentará de novo", "failed, will retry"),
    }.get(status)


def _kind(kind):
    return {
        "new": tr("Novo", "New"),
        "updated": tr("Versão nova", "New version"),
        "removed": tr("Removido do Moodle", "Removed from Moodle"),
        "announcement": tr("Aviso", "Announcement"),
        "failed": tr("Falha", "Failed"),
    }.get(kind, kind)


_CSS = """
:root{color-scheme:light dark}
body{font:16px/1.5 -apple-system,system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem}
h1{font-size:1.5rem;margin-bottom:.2rem}h2{font-size:1.15rem}
ul.tree{list-style:none;padding-left:0}ul.tree ul{list-style:none;padding-left:2.2rem}
ul.tree>li{margin-top:1.4rem;border-top:1px solid #8884;padding-top:.6rem}
li{margin:.25rem 0}
.n{display:inline-block;min-width:3.2rem;font-variant-numeric:tabular-nums;opacity:.6}
.folder>.t,.section>.t{font-weight:600}
.label>.t{font-style:italic;opacity:.8}
li.new>.line,li.updated>.line{background:#f5c5182e;border-left:4px solid #e0a800;padding-left:.4rem}
li.removed>.line,li.deleted_locally>.line{opacity:.55;text-decoration:line-through}
.tag{font-size:.72rem;border:1px solid #8888;border-radius:.6rem;padding:0 .45rem;margin-left:.5rem;white-space:nowrap}
.muted{opacity:.65;font-size:.9rem}
.box{border:1px solid #8886;border-radius:.5rem;padding:.2rem 1rem;margin:1rem 0}
"""


def _parse(stamp: str):
    try:
        value = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _day(stamp: str) -> str:
    value = _parse(stamp)
    return value.astimezone().strftime("%d/%m/%Y") if value else ""


def _linkable(relpath: str) -> bool:
    return os.path.splitext(relpath)[1].lower() in LINKABLE


def _href(cfg, course_dir: Path, relpath):
    """Link relativo e codificado; None se sair da raiz ou se nao for pasta nem arquivo inerte."""
    if not relpath:
        return None
    target = os.path.normpath(os.path.join(str(cfg.root), relpath))
    if not target.startswith(os.path.normpath(str(cfg.root)) + os.sep):
        return None
    if not _linkable(relpath) and not os.path.isdir(target):
        return None
    return "./" + quote(os.path.relpath(target, str(course_dir)).replace(os.sep, "/"))


def _webloc_url(cfg, relpath):
    """O navegador não segue um .webloc: aponta o índice direto para a URL dele."""
    if not relpath or not relpath.lower().endswith(".webloc"):
        return None
    try:
        with open(Path(cfg.root) / relpath, "rb") as handle:
            url = plistlib.load(handle).get("URL", "")
    except Exception:  # arquivo ausente ou editado: usa o link local
        return None
    if isinstance(url, str) and url.lower().startswith(("http://", "https://")):
        return url
    return None


def _page(title: str, body: str) -> str:
    return (
        "<!DOCTYPE html>\n%s\n<html lang=\"pt-BR\"><head><meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">\n"
        "<title>%s</title>\n<style>%s</style></head><body>\n%s\n</body></html>\n"
    ) % (MARKER, escape(title), _CSS, body)


def _highlights(events, since):
    """Chaves (relpath ou título) -> 'new'/'updated' para eventos recentes."""
    marks = {}
    for event in sorted(events, key=lambda e: (e.created_at, e.id)):
        when = _parse(event.created_at)
        if event.kind in ("new", "updated") and when and when >= since:
            marks[event.relpath or ("título", event.title)] = event.kind
    return marks


def _render_course(cfg, course, items, events, now) -> str:
    course_dir = Path(cfg.root) / course.dirname
    since = now - timedelta(days=RECENT_DAYS)
    # A primeira importação gera um evento "new" por item: não é novidade.
    imported = min((i.first_seen for i in items), default=None)
    initial = [e for e in events if e.kind == "new" and e.created_at == imported]
    events_after = [e for e in events if e not in initial]
    marks = _highlights(events_after, since)
    keys = {item.key for item in items}
    children = {}
    for item in items:
        current = item.parent_key if item.status in ("removed", "restricted") else item.remote_parent
        parent = current if current in keys else None
        children.setdefault(parent, []).append(item)
    for siblings in children.values():
        # Ordem atual do Moodle; removidos (posição antiga) vão para o fim.
        siblings.sort(key=lambda i: (i.status == "removed", i.remote_pos, i.number, i.suffix))

    reordered = False
    for siblings in children.values():
        numbers = [(i.number, i.suffix) for i in siblings
                   if i.status != "removed" and i.kind != "label" and i.number > 0]
        reordered = reordered or numbers != sorted(numbers)

    top = children.get(None, [])
    def has_content(item) -> bool:
        return item.kind not in ("section", "folder") or any(
            has_content(c) for c in children.get(item.key, []) if c.kind != "label")

    for key in list(children):
        children[key] = [i for i in children[key] if has_content(i)]
    top = children.get(None, [])
    seen = set()

    def node(item) -> str:
        seen.add(item.key)
        mark = marks.get(item.relpath or ("título", item.title))
        classes = [item.kind, item.status]
        if mark and item.status == "ok":
            classes.append(mark)
        title = escape(item.title)
        href = _webloc_url(cfg, item.relpath) if item.kind == "link" else None
        if href is None and item.status not in ("deleted_locally", "restricted", "skipped", "failed"):
            href = _href(cfg, course_dir, item.relpath)
        if href:
            title = '<a href="%s">%s</a>' % (escape(href), title)
        tags = ""
        if mark and item.status == "ok":
            tags += '<span class="tag">%s</span>' % (tr("NOVO", "NEW") if mark == "new" else tr("VERSÃO NOVA", "NEW VERSION"))
        if _status(item.status):
            tags += '<span class="tag">%s</span>' % _status(item.status)
        if item.kind == "file" and item.relpath and not _linkable(item.relpath):
            tags += '<span class="tag">%s</span>' % tr("abra pelo Finder", "open from Finder")
        numbered = item.kind != "label" and item.number > 0
        number = label(item.number, item.suffix) if numbered else ""
        date = ""
        if item.kind in ("file", "link"):
            date = ' <span class="muted">%s %s</span>' % (tr("visto em", "seen on"), _day(item.first_seen))
        inner = "".join(node(c) for c in children.get(item.key, []) if c.key not in seen)
        anchor = ' id="s%d"' % item.remote_pos if item in top else ""
        return '<li%s class="%s"><div class="line"><span class="n">%s</span><span class="t">%s</span>%s%s</div>%s</li>\n' % (
            anchor, escape(" ".join(classes)), escape(number), title, tags, date,
            "<ul>%s</ul>" % inner if inner else "",
        )

    tree = "".join(node(i) for i in top)

    recent = [e for e in events_after if (_parse(e.created_at) or since) >= since]
    recent.sort(key=lambda e: (e.created_at, e.id), reverse=True)
    parts = [
        '<p class="muted"><a href="%s">%s</a></p>' % (_href(cfg, course_dir, INDEX_NAME), tr("Todas as disciplinas", "All courses")),
        "<h1>%s</h1>" % escape(course.fullname),
        tr('<p class="muted">Atualizado em %s. Siga de cima para baixo: esta é a ordem atual da página no Moodle.</p>',
           '<p class="muted">Updated %s. Follow top to bottom: this is the current order on Moodle.</p>')
        % escape(now.astimezone().strftime("%d/%m/%Y %H:%M")),
    ]
    if reordered:
        parts.append(
            tr('<p class="box">A ordem no Moodle mudou e já não bate com os números das pastas. '
               "Use Renumerar no app (disciplina %d).</p>",
               '<p class="box">The order on Moodle changed and no longer matches the folder numbers. '
               "Use Renumber in the app (course %d).</p>") % course.id
        )
    if recent:
        rows = []
        for event in recent[:15]:
            href = _href(cfg, course_dir, event.relpath)
            title = escape(event.title)
            if href and event.kind in ("new", "updated"):
                title = '<a href="%s">%s</a>' % (escape(href), title)
            rows.append("<li>%s: %s <span class=\"muted\">%s</span></li>"
                        % (_kind(event.kind), title, _day(event.created_at)))
        parts.append(tr('<div class="box"><h2>Novidades dos últimos %d dias</h2><ul>%s</ul></div>',
                        '<div class="box"><h2>New in the last %d days</h2><ul>%s</ul></div>')
                     % (RECENT_DAYS, "".join(rows)))
    if len(top) > 1:
        parts.append("<nav>%s</nav>" % " · ".join(
            '<a href="#s%d">%s %s</a>' % (i.remote_pos, escape(label(i.number, i.suffix)), escape(i.title))
            for i in top))
    parts.append('<ul class="tree">%s</ul>' % tree if tree else tr("<p>Nada sincronizado ainda.</p>", "<p>Nothing synced yet.</p>"))
    return _page(course.fullname, "\n".join(parts))


def _md(text: str) -> str:
    text = " ".join(text.split())
    for char in "\\`*_[]<>#|":
        text = text.replace(char, "\\" + char)
    return text


def _render_news(cfg, course, events) -> str:
    course_dir = Path(cfg.root) / course.dirname
    lines = [MARKER, "# %s: %s" % (tr("Novidades", "News"), _md(course.fullname)), ""]
    day = None
    for event in sorted(events, key=lambda e: (e.created_at, e.id), reverse=True):
        if _day(event.created_at) != day:
            day = _day(event.created_at)
            lines += ["", "## %s" % day, ""]
        title = _md(event.title)
        href = _href(cfg, course_dir, event.relpath)
        if href and event.kind in ("new", "updated"):
            title = "[%s](%s)" % (title, href)
        lines.append("- **%s**: %s" % (_kind(event.kind), title))
    if day is None:
        lines.append(tr("Nenhuma novidade ainda.", "No news yet."))
    return "\n".join(lines) + "\n"


def _ours(path: Path) -> bool:
    """Se o arquivo foi gerado pelo Keel (e nao e um atalho)."""
    if path.is_symlink():
        return False
    try:
        with open(path, "rb") as handle:
            head = handle.read(200).decode("utf-8", "replace")
    except OSError:
        return False
    return MARKER in head.split("\n")[:2]


def _drop_generated(path: Path) -> None:
    if path.is_file() and _ours(path):
        path.unlink()


def _write(path: Path, text: str) -> bool:
    """Grava de forma atômica; nunca substitui um arquivo que não é nosso."""
    if path.is_symlink() or (path.exists() and not _ours(path)):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".moodlesync-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return True


def write_all(cfg, store, *, now=None):
    """Retorna os caminhos gravados."""
    set_language(cfg.language)
    now = now or datetime.now(timezone.utc)
    written, rows = [], {}
    for course in store.courses():
        course_dir = Path(cfg.root) / course.dirname
        items = store.items(course.id)
        # disciplina sem arquivos: nao cria pasta so para o indice
        if not course_dir.is_dir() and not any(i.kind in ("file", "link") and i.relpath for i in items):
            continue
        events = store.recent_events(course.id, limit=200)
        news, other = tr(*NEWS_NAMES), tr(*reversed(NEWS_NAMES))
        _drop_generated(course_dir / other)  # sobra de quando o app estava no outro idioma
        for name, text in (
            (INDEX_NAME, _render_course(cfg, course, items, events, now)),
            (news, _render_news(cfg, course, events)),
        ):
            if _write(course_dir / name, text):
                written.append(course_dir / name)
        files = sum(1 for i in items if i.kind == "file" and i.status == "ok")
        group = course.dirname.rpartition("/")[0]
        rows.setdefault(group, []).append(
            '<li><a href="./%s/%s">%s</a> <span class="muted">%d %s</span></li>'
            % (quote(course.dirname), INDEX_NAME, escape(course.fullname), files, tr("arquivos", "files")))
    if rows:
        path = Path(cfg.root) / INDEX_NAME
        heading = tr("Disciplinas", "Courses")
        body = "<h1>%s</h1>\n" % heading + "".join(
            "%s<ul>%s</ul>" % ("<h2>%s</h2>" % escape(g.replace("/", " · ")) if g else "", "".join(rows[g]))
            for g in sorted(rows))
        if _write(path, _page(heading, body)):
            written.append(path)
    return written
