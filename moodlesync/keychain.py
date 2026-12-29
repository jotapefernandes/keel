"""Token no Keychain do macOS, via `security`. O token nunca vai em argv."""
from __future__ import annotations

import re
import subprocess
from .i18n import tr

SERVICE = "moodle-sync"
_SECURITY = "/usr/bin/security"
# `security -i` interpreta a linha como um shell simples; aceitamos só
# caracteres que não exigem escape.
_SAFE = re.compile(r"[A-Za-z0-9._~:/+=%@\[\]-]+")


class KeychainError(Exception):
    pass


def _quoted(value: str, what: str) -> str:
    if not _SAFE.fullmatch(value):
        raise KeychainError(tr('%s contém caracteres não suportados.', '%s contains unsupported characters.') % what)
    return '"%s"' % value


def set_token(base_url, token, *, run=subprocess.run) -> None:
    line = "add-generic-password -U -s %s -a %s -w %s\n" % (
        _quoted(SERVICE, "Serviço"),
        _quoted(base_url, tr('O endereço do Moodle', 'The Moodle address')),
        _quoted(token, "O token"),
    )
    result = run([_SECURITY, "-i"], input=line, capture_output=True, text=True, timeout=30)
    # `security -i` pode sair com 0 mesmo se o subcomando falhar: conferimos lendo.
    if result.returncode != 0 or get_token(base_url, run=run) != token:
        raise KeychainError(tr('Não foi possível gravar o token no Keychain.', 'Could not save the token in the Keychain.'))


def get_token(base_url, *, run=subprocess.run):
    result = run(
        [_SECURITY, "find-generic-password", "-s", SERVICE, "-a", base_url, "-w"],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        return None
    return result.stdout.rstrip("\n") or None


def delete_token(base_url, *, run=subprocess.run) -> None:
    run(
        [_SECURITY, "delete-generic-password", "-s", SERVICE, "-a", base_url],
        capture_output=True, text=True, timeout=30,
    )
