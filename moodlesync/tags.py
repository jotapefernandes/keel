"""Etiqueta do Finder na versao nova de um arquivo (so metadado, nunca o conteudo)."""
from __future__ import annotations

import plistlib
import subprocess
import time
from pathlib import Path

from .i18n import tr

_ATTR = "com.apple.metadata:_kMDItemUserTags"


def _ours() -> list:
    return ["Versão nova\n6", "New version\n6"]  # 6 = vermelho


def mark(path: Path) -> None:
    value = plistlib.dumps([tr(*_ours())], fmt=plistlib.FMT_BINARY).hex()
    subprocess.run(["/usr/bin/xattr", "-wx", _ATTR, value, str(path)], capture_output=True, check=False)


def quarantine(path: Path) -> None:
    """Marca o arquivo como vindo da internet, para o Gatekeeper avisar antes de executar.

    O que o Python baixa nao ganha essa marca sozinho.
    """
    value = "0081;%08x;Keel;" % int(time.time())
    subprocess.run(["/usr/bin/xattr", "-w", "com.apple.quarantine", value, str(path)],
                   capture_output=True, check=False)


def unmark(path: Path) -> None:
    """Remove a etiqueta so se for a nossa (nao mexe nas do usuario)."""
    done = subprocess.run(["/usr/bin/xattr", "-px", _ATTR, str(path)], capture_output=True, check=False)
    if done.returncode:
        return
    try:
        tags = plistlib.loads(bytes.fromhex(done.stdout.decode().replace(" ", "").replace("\n", "")))
    except ValueError:
        return
    kept = [t for t in tags if t not in _ours()]
    if kept == tags:
        return
    if kept:
        value = plistlib.dumps(kept, fmt=plistlib.FMT_BINARY).hex()
        subprocess.run(["/usr/bin/xattr", "-wx", _ATTR, value, str(path)], capture_output=True, check=False)
    else:
        subprocess.run(["/usr/bin/xattr", "-d", _ATTR, str(path)], capture_output=True, check=False)
