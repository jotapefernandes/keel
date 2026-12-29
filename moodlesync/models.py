"""Tipos compartilhados entre o motor e a UX (contrato, secao 4 do DESIGN.md)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    base_url: str
    root: Path
    state_dir: Path
    course_ids: tuple[int, ...]
    max_file_mb: int = 500
    service: str = "moodle_mobile_app"
    language: str = "pt"
    naming: str = "title"            # title | original
    group: bool = False              # organiza por semestre / categoria
    extra_ids: tuple = ()            # disciplinas abertas a visitantes
    others_enabled: bool = False     # opcional: baixar disciplinas sem matricula
    semesters: tuple = ()            # ((course_id, rotulo), ...) escolhidos pelo usuario
    closed: tuple = ()               # (id, encerrada?) marcado a mao; vale mais que o calendario
    hidden: tuple = ()               # disciplinas fora da lista (continuam sincronizando)
    term_start: str = ""             # "AAAA-MM" do 1o semestre do aluno; vazio = nomes da faculdade


@dataclass(frozen=True)
class Course:
    id: int
    shortname: str
    fullname: str
    dirname: str


@dataclass(frozen=True)
class ItemRow:
    key: str
    course_id: int
    parent_key: str | None
    kind: str  # section|folder|file|link|label
    number: int
    suffix: str
    title: str
    relpath: str | None  # relativo a root, versao mais recente; label = None
    remote_pos: int  # pre-ordem atual dentro do curso
    status: str  # ok|removed|deleted_locally|restricted|skipped|failed
    first_seen: str  # ISO 8601 UTC
    last_seen: str
    remote_parent: str | None = None  # pai atual no Moodle


@dataclass(frozen=True)
class Event:
    id: int
    kind: str  # new|updated|removed|announcement|failed
    course_id: int
    course_name: str
    title: str
    relpath: str | None
    created_at: str


@dataclass(frozen=True)
class SyncReport:
    started_at: str
    finished_at: str
    events: tuple[Event, ...]
    first_sync_course_ids: tuple[int, ...]
    downloaded: int
    errors: tuple[str, ...]
    dry_run: bool


@dataclass(frozen=True)
class Move:
    key: str
    old_relpath: str
    new_relpath: str


class MoodleError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(code, message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return "%s: %s" % (self.code, self.message)


class AuthError(MoodleError):
    """invalidtoken, invalidlogin."""


class ServiceUnavailable(MoodleError):
    """enablewsdescription, servicenotavailable, resposta nao-JSON."""


class SyncLocked(Exception):
    pass
