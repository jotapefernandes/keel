"""Cliente da API do app movel do Moodle.

O token vai apenas no corpo de um POST, apenas para a mesma origem de base_url,
e redirecionamentos nunca sao seguidos.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

from .config import validate_base_url
from .models import AuthError, MoodleError, ServiceUnavailable
from .i18n import tr

MAX_REPLY = 64 * 1024 * 1024
AUTH_CODES = {"invalidtoken", "invalidlogin"}
UNAVAILABLE_CODES = {"enablewsdescription", "servicenotavailable", "sitemaintenance"}
_DEFAULT_PORTS = {"http": 80, "https": 443}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def build_opener(base_url: str) -> urllib.request.OpenerDirector:
    handlers: list = [_NoRedirect()]
    if urlsplit(base_url).hostname in ("127.0.0.1", "localhost"):
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def origin(url: str) -> tuple:
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        return (None, None, None)
    return (parts.scheme.lower(), (parts.hostname or "").lower(),
            port or _DEFAULT_PORTS.get(parts.scheme.lower()))


def _climbs(path: str) -> bool:
    """O caminho tem '.' ou '..' (mesmo codificados), que o servidor resolveria para fora dele?"""
    for _ in range(5):
        if "\\" in path or any(p.split(";", 1)[0] in (".", "..") for p in path.split("/")):
            return True
        decoded = unquote(path)
        if decoded == path:
            return False
        path = decoded
    return True  # codificado vezes demais para ser um nome de verdade


def pluginfile_url(base_url: str, fileurl: str) -> str | None:
    """URL (sem token) do arquivo em webservice/pluginfile.php, ou None se nao for do site."""
    try:
        parts = urlsplit(fileurl)
        if parts.username or parts.password or origin(fileurl) != origin(base_url):
            return None
    except ValueError:
        return None
    base_path = urlsplit(base_url).path
    path = parts.path
    plain = base_path + "/pluginfile.php/"
    ws = base_path + "/webservice/pluginfile.php/"
    if path.startswith(plain):
        path = ws + path[len(plain):]
    # o token vai neste pedido: "../" o levaria a outro programa do mesmo servidor
    if not path.startswith(ws) or _climbs(path):
        return None
    path = quote(path, safe="/%:@!$&'()*+,;=-._~")
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if k not in ("token", "wstoken")])
    base = urlsplit(base_url)
    return urlunsplit((base.scheme, base.netloc, path, query, ""))


def flatten(params: dict) -> list:
    """{'courseids': [1]} -> [('courseids[0]', '1')], no formato REST do Moodle."""
    out: list = []

    def walk(name: str, value: Any) -> None:
        if value is None:
            return
        if isinstance(value, dict):
            for k, v in value.items():
                walk("%s[%s]" % (name, k), v)
        elif isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                walk("%s[%d]" % (name, i), v)
        elif isinstance(value, bool):
            out.append((name, "1" if value else "0"))
        else:
            out.append((name, str(value)))

    for key, val in params.items():
        walk(key, val)
    return out


def error_from(data: dict, secret: str = "") -> MoodleError:
    code = str(data.get("errorcode") or "unknown")
    message = str(data.get("message") or data.get("error") or code)
    if secret:
        code = code.replace(secret, "***")
        message = message.replace(secret, "***")
    if code in AUTH_CODES:
        return AuthError(code, message)
    if code in UNAVAILABLE_CODES:
        return ServiceUnavailable(code, message)
    return MoodleError(code, message)


def post_json(opener, url: str, fields: list, timeout: float, secret: str = "") -> Any:
    request = urllib.request.Request(
        url, data=urlencode(fields).encode("ascii"), method="POST",
        headers={"User-Agent": "moodle-sync", "Accept": "application/json"})
    status = 200
    try:
        with opener.open(request, timeout=timeout) as resp:
            body = resp.read(MAX_REPLY + 1)
            if len(body) > MAX_REPLY:  # S9: resposta sem fim nao enche a memoria
                raise ServiceUnavailable("invalidresponse", tr('resposta grande demais do servidor', 'server reply too large'))
    except urllib.error.HTTPError as exc:
        status = exc.code
        try:
            body = exc.read()
        except (OSError, http.client.HTTPException):
            body = b""
        finally:
            exc.close()
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        reason = str(getattr(exc, "reason", exc))
        if secret:
            reason = reason.replace(secret, "***")
        raise MoodleError("network", tr('falha de rede: %s', 'network failure: %s') % reason) from None
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        if status >= 500:
            raise MoodleError("http%d" % status, tr('erro HTTP %d', 'HTTP error %d') % status) from None
        raise ServiceUnavailable(
            "invalidresponse", tr('resposta nao-JSON do servidor (HTTP %d)', 'server reply is not JSON (HTTP %d)') % status) from None
    if isinstance(data, dict) and ("errorcode" in data or "exception" in data):
        raise error_from(data, secret)
    if status != 200:
        raise MoodleError("http%d" % status, tr('erro HTTP %d', 'HTTP error %d') % status)
    return data


class MoodleClient:
    def __init__(self, base_url: str, token: str, *, timeout: float = 30) -> None:
        self.base_url = validate_base_url(base_url)
        self.token = token
        self.timeout = timeout
        self._opener = build_opener(self.base_url)

    def __repr__(self) -> str:
        return "MoodleClient(%r)" % self.base_url

    def call(self, function: str, **params: Any) -> Any:
        fields = [("wstoken", self.token), ("wsfunction", function),
                  ("moodlewsrestformat", "json"),
                  ("moodlewssettingfilter", "true")] + flatten(params)
        return post_json(self._opener, self.base_url + "/webservice/rest/server.php",
                         fields, self.timeout, self.token)

    def site_info(self) -> dict:
        return self.call("core_webservice_get_site_info")

    def courses(self, userid: int) -> list[dict]:
        return self.call("core_enrol_get_users_courses", userid=userid)

    def courses_by_field(self, ids: list | None = None) -> list[dict]:
        if ids is None:
            return self.call("core_course_get_courses_by_field")["courses"]
        return self.call("core_course_get_courses_by_field", field="ids",
                         value=",".join(str(i) for i in ids))["courses"]

    def enrolment_methods(self, course_id: int) -> list[dict]:
        return self.call("core_enrol_get_course_enrolment_methods", courseid=course_id)

    def self_enrol_info(self, instance_id: int) -> dict:
        return self.call("enrol_self_get_instance_info", instanceid=instance_id)

    def guest_open(self, course_id: int) -> bool:
        """True so se a disciplina aceita visitante SEM senha."""
        methods = self.enrolment_methods(course_id)
        guest = next((m for m in methods if m.get("type") == "guest"), None)
        if guest is None:
            return False
        info = self.call("enrol_guest_get_instance_info", instanceid=guest["id"])["instanceinfo"]
        return bool(info.get("status")) and not info.get("passwordrequired")

    def contents(self, course_id: int) -> list[dict]:
        return self.call("core_course_get_contents", courseid=course_id)

    def assignments(self, course_id: int) -> dict[int, list[dict]]:
        """cmid -> anexos do enunciado (get_contents nao os traz)."""
        data = self.call("mod_assign_get_assignments", courseids=[course_id])
        out: dict[int, list[dict]] = {}
        for course in data.get("courses", []):
            for item in course.get("assignments", []):
                out[int(item["cmid"])] = list(item.get("introattachments") or [])
        return out

    def announcements(self, course_id: int) -> list[dict]:
        data = self.call("mod_forum_get_forums_by_courses", courseids=[course_id])
        forums = list(data.values()) if isinstance(data, dict) else data
        out = []
        for forum in forums:
            if forum.get("type") != "news":
                continue
            page = self.call("mod_forum_get_forum_discussions", forumid=forum["id"])
            for post in page.get("discussions", []):
                out.append({
                    "id": int(post.get("discussion") or post["id"]),
                    "subject": str(post.get("name") or post.get("subject") or ""),
                    # 'modified' e do primeiro post; respostas nao o alteram
                    "modified": int(post.get("modified") or post.get("timemodified") or 0),
                })
        return out

    def download(self, fileurl: str, dest: Path, *, max_bytes: int,
                 on_chunk=None) -> tuple[str, int]:
        url = pluginfile_url(self.base_url, fileurl)
        if url is None:
            raise MoodleError("externalhost", tr('arquivo fora do Moodle: nao baixado', 'file is outside Moodle: not downloaded'))
        request = urllib.request.Request(
            url, data=urlencode([("token", self.token)]).encode("ascii"), method="POST",
            headers={"User-Agent": "moodle-sync"})
        digest = hashlib.sha256()
        size = 0
        complete = False
        try:
            with self._opener.open(request, timeout=self.timeout) as resp:
                length = resp.headers.get("Content-Length")
                length = int(length) if length and length.isdigit() else None
                ctype = (resp.headers.get("Content-Type") or "").lower()
                first = b""
                # erros do pluginfile.php chegam como JSON com HTTP 200
                if ctype.startswith("application/json") and not resp.headers.get("Content-Disposition"):
                    first = resp.read(65536)
                    try:
                        data = json.loads(first.decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        data = None
                    if isinstance(data, dict) and "errorcode" in data:
                        raise error_from(data, self.token)
                if length is not None and length > max_bytes:
                    raise MoodleError("toolarge", tr('arquivo maior que o limite', 'file larger than the limit'))
                with open(str(dest), "wb") as out:
                    chunk = first or resp.read(65536)
                    while chunk:
                        size += len(chunk)
                        if size > max_bytes:
                            raise MoodleError("toolarge", tr('arquivo maior que o limite', 'file larger than the limit'))
                        digest.update(chunk)
                        out.write(chunk)
                        if on_chunk:
                            on_chunk(len(chunk))
                        chunk = resp.read(65536)
            if length is not None and size != length:
                raise MoodleError("truncated", "download incompleto (%d de %d bytes)" % (size, length))
            complete = True
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise MoodleError("http%d" % code, tr('erro HTTP %d no download', 'HTTP error %d while downloading') % code) from None
        except (urllib.error.URLError, http.client.HTTPException, ConnectionError, socket.timeout) as exc:
            reason = str(getattr(exc, "reason", exc)).replace(self.token, "***")
            raise MoodleError("network", tr('falha no download: %s', 'download failed: %s') % reason) from None
        finally:
            if not complete and os.path.exists(str(dest)):
                os.unlink(str(dest))
        return digest.hexdigest(), size
