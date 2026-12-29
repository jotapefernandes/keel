"""Obtencao do token: senha (token.php) ou SSO (launch.php)."""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
from urllib.parse import unquote, urlencode

from .api import build_opener, post_json
from .config import validate_base_url
from .models import ServiceUnavailable


def token_from_password(base_url: str, username: str, password: str, service: str) -> str:
    base_url = validate_base_url(base_url)
    data = post_json(build_opener(base_url), base_url + "/login/token.php",
                     [("username", username), ("password", password), ("service", service)],
                     30, password)
    token = data.get("token") if isinstance(data, dict) else None
    if not token:
        raise ServiceUnavailable("invalidresponse", "o servidor nao devolveu um token")
    return str(token)


def launch_url(base_url: str, passport: str, service: str, urlscheme: str = "moodlemobile") -> str:
    query = urlencode({"service": service, "passport": passport, "urlscheme": urlscheme})
    return "%s/admin/tool/mobile/launch.php?%s" % (validate_base_url(base_url), query)


def parse_launch_token(pasted: str, base_url: str, passport: str) -> str:
    text = pasted.strip().strip("\"'<>").strip()
    match = re.search(r"(?:^|://)token=([A-Za-z0-9+/=%_-]+)", text)
    if not match:
        raise ValueError("cole o endereco inteiro, no formato esquema://token=...")
    encoded = unquote(match.group(1))
    if len(encoded) % 4 == 1 and encoded.endswith("/"):
        encoded = encoded[:-1]
    try:
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True).decode("ascii")
    except (binascii.Error, ValueError):
        raise ValueError("o trecho depois de token= nao e base64 valido (copiou inteiro?)") from None
    parts = raw.split(":::")
    if len(parts) < 2:
        raise ValueError("conteudo do token em formato inesperado")
    expected = hashlib.md5((validate_base_url(base_url) + passport).encode("utf-8")).hexdigest()
    if not hmac.compare_digest(parts[0].encode("ascii"), expected.encode("ascii")):
        raise ValueError("assinatura nao confere: URL diferente da do site, ou link de outra tentativa")
    if not re.fullmatch(r"[A-Za-z0-9]+", parts[1]):
        raise ValueError("token com caracteres inesperados")
    return parts[1]
