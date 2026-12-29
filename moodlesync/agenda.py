"""Calendario da escola: aulas, provas e quais disciplinas ja acabaram.

Fontes: o link de inscricao (.ics), que e a principal, e o Calendario do Mac
(lido pelo app) como reserva. O link e uma chave pessoal: fica no Keychain e
nunca aparece em mensagens de erro.
"""
from __future__ import annotations

import base64
import json
import os
import re
import unicodedata
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from . import keychain
from .i18n import tr

MAX_ICS = 10 * 1024 * 1024
MAX_EVENTS = 5000
GRACE = timedelta(days=1)
_EXAM = re.compile(r"\b(examen|exam|soutenances?|partiel|rattrapage|[ée]valuation|test)\b", re.I)
_EVENTS_ONLY = re.compile(r"activit[ée]s|[ée]v[èe]nements?|pr[ée]sentation", re.I)
_SMALL = {"and", "the", "of", "for", "de", "des", "et", "la", "le"}


class CalendarError(Exception):
    pass


# -- link ---------------------------------------------------------------

def _account(base_url: str) -> str:
    return "agenda:" + base_url


def set_link(base_url: str, url: str) -> None:
    url = url.strip().replace("webcal://", "https://", 1)
    if not url:
        keychain.delete_token(_account(base_url))
        return
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise CalendarError(tr('o link do calendário precisa começar com https://', 'the calendar link must start with https://'))
    keychain.set_token(_account(base_url), base64.urlsafe_b64encode(url.encode()).decode())


def get_link(base_url: str) -> str:
    stored = keychain.get_token(_account(base_url))
    return base64.urlsafe_b64decode(stored).decode() if stored else ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url: str) -> list:
    try:
        opener = urllib.request.build_opener(_NoRedirect())
        with opener.open(urllib.request.Request(url, headers={"User-Agent": "moodle-sync"}), timeout=30) as reply:
            body = reply.read(MAX_ICS + 1)
    except Exception as error:  # a mensagem original pode conter o link
        code = getattr(error, "code", None)
        raise CalendarError(tr('o link do calendário não respondeu', 'the calendar link did not respond') + (" (HTTP %d)" % code if code else "")) from None
    if len(body) > MAX_ICS:
        raise CalendarError(tr('calendário grande demais', 'calendar too large'))
    return parse_ics(body.decode("utf-8", "replace"))


def _when(value: str, params: dict) -> datetime:
    if len(value) == 8:
        return datetime.strptime(value, "%Y%m%d").astimezone()
    if value.endswith("Z"):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    naive = datetime.strptime(value, "%Y%m%dT%H%M%S")
    if "TZID" in params:
        from zoneinfo import ZoneInfo
        return naive.replace(tzinfo=ZoneInfo(params["TZID"].strip('"')))
    return naive.astimezone()


def _text(value: str) -> str:
    return " ".join(value.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",")
                    .replace("\\;", ";").replace("\\\\", "\\").split())


def parse_ics(text: str) -> list:
    if "BEGIN:VCALENDAR" not in text:
        raise CalendarError(tr('o link não devolveu um calendário', 'the link did not return a calendar'))
    events, event = [], None
    if text.count("BEGIN:VEVENT") > MAX_EVENTS:
        raise CalendarError(tr("calendário grande demais", "calendar too large"))
    for line in re.sub(r"\r?\n[ \t]", "", text).splitlines():
        if line == "BEGIN:VEVENT":
            event = {}
        elif line == "END:VEVENT" and event is not None:
            try:
                start = _when(*event["DTSTART"])
                end = _when(*event["DTEND"]) if "DTEND" in event else start
                events.append(clean({"title": _text(event.get("SUMMARY", ("",))[0]), "start": start.isoformat(),
                                     "end": end.isoformat(), "location": _text(event.get("LOCATION", ("",))[0]),
                                     "zone": event["DTSTART"][1].get("TZID", "").strip('"')}))
            except Exception:
                raise CalendarError(tr('o calendário tem um formato que o Keel não entende', 'the calendar uses a format Keel does not understand')) from None
            event = None
        elif event is not None and ":" in line:
            head, value = line.split(":", 1)
            name, *rest = head.split(";")
            if name == "RRULE":  # sem expandir repeticoes, uma materia pareceria ja ter acabado
                raise CalendarError(tr('o calendário usa eventos repetidos, que o Keel ainda não lê pelo link', 'the calendar uses recurring events, which Keel cannot read from the link yet'))
            event[name] = (value, dict(p.split("=", 1) for p in rest if "=" in p))
    return events


def clean(event: dict) -> dict:
    """Confere e limita um evento, venha do link ou do Calendario do Mac."""
    start, end = (datetime.fromisoformat(str(event[k]).replace("Z", "+00:00")) for k in ("start", "end"))
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError(tr('evento sem fuso', 'event without time zone'))
    return {"title": " ".join(str(event.get("title") or "").split())[:200], "start": start.isoformat(),
            "end": end.isoformat(), "location": " ".join(str(event.get("location") or "").split())[:120],
            "zone": str(event.get("zone") or "")[:60]}


# -- guardado -----------------------------------------------------------

def load(state_dir) -> dict:
    try:
        data = json.loads((state_dir / "agenda.json").read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"at": "", "source": "", "events": [], "links": {}, **data}


def save(state_dir, data: dict) -> None:
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = state_dir / "agenda.json.tmp"
    temp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    os.chmod(str(temp), 0o600)
    os.replace(str(temp), str(state_dir / "agenda.json"))


# -- casamento com as disciplinas ----------------------------------------

def subject(title: str) -> str:
    """'Coastal Biology - Estuaires' -> 'Coastal Biology'."""
    return title.split(" - ")[0].strip()


def is_exam(title: str) -> bool:
    return bool(_EXAM.search(title.split(" - ", 1)[-1]))


def _words(name: str) -> frozenset:
    name = re.sub(r"\s*\([^()]*\)\s*$", "", name)  # codigo no fim
    name = re.sub(r"^[A-Z0-9]{3,10}\s+-\s+", "", name)  # sigla no comeco
    plain = unicodedata.normalize("NFKD", name.lower()).encode("ascii", "ignore").decode()
    return frozenset(re.findall(r"[a-z0-9]+", plain)) - _SMALL


def match(name: str, courses: list, links: dict):
    """Id da disciplina do Moodle para um nome do calendario. So quando nao ha duvida."""
    if name in links:
        return links[name] or None
    wanted = _words(name)
    if not wanted:
        return None
    scored = [(len(wanted & w) / len(wanted | w), c["id"]) for c in courses for w in [_words(c["name"])] if w]
    best = max((s for s, _ in scored), default=0)
    found = [i for s, i in scored if s == best]
    return found[0] if best >= 0.8 and len(found) == 1 else None


def by_course(data: dict, courses: list) -> dict:
    cache, out = {}, {}
    for event in data["events"]:
        name = subject(event["title"])
        if name not in cache:
            cache[name] = match(name, courses, data["links"])
        if cache[name]:
            out.setdefault(cache[name], []).append(event)
    return out


def states(data: dict, courses: list, now: datetime | None = None, marked: dict | None = None) -> dict:
    """id -> 'ongoing' | 'finished'. Quem nao esta no calendario nem foi marcado fica de fora."""
    now = now or datetime.now(timezone.utc)
    out = {course_id: "finished" if max(datetime.fromisoformat(e["end"]) for e in events) < now - GRACE
           else "ongoing" for course_id, events in by_course(data, courses).items()}
    for course_id, closed in (marked or {}).items():
        out[course_id] = "finished" if closed else "ongoing"
    return out


def set_aside(groups: dict, state: dict, marked: dict | None = None) -> set:
    """Quem vai para 'Finalizadas': so enquanto o mesmo semestre ainda nao acabou."""
    marked = marked or {}
    busy = {group for course_id, group in groups.items() if state.get(course_id) == "ongoing"}
    # quem o aluno marcou a mao sai de lado mesmo sem calendario, se sobrar alguma nao encerrada
    open_ = {group for course_id, group in groups.items() if state.get(course_id) != "finished"}
    return {i for i, group in groups.items() if state.get(i) == "finished"
            and (group in busy or (marked.get(i) and group in open_))}
