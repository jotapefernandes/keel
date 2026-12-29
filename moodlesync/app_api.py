"""Ponte entre o app e o motor: `python3 -m moodlesync.app_api COMANDO`.

Entrada (quando houver) em JSON pela entrada padrao; saida em linhas JSON.
A ultima linha tem "ok". O token nunca aparece na saida.
"""
from __future__ import annotations

import dataclasses
import json
import os
import re
import secrets
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import agenda, api, auth, config, keychain, layout, notify, report, sync, tree, update
from .i18n import set_language, tr
from .models import AuthError, Config, MoodleError, ServiceUnavailable, SyncLocked
from .store import Store

DEFAULT_URL = ""  # cada pessoa informa o endereco do seu Moodle


LOGIN_WINDOW = 15 * 60  # o link de login so vale por 15 minutos


def emit(data: dict) -> None:
    print(json.dumps(data, ensure_ascii=False), flush=True)


def _cfg() -> Config:
    state = config.default_state_dir()
    try:
        cfg = config.load(state)
    except FileNotFoundError:
        # antes da primeira configuracao vale o idioma do Mac, que o app informa
        language = "en" if os.environ.get("MOODLESYNC_LANG") == "en" else "pt"
        cfg = Config(DEFAULT_URL, Path.home() / "Moodle", state, (), language=language)
    set_language(cfg.language)
    return cfg


def _client(cfg: Config) -> api.MoodleClient:
    token = keychain.get_token(cfg.base_url)
    if not token:
        raise AuthError("notoken", tr("faça login", "please sign in"))
    return api.MoodleClient(cfg.base_url, token)


def _read(cfg: Config, name: str) -> list:
    try:
        return json.loads((cfg.state_dir / name).read_text("utf-8"))
    except (FileNotFoundError, ValueError):
        return []


def _write(cfg: Config, name: str, data) -> None:
    cfg.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = cfg.state_dir / (name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    os.chmod(str(temp), 0o600)  # S10
    os.replace(str(temp), str(cfg.state_dir / name))


def _size(root: Path) -> int:
    total = 0
    for folder, _dirs, files in os.walk(str(root)):
        for name in files:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


# controles de direcao: fazem "gpj.exe" parecer "exe.jpg" na tela
_BIDI = dict.fromkeys(map(ord, "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"))


def _shown(text) -> str:
    return str(text or "").translate(_BIDI)


def _teachers(info: dict) -> list:
    """Professores que o Moodle publica na disciplina ('contacts'), sem repeticao."""
    names = (tree._name(c.get("fullname")) for c in info.get("contacts") or [])
    return list(dict.fromkeys(n for n in names if n))


def _zone(cfg: Config, events: list) -> str:
    """Fuso da escola: o dos eventos; sem ele, Paris para um Moodle .fr."""
    named = [e["zone"] for e in events if "/" in e["zone"]]
    if named:
        return max(set(named), key=named.count)
    return "Europe/Paris" if str(urlsplit(cfg.base_url).hostname).endswith(".fr") else ""


def agenda_view(cfg: Config, _data) -> dict:
    data = agenda.load(cfg.state_dir)
    mine = _read(cfg, "courses.json")
    names = {c["id"]: c["name"] for c in mine}
    now = datetime.now(timezone.utc)
    events, exams, unknown = [], [], {}
    cache = {}
    for event in sorted(data["events"], key=lambda e: datetime.fromisoformat(e["start"])):
        end = datetime.fromisoformat(event["end"])
        if end < now:
            continue
        name = agenda.subject(event["title"])
        if name not in cache:
            cache[name] = agenda.match(name, mine, data["links"])
        row = {"title": _shown(event["title"]), "subject": _shown(name), "start": event["start"],
               "end": event["end"], "location": _shown(event["location"]), "course": cache[name],
               "exam": agenda.is_exam(event["title"])}
        if datetime.fromisoformat(event["start"]) < now + timedelta(days=14):
            events.append(row)
        if row["exam"]:
            exams.append(row)
        if not cache[name] and name not in data["links"] and not agenda._EVENTS_ONLY.search(name):
            entry = unknown.setdefault(name, {"name": _shown(name), "key": name, "count": 0, "start": event["start"]})
            entry["count"] += 1
    return {"classes": events, "exams": exams, "unknown": [u for u in unknown.values() if u["count"] >= 2],
            "courses": [{"id": i, "name": _shown(n)} for i, n in sorted(names.items(), key=lambda x: x[1].casefold())],
            "source": data["source"], "at": data["at"], "count": len(data["events"]),
            "hasLink": bool(agenda.get_link(cfg.base_url)), "zone": _zone(cfg, data["events"])}


def agenda_refresh(cfg: Config, data: dict) -> dict:
    """Link primeiro; se faltar ou falhar, os eventos que o app leu do Calendario do Mac."""
    events, source, problem = [], "", ""
    link = agenda.get_link(cfg.base_url)
    if link:
        try:
            events, source = agenda.fetch(link), "link"
        except agenda.CalendarError as error:
            problem = str(error)
    if not events and data.get("events"):
        for raw in data["events"][:agenda.MAX_EVENTS]:
            try:
                events.append(agenda.clean(raw))
            except (KeyError, ValueError, TypeError):
                continue
        source = "mac"
    if events:  # um calendario vazio ou com erro nunca apaga o que ja se sabe
        saved = agenda.load(cfg.state_dir)
        agenda.save(cfg.state_dir, dict(saved, events=events, source=source,
                                        at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    return {"source": source, "count": len(events), "linkError": problem}


def agenda_link(cfg: Config, data: dict) -> dict:
    try:
        agenda.set_link(cfg.base_url, str(data.get("url") or ""))
    except (agenda.CalendarError, keychain.KeychainError) as error:
        raise MoodleError("calendar", str(error))
    return {}


def agenda_map(cfg: Config, data: dict) -> dict:
    """'Esta materia do calendario e aquela disciplina' (0 = ignorar)."""
    saved = agenda.load(cfg.state_dir)
    saved["links"][str(data["name"])] = int(data["course"])
    agenda.save(cfg.state_dir, saved)
    return {}


def _teacher_names(row: dict):
    """None = lista gravada antes de guardarmos professores (o app busca de novo)."""
    return [_shown(n) for n in row["teachers"]] if "teachers" in row else None


def _tighten(folder: Path) -> None:
    """Arquivos de estado antigos passam a ser legiveis so pelo dono."""
    for path in folder.glob("*.json"):
        try:
            os.chmod(str(path), 0o600)
        except OSError:
            pass


def status(cfg: Config, _data) -> dict:
    _tighten(cfg.state_dir)
    overrides = dict(cfg.semesters)
    stored, news = {}, []
    database = cfg.state_dir / "state.db"
    if database.exists():
        with Store.snapshot(database) as store:
            for course in store.courses():
                items = store.items(course.id)
                stored[course.id] = {
                    "dir": str(cfg.root / course.dirname) if (cfg.root / course.dirname).is_dir() else "",
                    "files": sum(1 for i in items if i.kind == "file" and i.status == "ok")}
                # com "outras disciplinas" desligado, a tela mostra so as matriculadas
                if cfg.others_enabled or course.id not in cfg.extra_ids:
                    news.extend(store.recent_events(course.id, 40))
    news.sort(key=lambda e: e.id, reverse=True)
    courses = []
    mine = _read(cfg, "courses.json")
    seen = layout.first_seen(cfg.state_dir, [c["id"] for c in mine], save=False)
    for c in mine:
        label = layout.semester_label(c, c.get("category"), overrides, cfg.term_start, seen.get(c["id"], 0))
        courses.append(dict(
            id=c["id"], name=_shown(c["name"]), semester=label, custom=c["id"] in overrides,
            teachers=_teacher_names(c), selected=c["id"] in cfg.course_ids, **stored.get(c["id"], {"dir": "", "files": 0})))
    marked = dict(cfg.closed)
    state = agenda.states(agenda.load(cfg.state_dir), mine, marked=marked)
    aside = agenda.set_aside({row["id"]: row["semester"] for row in courses}, state, marked,
                             layout.past_labels(cfg.term_start))
    for row in courses:
        row.update(state=state.get(row["id"], ""), marked=row["id"] in marked, aside=row["id"] in aside,
                   hidden=row["id"] in cfg.hidden)
    catalog = [dict(c, teachers=_teacher_names(c), selected=c["id"] in cfg.extra_ids, **stored.get(c["id"], {"dir": ""}))
               for c in _read(cfg, "catalog.json")]
    last = _read(cfg, "last.json") or {}
    return {
        "url": cfg.base_url, "root": str(cfg.root), "language": cfg.language, "naming": cfg.naming,
        "termStart": cfg.term_start,
        "loggedIn": bool(keychain.get_token(cfg.base_url)),
        "courses": courses, "catalog": catalog, "lastSync": last.get("at", ""),
        "errors": last.get("errors", []),
        "othersEnabled": cfg.others_enabled,
        "bytes": _size(cfg.root),
        "news": [{"id": e.id, "kind": e.kind, "course": _shown(e.course_name), "title": _shown(e.title),
                  "path": str(cfg.root / e.relpath) if e.relpath else "", "at": e.created_at}
                 for e in news[:60]],
    }


def files(cfg: Config, _data) -> dict:
    """Arquivos que estao no disco, com a disciplina e quem enviou."""
    rows = []
    database = cfg.state_dir / "state.db"
    if database.exists():
        with Store.snapshot(database) as store:
            for course in sorted(store.courses(), key=lambda c: c.fullname.casefold()):
                if not cfg.others_enabled and course.id in cfg.extra_ids:
                    continue
                for item in store.files(course.id):
                    path = cfg.root / item["relpath"]
                    if not os.path.lexists(str(path)):
                        continue
                    rows.append({"id": item["key"], "name": _shown(sync.plain_name(path.name)),
                                 "courseId": course.id, "course": _shown(course.fullname),
                                 "author": _shown(item["author"]), "path": str(path), "at": item["first_seen"]})
    return {"files": rows}


def courses(cfg: Config, _data) -> dict:
    """Atualiza a lista de disciplinas em que o usuario esta matriculado."""
    client = _client(cfg)
    mine = client.courses(client.site_info()["userid"])
    meta = {int(c["id"]): c for c in client.courses_by_field([int(c["id"]) for c in mine])} if mine else {}
    known = _read(cfg, "courses.json")
    rows = [{"id": int(c["id"]), "name": tree._name(c.get("fullname")) or str(c["id"]),
             "startdate": int(c.get("startdate") or 0),
             "category": tree._name(meta.get(int(c["id"]), {}).get("categoryname")),
             "teachers": _teachers(meta.get(int(c["id"]), {}))} for c in mine]
    _write(cfg, "courses.json", sorted(rows, key=lambda r: r["name"].casefold()))
    layout.first_seen(cfg.state_dir, [r["id"] for r in rows])
    cfg = _cfg()  # M4: nao desfaz ajustes feitos enquanto a lista era buscada
    if not known:  # primeira vez: marca todas as minhas
        cfg = dataclasses.replace(cfg, course_ids=tuple(r["id"] for r in rows), group=True)
        config.save(cfg)
    return {"count": len(rows)}


def catalog(cfg: Config, _data) -> dict:
    """Disciplinas abertas a visitantes sem senha, com contagem e tamanho."""
    client = _client(cfg)
    mine = {int(c["id"]) for c in client.courses(client.site_info()["userid"])}
    candidates = [c for c in client.courses_by_field()
                  if "guest" in c.get("enrollmentmethods", []) and int(c["id"]) not in mine]
    rows = []
    for index, course in enumerate(candidates, 1):
        name = tree._name(course.get("fullname")) or str(course["id"])
        emit({"progress": name, "i": index, "n": len(candidates)})
        try:
            if not client.guest_open(int(course["id"])):
                continue
            files = [f for s in client.contents(int(course["id"])) for m in s.get("modules") or []
                     for f in m.get("contents") or [] if f.get("type") == "file"]
        except (AuthError, ServiceUnavailable):
            raise
        except MoodleError:
            continue
        if not files:
            continue  # nada para baixar: nao polui o catalogo nem cria pasta vazia
        rows.append({"id": int(course["id"]), "name": name, "teachers": _teachers(course),
                     "category": tree._name(course.get("categoryname")), "files": len(files),
                     "mb": round(sum(f.get("filesize") or 0 for f in files) / 1048576, 1)})
        time.sleep(0.2)
    _write(cfg, "catalog.json", sorted(rows, key=lambda r: (r["category"], r["name"])))
    listed = {r["id"] for r in rows}
    cfg = _cfg()  # M4: a busca demora; vale o que foi marcado nesse meio tempo
    config.save(dataclasses.replace(cfg, extra_ids=tuple(i for i in cfg.extra_ids if i in listed)))
    return {"count": len(rows)}


def _yes(value) -> bool:
    return value in (True, 1, "1", "true")


def _self_enrol(client, course: dict) -> tuple:
    """(situacao, motivo). So diz que da para entrar quando o Moodle confirma."""
    methods = course.get("enrollmentmethods") or []
    course_id = int(course["id"])
    try:
        if "self" in methods:
            ways, reason = set(), ""
            for method in client.enrolment_methods(course_id):
                if method.get("type") != "self":
                    continue
                info = client.self_enrol_info(method["id"]) if _yes(method.get("status")) else method
                if _yes(info.get("status")):
                    ways.add("key" if info.get("enrolpassword") else "open")
                elif isinstance(info.get("status"), str) and info["status"] not in ("0", "false"):
                    reason = reason or _shown(tree._name(info["status"]))[:200]
            if ways:
                return ("open" if "open" in ways else "key"), ""
            return "closed", reason
        if "guest" in methods and client.guest_open(course_id):
            return "guest", ""
    except (AuthError, ServiceUnavailable):
        raise
    except MoodleError:
        return "unknown", ""
    return "no", ""


def _enrolled_ids(client) -> set:
    return {int(c["id"]) for c in client.courses(client.site_info()["userid"])}


def _fetch_all(cfg: Config) -> dict:
    client = _client(cfg)
    mine = sorted(_enrolled_ids(client))
    rows = []
    for course in client.courses_by_field():
        if course.get("format") == "site":  # a pagina inicial do Moodle nao e disciplina
            continue
        course_id = int(course["id"])
        summary = " ".join("".join(tree._parse(course.get("summary")).text).split())
        rows.append({"id": course_id, "name": tree._name(course.get("fullname")) or str(course_id),
                     "category": tree._name(course.get("categoryname")), "teachers": _teachers(course),
                     "summary": summary[:300],
                     "methods": [m for m in course.get("enrollmentmethods") or [] if m in ("self", "guest")]})
    data = {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "mine": mine, "courses": rows}
    _write(cfg, "browse.json", data)
    return data


def browse(cfg: Config, data: dict) -> dict:
    """Todas as disciplinas que o Moodle mostra ao usuario. So le."""
    saved = None if data.get("refresh") else _read(cfg, "browse.json")
    saved = saved or _fetch_all(cfg)
    mine = set(saved["mine"]) | {c["id"] for c in _read(cfg, "courses.json")}
    rows = []
    for c in saved["courses"]:
        if c["id"] in mine:
            enrol = "enrolled"
        else:  # a lista so diz quais jeitos existem; se da para entrar e conferido por disciplina
            enrol = "check" if "self" in c["methods"] else "checkguest" if "guest" in c["methods"] else "no"
        rows.append({"id": c["id"], "name": _shown(c["name"]), "category": _shown(c["category"]),
                     "teachers": [_shown(n) for n in c["teachers"]], "summary": _shown(c["summary"]),
                     "enrol": enrol, "reason": "",
                     "url": "%s/enrol/index.php?id=%d" % (cfg.base_url, c["id"])})
    rows.sort(key=lambda r: r["name"].casefold())
    return {"courses": rows, "at": saved["at"]}


def enrol_status(cfg: Config, data: dict) -> dict:
    """Confere a matricula propria das disciplinas que estao na tela."""
    known = {c["id"]: c for c in (_read(cfg, "browse.json") or {}).get("courses", [])}
    client = _client(cfg)
    out = []
    for course_id in [int(i) for i in data.get("courses", [])][:10]:  # ate 3 pedidos cada
        if course_id in known:
            enrol, reason = _self_enrol(client, {"id": course_id, "enrollmentmethods": known[course_id]["methods"]})
            out.append({"id": course_id, "enrol": enrol, "reason": reason})
    return {"states": out}


def enrol_check(cfg: Config, data: dict) -> dict:
    """Depois de o usuario voltar do navegador: a matricula saiu?"""
    course_id = int(data["course"])
    return {"course": course_id, "enrolled": course_id in _enrolled_ids(_client(cfg))}


def _run_sync(cfg: Config, others: bool, restore: bool = False) -> dict:
    result = sync.run(
        cfg, _client(cfg), others=others, restore=restore,
        progress=lambda i, n, name, extra: emit(dict(extra, progress=name, i=i, n=n)))
    with Store(cfg.state_dir / "state.db") as store:
        report.write_all(cfg, store)
        pending = store.pending_events()
        messages = notify.summarize(pending, set(result.first_sync_course_ids))
        store.mark_notified([e.id for e in pending])
    _write(cfg, "last.json", {"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                              "errors": list(result.errors)})
    return {"downloaded": result.downloaded, "events": len(result.events), "errors": list(result.errors),
            "notifications": [{"title": t, "body": b} for t, b in messages]}


def run_sync(cfg: Config, data: dict) -> dict:
    return _run_sync(cfg, bool(data.get("others")) and cfg.others_enabled, bool(data.get("restore")))


def _move_root(cfg: Config, new: Path) -> None:
    """Leva o que o programa criou para a pasta nova (nunca sobrescreve)."""
    database = cfg.state_dir / "state.db"
    if not database.exists() or not cfg.root.is_dir():
        return
    with Store.snapshot(database) as store:
        tops = sorted({c.dirname.split("/")[0] for c in store.courses()})
    tops += ["_INDEX.html"]
    present = [t for t in tops if (cfg.root / t).exists()]
    clash = [t for t in present if (new / t).exists()]
    if clash:
        raise MoodleError("exists", tr("a pasta escolhida já tem: %s", "the chosen folder already has: %s")
                          % ", ".join(clash))
    new.mkdir(parents=True, exist_ok=True)
    for name in present:
        shutil.move(str(cfg.root / name), str(new / name))


def _forget_site(cfg: Config) -> None:
    """Troca de Moodle: apaga o token antigo e guarda o banco de lado. Os arquivos baixados ficam."""
    keychain.delete_token(cfg.base_url)
    agenda.set_link(cfg.base_url, "")
    for name in ("courses.json", "catalog.json", "browse.json", "seen.json", "agenda.json", "last.json", "passport.json"):
        try:
            (cfg.state_dir / name).unlink()
        except FileNotFoundError:
            pass
    database = cfg.state_dir / "state.db"
    if database.exists():
        os.replace(str(database), str(cfg.state_dir / ("state-%d.db" % time.time())))


def settings(cfg: Config, data: dict) -> dict:
    changes: dict = {}
    for key in ("language", "naming"):
        if key in data:
            changes[key] = str(data[key])
    if "url" in data:
        address = str(data["url"]).strip()
        if address and "://" not in address:
            address = "https://" + address
        try:
            changes["base_url"] = config.validate_base_url(address)
        except ValueError as error:
            raise MoodleError("url", str(error))
    if "others_enabled" in data:
        changes["others_enabled"] = bool(data["others_enabled"])
    if "selected" in data:
        changes["course_ids"] = tuple(int(i) for i in data["selected"])
        changes["group"] = True
    if "extra" in data:
        changes["extra_ids"] = tuple(int(i) for i in data["extra"])
    if "semester" in data:
        chosen = dict(cfg.semesters)
        course_id, label = int(data["semester"][0]), str(data["semester"][1]).strip()[:40]
        chosen.pop(course_id, None)
        if label:
            chosen[course_id] = label
        changes["semesters"] = tuple(sorted(chosen.items()))
    if "closed" in data:
        marked = dict(cfg.closed)
        course_id, value = int(data["closed"][0]), str(data["closed"][1])
        marked.pop(course_id, None)
        if value in ("yes", "no"):
            marked[course_id] = value == "yes"
        changes["closed"] = tuple(sorted(marked.items()))
    if "hide" in data:
        course_id, hide = int(data["hide"][0]), bool(data["hide"][1])
        hidden = set(cfg.hidden) - {course_id}
        changes["hidden"] = tuple(sorted(hidden | {course_id} if hide else hidden))
    if "term_start" in data:
        value = str(data["term_start"])
        if value and not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", value):
            raise MoodleError("term", tr("data de semestre inválida", "invalid semester date"))
        if value:  # marca as de hoje antes que o tempo passe
            layout.first_seen(cfg.state_dir, [c["id"] for c in _read(cfg, "courses.json")])
        changes["term_start"] = value
    if "root" in data:
        new = Path(data["root"]).expanduser().resolve()
        old = cfg.root.resolve()
        if new != old:
            if old in new.parents:
                raise MoodleError("inside", tr("escolha uma pasta fora da atual",
                                               "choose a folder outside the current one"))
            _move_root(cfg, new)
            changes["root"] = new
    if cfg.base_url and changes.get("base_url", cfg.base_url) != cfg.base_url:
        _forget_site(cfg)  # M5/S20: outro Moodle, outros numeros de disciplina e outro token
        changes.update(course_ids=(), extra_ids=(), semesters=(), closed=(), hidden=())
    config.save(dataclasses.replace(cfg, **changes))
    return {}


def run_update(_cfg_: Config, _data) -> dict:
    return {"updated": update.check(), "managed": (update.MANAGED / ".git").is_dir()}


def login_url(cfg: Config, _data) -> dict:
    if not cfg.base_url:
        raise MoodleError("url", tr("informe o endereço do seu Moodle", "enter your Moodle address"))
    passport = secrets.token_hex(16)
    _write(cfg, "passport.json", {"value": passport, "at": time.time()})
    config.save(cfg)
    return {"url": auth.launch_url(cfg.base_url, passport, cfg.service, urlscheme="moodlesync")}


def login_finish(cfg: Config, data: dict) -> dict:
    pending = _read(cfg, "passport.json")
    passport = ""
    if isinstance(pending, dict) and time.time() - pending.get("at", 0) < LOGIN_WINDOW:
        passport = pending.get("value", "")
    if not passport:
        raise AuthError("nopassport", tr("clique em Entrar de novo", "click Sign in again"))
    try:
        token = auth.parse_launch_token(data["url"], cfg.base_url, passport)
    except ValueError as error:
        raise AuthError("badtoken", str(error))
    api.MoodleClient(cfg.base_url, token).site_info()
    keychain.set_token(cfg.base_url, token)
    (cfg.state_dir / "passport.json").unlink()
    return {}


def logout(cfg: Config, _data) -> dict:
    keychain.delete_token(cfg.base_url)
    return {}


def renumber(cfg: Config, data: dict) -> dict:
    moves = sync.renumber(cfg, int(data["course"]), apply=bool(data.get("apply")))
    if data.get("apply"):
        with Store(cfg.state_dir / "state.db") as store:
            report.write_all(cfg, store)
    return {"moves": [{"from": m.old_relpath, "to": m.new_relpath} for m in moves]}


COMMANDS = {
    "status": status, "files": files, "browse": browse, "enrol-status": enrol_status, "enrol-check": enrol_check, "courses": courses, "catalog": catalog, "sync": run_sync,
    "settings": settings, "login-url": login_url, "login-finish": login_finish,
    "logout": logout, "renumber": renumber, "update": run_update,
    "agenda": agenda_view, "agenda-refresh": agenda_refresh, "agenda-link": agenda_link, "agenda-map": agenda_map,
}


def main(argv: list | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        raw = "" if sys.stdin.isatty() else sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        result = COMMANDS[args[0]](_cfg(), data)
    except AuthError as error:
        emit({"ok": False, "code": "auth", "error": str(error)})
        return 3
    except SyncLocked:
        emit({"ok": False, "code": "busy", "error": tr("já há uma sincronização em andamento",
                                                       "a sync is already running")})
        return 1
    except MoodleError as error:
        emit({"ok": False, "code": error.code, "error": str(error)})
        return 1
    except (agenda.CalendarError, keychain.KeychainError) as error:  # ja vem escrito para quem usa
        emit({"ok": False, "code": "internal", "error": str(error)})
        return 1
    except Exception as error:  # o app mostra a mensagem em vez de fechar
        emit({"ok": False, "code": "internal", "error": "%s: %s" % (type(error).__name__, error)})
        return 1
    emit(dict(result, ok=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
