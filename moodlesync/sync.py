"""Sincronizacao: Moodle -> arvore -> numeracao -> disco + state.db."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import plistlib
import re
import shutil
import tempfile
import threading
import time
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from . import agenda, layout, numbering, prefetch, safehtml, tags, tree
from .i18n import set_language, tr
from .api import origin
from .models import (AuthError, Config, MoodleError, Move, ServiceUnavailable,
                     SyncLocked, SyncReport)
from .store import Store

NAME_BYTES = 200
_PREFIX = re.compile(r"^\d{3,}[a-z]* ")


# ---------------------------------------------------------------- nomes e disco

def _cut(text: str, limit: int) -> str:
    return text.encode("utf-8")[:max(limit, 0)].decode("utf-8", "ignore")


def split_ext(name: str) -> tuple:
    stem, ext = os.path.splitext(name)
    if len(ext.encode("utf-8")) > 16 or " " in ext:
        return name, ""
    return stem, ext


def sanitize(name: str, limit: int = NAME_BYTES) -> str:
    """Um unico componente de caminho, seguro em macOS."""
    name = unicodedata.normalize("NFC", str(name))
    name = "".join(
        " " if c in "\t\r\n" else "-" if c in "/\\:" or unicodedata.category(c)[0] == "C" else c
        for c in name)
    name = " ".join(name.split()).lstrip(". ").rstrip(". ")
    if len(name.encode("utf-8")) > limit:
        stem, ext = split_ext(name)
        name = _cut(stem, limit - len(ext.encode("utf-8"))).rstrip(". ") + ext
    return name or tr('sem nome', 'untitled')


def plain_name(name: str) -> str:
    """Nome do arquivo sem o numero de ordem."""
    return _PREFIX.sub("", name, count=1)


def _finished(cfg, enrolled: dict, meta: dict, overrides: dict, seen: dict) -> set:
    """Disciplinas que o calendario da como encerradas, num semestre que ainda nao acabou."""
    data = agenda.load(cfg.state_dir)
    marked = dict(cfg.closed)
    if not data["events"] and not marked:
        return set()
    try:
        saved = {c["id"]: c for c in json.loads((cfg.state_dir / "courses.json").read_text("utf-8"))}
    except (OSError, ValueError):
        saved = {}
    courses, groups = [], {}
    for course_id, course in enrolled.items():
        category = tree._name(meta.get(course_id, {}).get("categoryname")) or saved.get(course_id, {}).get("category")
        courses.append({"id": course_id, "name": tree._name(course.get("fullname"))})
        groups[course_id] = layout.semester_label(course, category, overrides, cfg.term_start,
                                                  seen.get(course_id, 0))
    return agenda.set_aside(groups, agenda.states(data, courses, marked=marked), marked,
                            layout.past_labels(cfg.term_start))


def _fold(relpath: str) -> str:
    return unicodedata.normalize("NFC", relpath).casefold()


def _variants(relpath: str, is_dir: bool):
    yield relpath
    head, _, name = relpath.rpartition("/")
    stem, ext = (name, "") if is_dir else split_ext(name)
    for i in range(2, 1000):
        candidate = "%s (%d)%s" % (stem, i, ext)
        yield head + "/" + candidate if head else candidate


def _sha_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _link_exclusive(source: Path, target: Path) -> None:
    """Move source para target sem nunca sobrescrever (FileExistsError)."""
    try:
        os.link(str(source), str(target))
    except FileExistsError:
        raise
    except OSError:  # sistema de arquivos sem hard link
        with open(str(source), "rb") as src, open(str(target), "xb") as dst:
            for chunk in iter(lambda: src.read(65536), b""):
                dst.write(chunk)
    os.unlink(str(source))


def publish(temp: Path, root: Path, relpath: str, sha: str, taken: set) -> str:
    """Publica o .part em relpath (ou numa variante livre) e devolve o relpath usado."""
    for candidate in _variants(relpath, False):
        if _fold(candidate) in taken:
            continue
        target = root / candidate
        try:
            _link_exclusive(temp, target)
            return candidate
        except FileExistsError:
            # mesmo conteudo ja no lugar (ex.: execucao interrompida): adota
            if target.is_file() and _sha_file(target) == sha:
                os.unlink(str(temp))
                return candidate
    raise OSError(tr('nao foi possivel escolher um nome livre para %s', 'could not pick a free name for %s') % relpath)


def webloc(url: str) -> bytes | None:
    if urlsplit(url or "").scheme.lower() not in ("http", "https", "mailto"):
        return None
    return plistlib.dumps({"URL": url})


@contextmanager
def _lock(state_dir: Path):
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(str(state_dir), 0o700)
    fd = os.open(str(state_dir / "sync.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SyncLocked(tr('outra sincronizacao esta em andamento', 'another sync is running')) from None
        yield
    finally:
        os.close(fd)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- um curso

class _CourseSync:
    def __init__(self, cfg: Config, client: Any, store: Store, course: dict,
                 dry_run: bool, restore: bool, now: datetime,
                 wanted_dir: str | None = None, enrolled: bool = True) -> None:
        self.wanted_dir, self.enrolled = wanted_dir, enrolled
        self.cfg, self.client, self.store = cfg, client, store
        self.dry_run, self.restore = dry_run, restore
        self.now = _iso(now)
        self.day = now.astimezone().strftime("%Y-%m-%d")
        self.course_id = int(course["id"])
        self.shortname = tree._name(course.get("shortname"))
        self.name = tree._name(course.get("fullname")) or self.shortname or str(self.course_id)
        self.events: list = []
        self.errors: list = []
        self.downloaded = 0
        self.first = False
        self.pos = 0
        self.loaded, self.todo, self.fetcher, self.ahead = None, [], None, None

    def event(self, kind: str, title: str, relpath: str | None) -> None:
        self.events.append(self.store.add_event(
            kind, self.course_id, self.name, title, relpath, self.now))

    def load(self) -> tuple:
        """Le o conteudo do curso (sem gravar nada)."""
        contents = self.ahead.result() if self.ahead else self.client.contents(self.course_id)
        incomplete = self.add_assignment_files(contents) if self.enrolled else set()
        root = tree.build(contents, self.cfg.base_url)
        limit = self.cfg.max_file_mb * 1024 * 1024
        records = self.store.records(self.course_id)
        self.todo = [
            n for n in prefetch.pending(root, records, limit)
            if self.restore or not (records.get(n.key) or {"relpath": None})["relpath"]
            or (self.cfg.root / records[n.key]["relpath"]).exists()]
        self.loaded = (root, incomplete)
        return self.loaded

    def run(self) -> None:
        root, incomplete = self.loaded or self.load()

        row = self.store.db.execute("SELECT * FROM courses WHERE id=?", (self.course_id,)).fetchone()
        self.first = row is None
        if row is None:
            dirname = self.wanted_dir or sanitize(self.name)
            others = {_fold(c.dirname) for c in self.store.courses()}
            if _fold(dirname) in others:
                dirname = "%s (%d)" % (dirname, self.course_id)
            self.store.db.execute(
                "INSERT INTO courses(id, shortname, fullname, dirname, first_synced) VALUES(?,?,?,?,?)",
                (self.course_id, self.shortname, self.name, dirname, self.now))
        else:
            dirname = self.move_course(row["dirname"])
            had_files = any(r["relpath"] and r["kind"] in ("file", "link")
                            for r in self.store.records(self.course_id).values())
            if had_files and not self.restore and not (self.cfg.root / dirname).is_dir():
                self.errors.append(
                    tr('%s: a pasta %s nao existe. Se voce a moveu, ponha de volta; para baixar tudo de novo, use Ajustes → Restaurar.', '%s: the folder %s does not exist. If you moved it, put it back; to download everything again, use Settings → Restore.')
                    % (self.name, self.cfg.root / dirname))
                return
            if not self.dry_run:
                for part in (self.cfg.root / dirname).rglob(".ms-*.part"):
                    part.unlink()
            self.store.db.execute("UPDATE courses SET shortname=?, fullname=? WHERE id=?",
                                  (self.shortname, self.name, self.course_id))
        self.dirname = dirname

        self.records = self.store.records(self.course_id)
        self.taken = {_fold(r["relpath"]): k for k, r in self.records.items() if r["relpath"]}
        self.seen: set = set()
        self.restricted_keys: set = set()
        self.restricted_cmids: set = set()
        self.walk(root, None, dirname)
        self.sweep(incomplete)
        self.store.commit()
        if self.enrolled:
            self.sync_announcements()

    def move_course(self, current: str) -> str:
        """Leva a pasta para o lugar certo (renomeia; nada e apagado nem baixado de novo)."""
        wanted = self.wanted_dir
        if not wanted or wanted == current or self.dry_run:
            return current
        if any(_fold(c.dirname) == _fold(wanted) for c in self.store.courses() if c.id != self.course_id):
            return current
        old, new = self.cfg.root / current, self.cfg.root / wanted
        if old.is_dir():
            if new.exists():
                return current
            new.parent.mkdir(parents=True, exist_ok=True)
            os.rename(str(old), str(new))
            parent = old.parent
            while parent != self.cfg.root:  # tira pastas de agrupamento que ficaram vazias
                try:
                    parent.rmdir()
                except OSError:
                    break
                parent = parent.parent
        elif old.exists():
            return current
        self.store.relocate(self.course_id, current, wanted)
        self.store.commit()
        return wanted

    def add_assignment_files(self, contents: list) -> set:
        """Injeta os anexos de tarefas; devolve os cmids que nao puderam ser lidos."""
        modules = [m for s in contents for m in s.get("modules") or []
                   if m.get("modname") == "assign" and m.get("uservisible", True)]
        if not modules:
            return set()
        try:
            found = self.client.assignments(self.course_id)
        except (AuthError, ServiceUnavailable):
            raise
        except MoodleError as exc:
            self.errors.append(tr('%s: anexos de tarefas: %s', '%s: assignment attachments: %s') % (self.name, exc))
            return {int(m["id"]) for m in modules}
        for module in modules:
            files = found.get(int(module["id"]))
            if files:
                module["contents"] = [dict(f, type="file") for f in files]
        return set()

    # -- arvore ----------------------------------------------------------

    def walk(self, node: tree.Node, parent_key: str | None, dirpath: str) -> None:
        numbers = {
            k: (r["number"], r["suffix"]) for k, r in self.records.items()
            if r["parent_key"] == parent_key and r["number"] > 0}
        ordered = []
        for child in node.children:
            if child.kind == "label" or child.restricted:
                continue
            record = self.records.get(child.key)
            if record and record["number"] > 0 and record["parent_key"] != parent_key:
                continue  # mudou de pasta no Moodle: fica onde esta ate o renumber
            ordered.append(child.key)
        new_numbers = numbering.assign(numbers, ordered)

        for child in node.children:
            self.pos += 1
            old = self.records.get(child.key)
            if child.key.startswith("r:"):
                self.restricted_cmids.add(child.cmid)
                if any(r["cmid"] == child.cmid and k != child.key for k, r in self.records.items()):
                    continue  # ja conhecido: o sweep marca como restrito
            record = dict(old) if old else {
                "key": child.key, "course_id": self.course_id, "parent_key": parent_key,
                "kind": child.kind, "cmid": child.cmid, "number": 0, "suffix": "",
                "title": child.title, "relpath": None, "remote_pos": self.pos,
                "filename": None, "timemodified": 0, "filesize": 0, "sha256": None,
                "status": "ok", "first_seen": self.now, "last_seen": self.now,
                "remote_parent": parent_key, "checked_at": None}
            self.seen.add(child.key)
            record.update(course_id=self.course_id, title=child.title, cmid=child.cmid, kind=child.kind,
                          remote_pos=self.pos, remote_parent=parent_key, last_seen=self.now)
            if child.author:  # vale tambem para o que ja estava baixado
                record["author"] = child.author
            if not record["relpath"] and record["number"] == 0:
                record["parent_key"] = parent_key

            if child.kind == "label":
                record["status"] = "ok"
                self.store.put(record)
                continue
            if child.restricted:
                record["status"] = "restricted"
                self.restricted_keys.add(child.key)
                self.store.put(record)
                continue
            if record["number"] == 0:
                record["number"], record["suffix"] = new_numbers[child.key]
            # pasta onde o item mora no disco (pode diferir da posicao atual no Moodle)
            home = dirpath
            if record["parent_key"] != parent_key:
                parent = self.records.get(record["parent_key"])
                home = parent["relpath"] if parent and parent["relpath"] else self.dirname
            prefix = numbering.label(record["number"], record["suffix"]) + " "

            if child.kind in ("section", "folder"):
                self.directory(child, record, home, prefix)
                self.records[child.key] = record
                self.store.put(record)
                self.walk(child, child.key, record["relpath"])
            else:
                self.file(child, record, home, prefix)
                self.records[child.key] = record
                self.store.commit()

    def directory(self, node, record: dict, home: str, prefix: str) -> None:
        if not record["relpath"]:
            wanted = home + "/" + prefix + sanitize(node.title)
            for candidate in _variants(wanted, True):
                target = self.cfg.root / candidate
                if _fold(candidate) not in self.taken and (not target.exists() or target.is_dir()):
                    break
            record["relpath"] = candidate
            self.taken[_fold(candidate)] = node.key
        record["status"] = "ok"

    # -- arquivos ---------------------------------------------------------

    def file(self, node, record: dict, home: str, prefix: str) -> None:
        link = node.kind == "link"
        data = webloc(node.url) if link else None
        if link and data is None:
            record["status"] = "skipped"
            self.store.put(record)
            return
        name = node.filename or node.title
        if link:
            name = sanitize(node.title, NAME_BYTES - 8) + ".webloc"
        previous_status = record["status"]
        current = record["relpath"]
        exists = bool(current) and os.path.lexists(str(self.cfg.root / current))
        if current:
            if link:
                changed = hashlib.sha256(data).hexdigest() != record["sha256"]
            else:
                changed = (node.timemodified != record["timemodified"]
                           or node.filesize != record["filesize"]
                           or (node.key.endswith(":main") and name != record["filename"]))
        else:
            changed = False

        embedded = not link and not node.timemodified and not node.filesize
        if (current and not changed and embedded and exists and not self.dry_run
                and self.stale(record["checked_at"])):
            changed = True  # fetch descarta se o sha256 for o mesmo
        if current and not changed:
            if exists:
                record["status"] = "ok"
            elif not self.restore:
                record["status"] = "deleted_locally"
            else:
                self.fetch(node, record, data, current, previous_status, kind=None)
            self.store.put(record)
            return

        meta = {"filename": name, "timemodified": node.timemodified, "filesize": node.filesize}
        if current and not exists and not self.restore:
            # apagado pelo usuario: avisa da versao nova, mas nao baixa sem --restore
            record.update(meta, status="deleted_locally", sha256=None if not link else record["sha256"])
            if link:
                record["sha256"] = hashlib.sha256(data).hexdigest()
            self.event("updated", node.title, None)
            self.store.put(record)
            return

        if current:
            home = current.rpartition("/")[0]
            stem, ext = split_ext(sanitize(self.disk_name(node, name), NAME_BYTES - 40))
            label = tr("VERSÃO NOVA", "NEW VERSION")
            wanted = "%s/%s%s (%s %s)%s" % (home, prefix, stem, label, self.day, ext)
            self.fetch(node, record, data, wanted, previous_status, "updated", meta)
        else:
            wanted = home + "/" + prefix + sanitize(self.disk_name(node, name))
            self.fetch(node, record, data, wanted, previous_status, "new", meta)
        self.store.put(record)

    def disk_name(self, node, name: str) -> str:
        return safehtml.inert((node.disk if self.cfg.naming == "title" else None) or name)

    def stale(self, checked: str | None) -> bool:
        if not checked:
            return True
        last = datetime.strptime(checked, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        now = datetime.strptime(self.now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return (now - last).total_seconds() >= 86400

    def fetch(self, node, record: dict, data, wanted: str, previous_status: str,
              kind: str | None, meta: dict | None = None) -> None:
        """Obtem o conteudo e publica em wanted. kind=None e restauracao."""
        meta = meta or {}
        limit = self.cfg.max_file_mb * 1024 * 1024
        if data is None and node.filesize > limit:
            record["status"] = "skipped"
            return
        if self.dry_run:
            if kind:
                record.update(meta, relpath=wanted, status="ok",
                              sha256=hashlib.sha256(data).hexdigest() if data else None)
                self.event(kind, node.title, wanted)
            return
        folder = self.cfg.root / wanted.rpartition("/")[0]
        temp = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".ms-", suffix=".part", dir=str(folder))
            os.close(fd)
            temp = Path(name)
            os.chmod(name, 0o644)
            if data is None:
                sha, size = self.fetcher.get(node, temp)
                if node.filesize and size < node.filesize:
                    raise MoodleError("truncated", "download incompleto")
                record["checked_at"] = self.now
            else:
                temp.write_bytes(data)
                sha = hashlib.sha256(data).hexdigest()
            if data is None and split_ext(wanted)[1].lower() in safehtml.SUFFIXES:
                page = safehtml.protect(temp.read_bytes())
                temp.write_bytes(page)
                sha = hashlib.sha256(page).hexdigest()
            if kind == "updated" and sha == record["sha256"]:
                record.update(meta, status="ok")
                return
            link_data = data is not None
            if data is None:
                self.downloaded += 1
            old = record["relpath"]
            taken = {p for p, k in self.taken.items() if k != node.key or (kind and old)}
            relpath = publish(temp, self.cfg.root, wanted, sha, taken)
            record.update(meta, relpath=relpath, sha256=sha, status="ok")
            if not link_data:
                tags.quarantine(self.cfg.root / relpath)
            self.taken[_fold(relpath)] = node.key
            if kind:
                if kind == "updated":  # etiqueta vermelha so na versao mais recente
                    for row in self.store.db.execute("SELECT relpath FROM versions WHERE key=?", (node.key,)):
                        tags.unmark(self.cfg.root / row[0])
                    tags.mark(self.cfg.root / relpath)
                self.store.add_version(record, self.now)
                self.event(kind, node.title, relpath)
        except (AuthError, ServiceUnavailable):
            raise
        except (MoodleError, OSError) as exc:
            if isinstance(exc, MoodleError) and exc.code == "toolarge":
                record["status"] = "skipped"
                return
            record["status"] = "failed"
            self.errors.append("%s: %s: %s" % (self.name, node.title, exc))
            if previous_status != "failed":
                self.event("failed", node.title, record["relpath"])
        finally:
            if temp is not None and temp.exists():
                temp.unlink()

    # -- o que sumiu -------------------------------------------------------

    def sweep(self, incomplete: set) -> None:
        for key, record in self.records.items():
            if key in self.seen:
                continue
            if record["cmid"] in incomplete:
                continue
            if self.hidden(record):
                record["status"] = "restricted"
                self.store.put(record)
            elif record["kind"] == "label" or key.startswith("r:"):
                self.store.delete(key)
            elif record["status"] != "removed":
                record["status"] = "removed"
                self.store.put(record)
                if record["kind"] in ("file", "link") and record["relpath"]:
                    self.event("removed", record["title"], record["relpath"])

    def hidden(self, record: dict) -> bool:
        if record["key"].startswith("r:"):
            return False
        if record["cmid"] is not None and record["cmid"] in self.restricted_cmids:
            return True
        parent, seen = record["remote_parent"], set()
        while parent and parent not in seen:
            if parent in self.restricted_keys:
                return True
            seen.add(parent)
            parent = (self.records.get(parent) or {}).get("remote_parent")
        return False

    def sync_announcements(self) -> None:
        try:
            posts = self.client.announcements(self.course_id)
        except (AuthError, ServiceUnavailable):
            raise
        except MoodleError as exc:
            self.errors.append("%s: avisos: %s" % (self.name, exc))
            return
        db = self.store.db
        silent = db.execute("SELECT announcements_synced FROM courses WHERE id=?",
                            (self.course_id,)).fetchone()[0] is None
        for post in posts:
            row = db.execute("SELECT modified FROM announcements WHERE discussion_id=?",
                             (post["id"],)).fetchone()
            if row is not None and row[0] == post["modified"]:
                continue
            db.execute("INSERT OR REPLACE INTO announcements VALUES(?,?,?,?)",
                       (post["id"], self.course_id, tree._name(post["subject"]), post["modified"]))
            if not silent:
                self.event("announcement", tree._name(post["subject"]), None)
        db.execute("UPDATE courses SET announcements_synced=? WHERE id=?", (self.now, self.course_id))
        self.store.commit()


# ---------------------------------------------------------------- pastas vazias

_GENERATED = {".DS_Store", "_INDEX.html", "_Novidades.md", "_News.md"}


def prune_empty(cfg: Config, store: Store) -> None:
    """Apaga pastas que o programa criou e que nao tem nenhum arquivo.

    So olha pastas registradas no banco; qualquer arquivo seu as preserva.
    """
    folders = {r[0] for r in store.db.execute(
        "SELECT relpath FROM items WHERE kind IN ('section','folder') AND relpath IS NOT NULL")}
    courses = [c.dirname for c in store.courses()]

    def drop(folder: Path, ignore: set) -> bool:
        if not folder.is_dir() or folder.is_symlink():
            return False
        entries = list(folder.iterdir())
        if any(e.name not in ignore or not e.is_file() for e in entries):
            return False
        for entry in entries:
            entry.unlink()
        folder.rmdir()
        return True

    for relpath in sorted(folders, key=lambda p: -p.count("/")):
        drop(cfg.root / relpath, {".DS_Store"})
    for dirname in courses:
        if drop(cfg.root / dirname, _GENERATED):
            parent = (cfg.root / dirname).parent
            while parent != cfg.root and drop(parent, {".DS_Store"}):
                parent = parent.parent


SPARE = 500 * 1024 * 1024  # M6: folga que nunca e ocupada


def _check_space(root: Path, needed: int) -> None:
    folder = root
    while not folder.exists():
        folder = folder.parent
    free = shutil.disk_usage(str(folder)).free
    if needed and needed + SPARE > free:
        raise MoodleError("nospace", tr("falta espaco: preciso de %d MB e ha %d MB livres",
                                        "not enough space: need %d MB, %d MB free")
                          % (needed // 1048576, free // 1048576))


def _protect_existing(cfg, store) -> None:
    """Protege as paginas baixadas antes de a protecao existir."""
    paths = [r[0] for r in store.db.execute(
        "SELECT relpath FROM items WHERE relpath IS NOT NULL UNION SELECT relpath FROM versions")]
    for relpath in paths:
        if not relpath or split_ext(relpath)[1].lower() not in safehtml.SUFFIXES:
            continue
        path = cfg.root / relpath
        try:
            if safehtml.protect_file(path):
                sha = _sha_file(path)
                for table in ("items", "versions"):
                    store.db.execute("UPDATE %s SET sha256=? WHERE relpath=?" % table, (sha, relpath))
        except OSError:
            continue
    store.commit()


# ---------------------------------------------------------------- API publica

def run(cfg: Config, client: Any, *, dry_run: bool = False, restore: bool = False,
        now: datetime | None = None, others: bool = False, progress=None) -> SyncReport:
    set_language(cfg.language)
    moment = now or datetime.now(timezone.utc)
    if dry_run:
        with Store.snapshot(cfg.state_dir / "state.db") as store:
            return _run(cfg, client, store, True, restore, moment, now, others, progress)
    with _lock(cfg.state_dir):
        with Store(cfg.state_dir / "state.db") as store:
            _recover(cfg, store)
            return _run(cfg, client, store, False, restore, moment, now, others, progress)


def _run(cfg, client, store, dry_run, restore, moment, fixed_now, others, progress) -> SyncReport:
    events: list = []
    errors: list = []
    firsts: list = []
    downloaded = 0
    enrolled: dict = {}
    if cfg.course_ids or (others and cfg.extra_ids):
        info = client.site_info()
        site = str(info.get("siteurl") or "").rstrip("/")
        if site and (origin(site), urlsplit(site).path) != (
                origin(cfg.base_url), urlsplit(cfg.base_url).path):
            raise MoodleError("wwwroot", tr("o Moodle usa outro endereço: %s", "Moodle uses a different address: %s") % site)
        enrolled = {int(c["id"]): c for c in client.courses(info["userid"])}
    wanted = list(cfg.course_ids)
    if others:
        wanted += [i for i in cfg.extra_ids if i not in enrolled]
    meta: dict = {}
    if wanted and (cfg.group or others):
        meta = {int(c["id"]): c for c in client.courses_by_field(wanted)}
    overrides = dict(cfg.semesters)
    seen = layout.first_seen(cfg.state_dir, list(enrolled), save=not dry_run)
    aside = _finished(cfg, enrolled, meta, overrides, seen) if cfg.group else set()
    jobs: list = []
    planner = ThreadPoolExecutor(max_workers=8)
    contents = {i: planner.submit(client.contents, i) for i in wanted
                if i in enrolled or i in cfg.extra_ids}
    guests = {i: planner.submit(client.guest_open, i) for i in wanted
              if i not in enrolled and i in cfg.extra_ids}
    planner.shutdown(wait=False)
    for position, course_id in enumerate(wanted):
        mine = course_id in enrolled
        course = enrolled.get(course_id) or (meta.get(course_id) if course_id in cfg.extra_ids else None)
        if course is None:
            errors.append(tr("curso %d: nao esta entre os seus cursos",
                             "course %d: not among your courses") % course_id)
            continue
        name = tree._name(course.get("fullname")) or str(course_id)
        if progress:
            progress(position + 1, len(wanted), name, {"planning": True})
        if not mine:  # confere a cada vez: a disciplina pode ter fechado
            try:
                if not guests[course_id].result():
                    errors.append(tr("%s: nao aceita mais visitantes", "%s: no longer open to guests") % name)
                    continue
            except (AuthError, ServiceUnavailable):
                raise
            except MoodleError as exc:
                errors.append("%s: %s" % (name, exc))
                continue
        folder = None
        if cfg.group:
            category = tree._name(meta.get(course_id, {}).get("categoryname"))
            group = (layout.semester_label(course, category, overrides, cfg.term_start,
                                           seen.get(course_id, 0)) if mine
                     else category or tr("Sem categoria", "No category"))
            parts = [layout.my_folder() if mine else layout.others_folder(), sanitize(group)]
            if mine and course_id in aside:
                parts.append(layout.finished_folder())
            folder = "/".join(parts + [sanitize(name, 120)])
        job = _CourseSync(cfg, client, store, course, dry_run, restore, moment, folder, mine)
        job.ahead = contents.get(course_id)
        try:
            job.load()
        except (AuthError, ServiceUnavailable):
            raise
        except Exception as exc:
            errors.append("%s: %s: %s" % (job.name, type(exc).__name__, exc))
            continue
        jobs.append(job)

    total = sum(n.filesize for job in jobs for n in job.todo)
    if not dry_run:
        _check_space(cfg.root, total)
        _protect_existing(cfg, store)
    state = {"done": 0, "start": time.monotonic()}
    lock = threading.Lock()  # o progresso chega das threads de download
    state.update(position=0, name="", fresh=0, shown=0.0)
    if not dry_run:  # sobras de uma execucao interrompida
        for leftover in cfg.root.rglob(".ms-*.part"):
            if leftover.parent.name != prefetch.STAGING:
                leftover.unlink()

    def report_bytes(size: int = 0, fresh: bool = True) -> None:
        with lock:
            state["done"] += size
            state["fresh"] += size if fresh else 0
            now = time.monotonic()
            if not progress or (size and state["done"] < total and now - state["shown"] < 0.5):
                return
            state["shown"] = now
            spent = now - state["start"]
            left = max(total - state["done"], 0)
            eta = int(left * spent / state["fresh"]) if state["fresh"] > 0 and spent > 5 else None
            progress(state["position"], len(jobs), state["name"],
                     {"done": min(state["done"], total), "total": total, "eta": eta})

    fetcher = prefetch.Prefetcher(
        client, cfg.root, [] if dry_run else [n for job in jobs for n in job.todo],
        cfg.max_file_mb * 1024 * 1024, report_bytes)
    for position, job in enumerate(jobs):
        course_id = job.course_id
        job.fetcher = fetcher
        state.update(position=position + 1, name=job.name)
        report_bytes()
        try:
            job.run()
        except (AuthError, ServiceUnavailable):
            store.commit()  # o que ja foi publicado continua registrado
            fetcher.close(finished=False)
            raise
        except Exception as exc:  # um curso com problema nao derruba os outros
            store.db.rollback()
            saved = {r[0] for r in store.db.execute("SELECT id FROM events")}
            job.events = [e for e in job.events if e.id in saved]
            errors.append("%s: %s: %s" % (job.name, type(exc).__name__, exc))
        events.extend(job.events)
        errors.extend(job.errors)
        downloaded += job.downloaded
        if job.first and any(c.id == course_id for c in store.courses()):
            firsts.append(course_id)
    fetcher.close()
    if not dry_run:
        prune_empty(cfg, store)
    return SyncReport(
        _iso(moment), _iso(fixed_now or datetime.now(timezone.utc)), tuple(events),
        tuple(firsts), downloaded, tuple(errors), dry_run)


_DROP = {"userid", "author", "userfullname", "usermodifiedfullname", "userpictureurl",
         "completiondata", "customdata", "availability", "availabilityinfo", "privatetoken"}
_SECRET_PARAMS = re.compile(r"(?i)\b(wstoken|token|sesskey|key)=[^&\"'<>\s]+")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def probe(client: Any, course_id: int) -> dict:
    """Estrutura do curso para diagnostico, sem token nem dados de usuario."""
    secret = getattr(client, "token", "")

    def clean(value: Any) -> Any:
        if isinstance(value, dict):
            out = {k: clean(v) for k, v in value.items() if k not in _DROP}
            if value.get("type") == "url" and value.get("fileurl"):
                parts = urlsplit(str(value["fileurl"]))
                out["fileurl"] = clean(urlunsplit(
                    (parts.scheme, parts.netloc.rpartition("@")[2], parts.path, "", "")))
            return out
        if isinstance(value, list):
            return [clean(v) for v in value]
        if isinstance(value, str):
            if secret:
                value = value.replace(secret, "***")
            value = re.sub(r"(tokenpluginfile\.php/)[^/\"'\s]+", r"\1***", value)
            return _EMAIL.sub("***@***", _SECRET_PARAMS.sub(r"\1=***", value))
        return value

    return {"course_id": course_id, "sections": clean(client.contents(course_id))}


def _recover(cfg: Config, store: Store) -> None:
    """Desfaz um renumber interrompido, a menos que o banco ja o tenha registrado."""
    path = cfg.state_dir / "renumber.journal"
    try:
        journal = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    done = store.db.execute("SELECT value FROM meta WHERE name='renumber'").fetchone()
    if done is None or done[0] != journal["id"]:
        base = Path(journal["root"])
        for source, target in reversed(journal["moves"]):
            src, dst = base / source, base / target
            if not os.path.lexists(str(dst)):
                continue
            if not os.path.lexists(str(src)):
                os.rename(str(dst), str(src))
            elif os.path.samefile(str(src), str(dst)):
                os.unlink(str(dst))  # parou entre o link e o unlink
    path.unlink()


class _Journal:
    """Registra cada renomeacao no disco ANTES de executa-la."""

    def __init__(self, cfg: Config) -> None:
        self.path = cfg.state_dir / "renumber.journal"
        self.data = {"id": uuid.uuid4().hex, "root": str(cfg.root), "moves": []}

    def add(self, source: str, target: str) -> None:
        self.data["moves"].append([source, target])
        temp = self.path.with_suffix(".tmp")
        with open(str(temp), "w", encoding="utf-8") as fh:
            json.dump(self.data, fh)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(temp), str(self.path))


def renumber(cfg: Config, course_id: int, *, apply: bool = False) -> list[Move]:
    """Realinha numeros (e pastas) com a ordem atual do Moodle. Nunca sobrescreve."""
    if not apply:
        with Store.snapshot(cfg.state_dir / "state.db") as store:
            return _renumber(cfg, course_id, store, False)
    with _lock(cfg.state_dir):
        with Store(cfg.state_dir / "state.db") as store:
            _recover(cfg, store)
            try:
                return _renumber(cfg, course_id, store, True)
            except BaseException:
                store.db.rollback()
                _recover(cfg, store)
                raise


def _renumber(cfg: Config, course_id: int, store: Store, apply: bool) -> list[Move]:
    records = store.records(course_id)
    course = next((c for c in store.courses() if c.id == course_id), None)
    if course is None:
        return []
    children: dict = {}
    for r in records.values():
        if r["number"] > 0:
            gone = r["status"] in ("removed", "restricted")
            parent = r["parent_key"] if gone else r["remote_parent"]
            children.setdefault(parent, []).append(r)
    versions: dict = {}
    for row in store.db.execute("SELECT id, key, relpath FROM versions ORDER BY id"):
        if row["key"] in records:
            versions.setdefault(row["key"], []).append((row["id"], row["relpath"]))

    # planejamento: (chave, relpath antigo, relpath novo, e_pasta)
    plan: list = []
    updates: list = []

    def visit(parent_key, new_dir: str) -> None:
        rows = sorted(children.get(parent_key, []), key=lambda r: (
            r["status"] == "removed", r["remote_pos"], r["number"], r["suffix"]))
        for index, r in enumerate(rows, 1):
            number = index * numbering.STEP
            prefix = numbering.label(number, "") + " "
            is_dir = r["kind"] in ("section", "folder")
            paths = [r["relpath"]] if r["relpath"] else []
            paths += [p for _, p in versions.get(r["key"], []) if p not in paths]
            new_current = None
            for old in paths:
                name = _PREFIX.sub("", old.rpartition("/")[2], count=1)
                new = new_dir + "/" + prefix + name
                plan.append((r["key"], old, new, is_dir))
                if old == r["relpath"]:
                    new_current = new
            updates.append((r["key"], number, parent_key))
            if is_dir and new_current:
                visit(r["key"], new_current)

    visit(None, course.dirname)
    root = cfg.root
    changes = [p for p in plan if p[1] != p[2]]
    if not apply:
        return [Move(k, old, new) for k, old, new, _ in changes if os.path.lexists(str(root / old))]

    current = {i: c[1] for i, c in enumerate(changes)}

    def relocate(old: str, new: str) -> None:
        for i, path in current.items():
            if path == old or path.startswith(old + "/"):
                current[i] = new + path[len(old):]

    journal = _Journal(cfg)
    present = [i for i, c in enumerate(changes) if os.path.lexists(str(root / c[1]))]
    # fase 1: nomes temporarios, do mais fundo para o mais raso (permite trocas)
    for i in sorted(present, key=lambda i: -changes[i][1].count("/")):
        path = current[i]
        temp = "%s/.ms-mv-%d-%d" % (path.rpartition("/")[0], os.getpid(), i)
        journal.add(path, temp)
        os.rename(str(root / path), str(root / temp))
        relocate(path, temp)
    # fase 2: destino final, pais antes dos filhos
    final: dict = {}
    for i in sorted(range(len(changes)), key=lambda i: changes[i][2].count("/")):
        _, _, new, is_dir = changes[i]
        head, _, name = new.rpartition("/")
        for done, (planned, actual) in final.items():  # pai que ganhou sufixo
            if head == planned or head.startswith(planned + "/"):
                head = actual + head[len(planned):]
        wanted = head + "/" + name
        if i not in present:
            final[i] = (new, wanted)
            continue
        (root / head).mkdir(parents=True, exist_ok=True)
        for candidate in _variants(wanted, is_dir):
            if os.path.lexists(str(root / candidate)):
                continue
            journal.add(current[i], candidate)
            if is_dir:
                os.rename(str(root / current[i]), str(root / candidate))
            else:
                _link_exclusive(root / current[i], root / candidate)
            break
        else:
            raise OSError(tr('nao foi possivel mover para %s', 'could not move to %s') % wanted)
        relocate(current[i], candidate)
        final[i] = (new, candidate)

    renamed = {(c[0], c[1]): final[i][1] for i, c in enumerate(changes)}
    for key, number, parent_key in updates:
        r = records[key]
        r.update(number=number, suffix="", parent_key=parent_key)
        r["relpath"] = renamed.get((key, r["relpath"]), r["relpath"])
        store.put(r)
        for vid, old in versions.get(key, []):
            store.db.execute("UPDATE versions SET relpath=? WHERE id=?",
                             (renamed.get((key, old), old), vid))
    # o id do diario entra na mesma transacao: decide entre desfazer e descartar
    store.db.execute("INSERT OR REPLACE INTO meta VALUES('renumber', ?)", (journal.data["id"],))
    store.commit()
    if journal.path.exists():
        journal.path.unlink()
    return [Move(c[0], c[1], final[i][1]) for i, c in enumerate(changes) if i in present]
