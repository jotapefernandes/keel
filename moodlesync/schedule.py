"""Agendamento de hora em hora com um LaunchAgent."""
from __future__ import annotations

import os
import plistlib
import subprocess
from pathlib import Path

LABEL = "local.moodle-sync"
_LAUNCHCTL = "/bin/launchctl"


def _domain() -> str:
    return "gui/%d" % os.getuid()


def plist_path(agents_dir: Path) -> Path:
    return Path(agents_dir) / (LABEL + ".plist")


def plist(python: str, project_dir: Path, state_dir: Path, minute: int = 17) -> bytes:
    for value in (python, project_dir, state_dir):
        if not os.path.isabs(str(value)):
            raise ValueError("O agendamento exige caminhos absolutos: %s" % value)
    if not 0 <= minute <= 59:
        raise ValueError("O minuto deve estar entre 0 e 59.")
    log = str(Path(state_dir) / "sync.log")
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [str(python), "-m", "moodlesync", "sync", "--quiet"],
        "WorkingDirectory": str(project_dir),
        "EnvironmentVariables": {"MOODLESYNC_STATE_DIR": str(state_dir)},
        # StartCalendarInterval: execução perdida com o Mac dormindo roda ao acordar.
        "StartCalendarInterval": {"Minute": minute},
        "StandardOutPath": log,
        "StandardErrorPath": log,
    })


def install(python, project_dir, state_dir, minute=17, *, agents_dir, run=subprocess.run) -> Path:
    data = plist(python, project_dir, state_dir, minute)
    Path(state_dir).mkdir(parents=True, exist_ok=True, mode=0o700)
    Path(agents_dir).mkdir(parents=True, exist_ok=True)
    path = plist_path(agents_dir)
    path.write_bytes(data)
    # Remove uma versão carregada antes (falha se não houver: ignorado).
    run([_LAUNCHCTL, "bootout", "%s/%s" % (_domain(), LABEL)], capture_output=True, text=True)
    result = run([_LAUNCHCTL, "bootstrap", _domain(), str(path)], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError("launchctl bootstrap falhou: %s" % (result.stderr or "").strip())
    return path


def uninstall(*, agents_dir, run=subprocess.run) -> None:
    run([_LAUNCHCTL, "bootout", "%s/%s" % (_domain(), LABEL)], capture_output=True, text=True)
    path = plist_path(agents_dir)
    if path.exists():
        path.unlink()


def is_loaded(*, run=subprocess.run) -> bool:
    result = run([_LAUNCHCTL, "print", "%s/%s" % (_domain(), LABEL)], capture_output=True, text=True)
    return result.returncode == 0
