"""Atualizacao automatica: so para a copia instalada pelo install.sh.

Busca as etiquetas de versao (vX.Y.Z) no repositorio de origem, compila a mais
nova e reinstala. Se a compilacao falhar, volta para a versao anterior.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

MANAGED = Path.home() / "Library/Application Support/Keel/src"
SIGNERS = "release_signers"  # se existir, so entram versoes assinadas
_TAG = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")


def _version(text: str) -> tuple:
    match = _TAG.match("v" + text.strip().lstrip("v"))
    return tuple(int(n) for n in match.groups()) if match else (0, 0, 0)


_TOOLS = {"git": "/usr/bin/git", "bash": "/bin/bash"}


def _run(args: list, cwd: Path) -> str:
    args = [_TOOLS.get(args[0], args[0])] + args[1:]  # nunca um "git" qualquer do PATH
    return subprocess.run(args, cwd=str(cwd), check=True, capture_output=True,
                          text=True, timeout=900).stdout


# o git escolhe o verificador pela assinatura, nao por gpg.format: sem isto, uma assinatura
# PGP ou X.509 iria para o gpg e valeria qualquer chave do chaveiro
_NO_GPG = [arg for name in ("gpg.program", "gpg.openpgp.program", "gpg.x509.program")
           for arg in ("-c", name + "=/usr/bin/false")]


def _signed(tag: str, signers: Path, source: Path, run) -> bool:
    """Etiqueta assinada por uma chave conhecida, e com o mesmo nome dentro da assinatura."""
    try:
        run(["git", *_NO_GPG, "-c", "gpg.format=ssh", "-c", "gpg.ssh.allowedSignersFile=%s" % signers,
             "verify-tag", "refs/tags/" + tag], source)
        body = run(["git", "cat-file", "tag", "refs/tags/" + tag], source)
    except subprocess.CalledProcessError:
        return False
    # impede republicar uma versao antiga assinada com um numero maior
    return "\ntag %s\n" % tag in body.split("\n\n", 1)[0] + "\n"


def check(source: Path = MANAGED, *, run=_run, require_signature: bool = True) -> str | None:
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
    stamp = source / ".installed"
    installed = stamp.read_text().strip() if stamp.is_file() else "0.0.0"
    # a lista de chaves vem da versao JA instalada, nunca da que esta chegando
    signers = source / SIGNERS
    newer = sorted((t for t in tags if _version(t) > _version(installed)), key=_version, reverse=True)
    if require_signature and not signers.is_file():
        return None  # S19: sem a lista de chaves nada e aceito
    if signers.is_file():
        newer = [t for t in newer if _signed(t, signers, source, run)]
    if not newer:
        return None
    newest = newer[0]
    previous = run(["git", "rev-parse", "HEAD"], source).strip()
    # pelo commit, nunca pelo nome: um branch "vX.Y.Z" teria preferencia sobre a etiqueta
    commit = run(["git", "rev-parse", "--verify", "refs/tags/%s^{commit}" % newest], source).strip()
    # compila so o que veio assinado: desfaz edicoes e apaga sobras na copia gerenciada
    run(["git", "checkout", "--quiet", "--force", "--detach", commit], source)
    run(["git", "clean", "--quiet", "-fdx", "-e", ".installed"], source)
    try:
        run(["bash", "app/build.sh"], source)
    except subprocess.CalledProcessError:
        run(["git", "checkout", "--quiet", "--force", "--detach", previous], source)
        raise
    return newest.lstrip("v")
