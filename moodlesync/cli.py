"""Linha de comando do moodle-sync."""
from __future__ import annotations

import argparse
import dataclasses
import getpass
import json
import os
import secrets
import sqlite3
import subprocess
import sys
import urllib.request
from pathlib import Path

from . import api, auth, config, keychain, notify, report, schedule, sync
from .models import AuthError, Config, MoodleError, ServiceUnavailable, SyncLocked
from .store import Store

OK, PARTIAL, NO_CONFIG, NEED_LOGIN, UNAVAILABLE = 0, 1, 2, 3, 4
AUTH_FLAG = "auth_notified.flag"
_PROTECTED = ("Documents", "Desktop", "Downloads")


class _Exit(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="moodlesync", description="Espelha seus cursos do Moodle em pastas locais.")
    sub = parser.add_subparsers(dest="command", metavar="COMANDO")
    p = sub.add_parser("init", help="configura o endereço do Moodle e a pasta")
    p.add_argument("--url", required=True, help="ex.: https://moodle.exemplo.edu")
    p.add_argument("--root", help="pasta dos arquivos (padrão: ~/Moodle)")
    p = sub.add_parser("login", help="entra no Moodle e guarda o token no Keychain")
    p.add_argument("--sso", action="store_true", help="login pelo navegador (CAS/SSO)")
    p = sub.add_parser("courses", help="lista e escolhe as disciplinas")
    p.add_argument("--select", nargs="+", type=int, metavar="ID")
    p = sub.add_parser("probe", help="mostra o JSON cru de uma disciplina, sem token")
    p.add_argument("course_id", type=int)
    p = sub.add_parser("sync", help="baixa as novidades")
    p.add_argument("--dry-run", action="store_true", help="só mostra o que faria")
    p.add_argument("--restore", action="store_true", help="baixa de novo o que você apagou")
    p.add_argument("--quiet", action="store_true")
    p = sub.add_parser("renumber", help="realinha os números com a ordem atual do Moodle")
    p.add_argument("course_id", type=int)
    p.add_argument("--apply", action="store_true", help="renomeia de fato (sem isto, só mostra)")
    p = sub.add_parser("schedule", help="sincronização automática de hora em hora")
    p.add_argument("action", choices=("install", "uninstall", "status"))
    sub.add_parser("doctor", help="diagnóstico, incluindo se a API móvel está ligada")
    sub.add_parser("open", help="abre o índice no navegador")
    return parser


def _agents_dir() -> Path:
    return Path(os.environ.get("MOODLESYNC_AGENTS_DIR") or Path.home() / "Library" / "LaunchAgents")


def _protected(path: Path) -> bool:
    try:
        first = Path(path).resolve().relative_to(Path.home().resolve()).parts[:1]
    except ValueError:
        return False
    return bool(first) and first[0] in _PROTECTED


def _load() -> Config:
    state_dir = config.default_state_dir()
    try:
        return config.load(state_dir)
    except FileNotFoundError:
        raise _Exit(NO_CONFIG, "Ainda não configurado. Rode: python3 -m moodlesync init --url https://SEU-MOODLE")
    except (ValueError, KeyError, TypeError) as error:
        raise _Exit(NO_CONFIG, "Configuração inválida em %s (%s). Rode `init` de novo." % (state_dir, error))


def _token(cfg: Config, run) -> str:
    token = keychain.get_token(cfg.base_url, run=run)
    if not token:
        raise AuthError("notoken", "nenhum token guardado")
    return token


def _client(cfg: Config, run):
    return api.MoodleClient(cfg.base_url, _token(cfg, run))


def _init(args, run) -> int:
    state_dir = config.default_state_dir()
    try:
        url = config.validate_base_url(args.url)
    except ValueError as error:
        raise _Exit(PARTIAL, "Endereço inválido: %s" % error)
    try:
        old = config.load(state_dir)
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        old = None
    if args.root:
        root = Path(args.root).expanduser().resolve()
    else:
        root = old.root if old else Path.home() / "Moodle"
    if old and old.base_url == url:
        cfg = dataclasses.replace(old, root=root)
    else:
        cfg = Config(base_url=url, root=root, state_dir=state_dir, course_ids=())
    config.save(cfg)
    print("Configurado: %s\nArquivos em: %s" % (url, root))
    if _protected(root):
        print("Atenção: o macOS bloqueia o agendamento em Documentos, Mesa e Downloads. Prefira ~/Moodle.")
    print("Próximo passo: python3 -m moodlesync doctor (verifica se a API do app está ligada).")
    return OK


def _login(args, run, input_fn, getpass_fn) -> int:
    cfg = _load()
    if args.sso:
        passport = secrets.token_hex(16)
        url = auth.launch_url(cfg.base_url, passport, cfg.service)
        print(
            "Login pelo navegador (SSO):\n\n"
            "1. Abra este endereço no navegador e entre com sua conta da universidade:\n\n   %s\n\n"
            "   Se aparecer \"Plugin not enabled or configured\", entre no Moodle normalmente\n"
            "   e abra o endereço de novo.\n"
            "2. Na página final há um link do tipo \"clique aqui se o aplicativo não abrir\".\n"
            "   Se o navegador perguntar se quer abrir um aplicativo, recuse.\n"
            "3. Clique com o botão direito nesse link e escolha \"Copiar endereço do link\".\n"
            "   Ele começa com moodlemobile://token=\n"
            "4. Cole abaixo e aperte Enter (o texto fica oculto). Ele vale como senha:\n"
            "   depois copie outra coisa para tirá-lo da área de transferência.\n" % url
        )
        pasted = getpass_fn("Link copiado: ").strip()
        try:
            token = auth.parse_launch_token(pasted, cfg.base_url, passport)
        except ValueError as error:
            raise _Exit(NEED_LOGIN, "Link não aceito (%s). Rode `login --sso` de novo." % error)
    else:
        username = input_fn("Usuário do Moodle: ").strip()
        password = getpass_fn("Senha (não aparece e não é gravada): ")
        token = auth.token_from_password(cfg.base_url, username, password, cfg.service)
        del password
    info = api.MoodleClient(cfg.base_url, token).site_info()
    keychain.set_token(cfg.base_url, token, run=run)
    _clear_flag(cfg)
    print("Login feito%s. Token guardado no Keychain." % (
        " como %s" % info["fullname"] if info.get("fullname") else ""))
    if info.get("downloadfiles") == 0:
        print("Atenção: este site não permite baixar arquivos pela API (downloadfiles desligado).")
    print("Próximo passo: python3 -m moodlesync courses")
    return OK


def _courses(args, run) -> int:
    cfg = _load()
    client = _client(cfg, run)
    courses = client.courses(client.site_info()["userid"])
    known = {int(c["id"]) for c in courses}
    if args.select:
        unknown = [i for i in args.select if i not in known]
        if unknown:
            raise _Exit(PARTIAL, "Você não está inscrito em: %s. Nada foi alterado."
                        % ", ".join(map(str, unknown)))
        cfg = dataclasses.replace(cfg, course_ids=tuple(dict.fromkeys(args.select)))
        config.save(cfg)
    for course in courses:
        mark = "*" if int(course["id"]) in cfg.course_ids else " "
        print("%s %6d  %s" % (mark, int(course["id"]), course.get("fullname") or course.get("shortname", "")))
    print("\n%d selecionada(s) (*). Para escolher: python3 -m moodlesync courses --select ID ID ..."
          % len(cfg.course_ids))
    return OK


def _clear_flag(cfg: Config) -> None:
    try:
        (cfg.state_dir / AUTH_FLAG).unlink()
    except FileNotFoundError:
        pass


def _notify_auth_once(cfg: Config, run) -> None:
    flag = cfg.state_dir / AUTH_FLAG
    if flag.exists():
        return
    if notify.send("Moodle: faça login de novo",
                   "A sincronização parou. Rode: python3 -m moodlesync login", run=run):
        cfg.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        flag.touch()


def _deliver(cfg: Config, result, run) -> None:
    """Gera os índices e notifica; o que falhar ao notificar fica pendente."""
    with Store(cfg.state_dir / "state.db") as store:
        try:
            report.write_all(cfg, store)
        except OSError as error:
            print("Não consegui gravar o índice: %s" % error, file=sys.stderr)
        first = set(result.first_sync_course_ids)
        for title, body, ids in notify.group(store.pending_events(), first):
            if notify.send(title, body, run=run):
                store.mark_notified(ids)


def _sync(args, run) -> int:
    cfg = _load()
    if not cfg.course_ids:
        raise _Exit(NO_CONFIG, "Nenhuma disciplina escolhida. Rode: python3 -m moodlesync courses")
    try:
        result = sync.run(cfg, _client(cfg, run), dry_run=args.dry_run, restore=args.restore)
    except AuthError:
        if not args.dry_run:
            _notify_auth_once(cfg, run)
        raise
    except SyncLocked:
        raise _Exit(PARTIAL, "Outra sincronização está em andamento.")
    if not args.dry_run:
        _clear_flag(cfg)
        _deliver(cfg, result, run)
    for error in result.errors:
        print("Erro: %s" % error, file=sys.stderr)
    if args.dry_run:
        print("Simulação: nada foi gravado.")
    if not args.quiet:
        for event in result.events:
            print("  [%s] %s: %s" % (event.kind, event.course_name, event.relpath or event.title))
        if args.dry_run:
            print("%d novidade(s) seriam registradas." % len(result.events))
        else:
            print("%d arquivo(s) baixado(s), %d novidade(s)." % (result.downloaded, len(result.events)))
    failed = any(e.kind == "failed" for e in result.events)
    return PARTIAL if result.errors or failed else OK


def _probe(args, run) -> int:
    cfg = _load()
    print(json.dumps(sync.probe(_client(cfg, run), args.course_id), ensure_ascii=False, indent=2))
    return OK


def _renumber(args, run) -> int:
    cfg = _load()
    try:
        moves = sync.renumber(cfg, args.course_id, apply=args.apply)
    except SyncLocked:
        raise _Exit(PARTIAL, "Uma sincronização está em andamento. Tente de novo em instantes.")
    if not moves:
        print("Os números já seguem a ordem atual. Nada a fazer.")
        return OK
    for move in moves:
        print("%s  ->  %s" % (move.old_relpath, move.new_relpath))
    if args.apply:
        with Store(cfg.state_dir / "state.db") as store:
            report.write_all(cfg, store)
        print("%d item(ns) renumerado(s)." % len(moves))
    else:
        print("Nada foi alterado. Para aplicar: renumber %d --apply" % args.course_id)
    return OK


def _project_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def _schedule(args, run) -> int:
    agents = _agents_dir()
    if args.action == "uninstall":
        schedule.uninstall(agents_dir=agents, run=run)
        print("Agendamento removido.")
        return OK
    if args.action == "status":
        if not schedule.plist_path(agents).exists():
            print("Agendamento não instalado.")
        elif schedule.is_loaded(run=run):
            print("Agendamento ativo (de hora em hora).")
        else:
            print("Arquivo instalado, mas não carregado. Rode `schedule install` de novo.")
        return OK
    cfg = _load()
    project = _project_dir()
    if _protected(project) or "scratch-workspaces" in project.parts:
        raise _Exit(PARTIAL, "O programa está em uma pasta temporária ou protegida pelo macOS:\n%s\n"
                    "Copie-o para um lugar fixo (ex.: ~/moodle-sync) e instale de lá." % project)
    # /usr/bin/python3 é um caminho estável; o do terminal pode mudar.
    python = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable
    path = schedule.install(python, project, cfg.state_dir, agents_dir=agents, run=run)
    print("Agendado de hora em hora (%s).\nRegistro: %s" % (path, cfg.state_dir / "sync.log"))
    return OK


def _public_config(base_url: str) -> dict:
    """Consulta pública, sem login e sem token."""
    body = json.dumps([{"index": 0, "methodname": "tool_mobile_get_public_config", "args": {}}])
    request = urllib.request.Request(
        base_url + "/lib/ajax/service.php", data=body.encode(),
        headers={"Content-Type": "application/json", "User-Agent": "moodle-sync"})
    with urllib.request.urlopen(request, timeout=20) as response:
        answer = json.loads(response.read(1_000_000).decode("utf-8"))[0]
    if answer.get("error"):
        raise ValueError("o site recusou a consulta")
    return answer["data"]


def _doctor(args, run) -> int:
    cfg = _load()
    code = OK
    print("Moodle: %s\nPasta: %s" % (cfg.base_url, cfg.root))
    if _protected(cfg.root):
        print("[atenção] Pasta protegida pelo macOS: o agendamento não conseguirá gravar nela.")
    try:
        public = _public_config(cfg.base_url)
        if public.get("enablewebservices") and public.get("enablemobilewebservice"):
            sso = public.get("typeoflogin") in (2, 3)
            print("[ok] API do app móvel ligada. Login: %s" % ("login --sso" if sso else "login"))
        else:
            print("[falha] A API do app móvel está desligada neste site. O moodle-sync não vai funcionar.")
            code = UNAVAILABLE
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        print("[?] Não consegui verificar a API sem login (%s). Teste com o app oficial do Moodle." % error)
    try:
        info = _client(cfg, run).site_info()
        print("[ok] Token válido.")
        if info.get("downloadfiles") == 0:
            print("[falha] O site não permite baixar arquivos pela API.")
            code = code or UNAVAILABLE
    except AuthError:
        print("[falha] Sem login válido. Rode `login` ou `login --sso`.")
        code = code or NEED_LOGIN
    except (MoodleError, OSError) as error:
        print("[falha] Não consegui falar com a API: %s" % error)
        code = code or UNAVAILABLE
    print("Disciplinas selecionadas: %d" % len(cfg.course_ids))
    print("Agendamento: %s" % ("instalado" if schedule.plist_path(_agents_dir()).exists() else "não instalado"))
    if notify.send("moodle-sync", "Notificação de teste.", run=run):
        print("Enviei uma notificação de teste. Se não apareceu, permita as notificações do "
              "\"Editor de Scripts\" em Ajustes do Sistema > Notificações.")
    else:
        print("[falha] Não consegui enviar notificação.")
    return code


def _open(args, run) -> int:
    cfg = _load()
    index = cfg.root / report.INDEX_NAME
    target = index if index.exists() else cfg.root
    if not target.exists():
        raise _Exit(PARTIAL, "Ainda não há nada em %s. Rode `sync` primeiro." % cfg.root)
    return OK if run(["/usr/bin/open", str(target)]).returncode == 0 else PARTIAL


def main(argv=None, *, run=subprocess.run, input_fn=input, getpass_fn=getpass.getpass) -> int:
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:  # --help ou uso errado
        return OK if stop.code == 0 else PARTIAL
    handlers = {
        "init": lambda: _init(args, run),
        "login": lambda: _login(args, run, input_fn, getpass_fn),
        "courses": lambda: _courses(args, run),
        "probe": lambda: _probe(args, run),
        "sync": lambda: _sync(args, run),
        "renumber": lambda: _renumber(args, run),
        "schedule": lambda: _schedule(args, run),
        "doctor": lambda: _doctor(args, run),
        "open": lambda: _open(args, run),
    }
    if args.command is None:
        parser.print_help()
        return OK
    try:
        return handlers[args.command]()
    except _Exit as stop:
        code, message = stop.code, str(stop)
    except AuthError as error:
        if error.code == "invalidlogin":
            message = "Usuário ou senha não aceitos. Se a universidade usa login único, rode `login --sso`."
        else:
            message = "É preciso entrar de novo: python3 -m moodlesync login (ou login --sso)."
        code = NEED_LOGIN
    except ServiceUnavailable as error:
        code, message = UNAVAILABLE, "A API do app móvel não está disponível: %s" % error
    except MoodleError as error:
        code = PARTIAL
        if error.code == "network":
            message = "Sem conexão com o Moodle: %s" % error.message
        else:
            message = "O Moodle respondeu com erro: %s" % error
    except keychain.KeychainError as error:
        code, message = PARTIAL, str(error)
    except (OSError, RuntimeError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
        code, message = PARTIAL, "Falhou: %s" % error
    except (KeyboardInterrupt, EOFError):
        code, message = PARTIAL, "Cancelado."
    print(message, file=sys.stderr)
    return code
