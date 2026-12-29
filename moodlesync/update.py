"""Atualizacao automatica: so para a copia instalada pelo install.sh.

Busca as etiquetas de versao (vX.Y.Z) no repositorio de origem, compila a mais
nova e reinstala. Se a compilacao falhar, volta para a versao anterior.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

MANAGED = Path.home() / "Library/Application Support/Keel/src"
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def _version(text: str) -> tuple:
    match = _TAG.match("v" + text.strip().lstrip("v"))
    return tuple(int(n) for n in match.groups()) if match else (0, 0, 0)


def _run(args: list, cwd: Path) -> str:
    return subprocess.run(args, cwd=str(cwd), check=True, capture_output=True,
                          text=True, timeout=900).stdout


def check(source: Path = MANAGED, *, run=_run) -> str | None:
    """Atualiza se houver versao nova; devolve o numero dela, ou None."""
    if not (source / ".git").is_dir():
        return None
    try:
        run(["git", "fetch", "--quiet", "--tags", "origin"], source)
    except subprocess.CalledProcessError:
        # sem rede, ou uma etiqueta ja instalada foi movida na origem (o git a recusa);
        # versoes novas que tenham chegado continuam valendo
        pass
    tags = [t for t in run(["git", "tag", "--list", "v*"], source).split() if _TAG.match(t)]
    if not tags:
        return None
    newest = max(tags, key=_version)
    stamp = source / ".installed"
    installed = stamp.read_text().strip() if stamp.is_file() else "0.0.0"
    if _version(newest) <= _version(installed):
        return None
    previous = run(["git", "rev-parse", "HEAD"], source).strip()
    run(["git", "checkout", "--quiet", newest], source)
    try:
        run(["bash", "app/build.sh"], source)
    except subprocess.CalledProcessError:
        run(["git", "checkout", "--quiet", previous], source)
        raise
    return newest.lstrip("v")
