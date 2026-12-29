"""Moodle falso em 127.0.0.1 para testes (token.php, server.php, pluginfile.php).

Baseado no codigo do Moodle 4.5; ainda nao conferido contra o site real.
"""
from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, quote, unquote, urlsplit

COURSE_ID = 101


def _listed(params: dict, name: str) -> list:
    pattern = re.compile(r"^%s\[\d+\]$" % name)
    return [int(v) for k, v in params.items() if pattern.match(k)]


class FakeMoodle:
    def __init__(self) -> None:
        self.token = "faketoken0123456789abcdef"
        self.password_login = ("student", "fake-password")
        self.fail: str | None = None
        self.fail_courses: set = set()  # core_course_get_contents falha para estes
        self.requests: list = []  # (metodo, caminho, params)
        self.courses: list = []
        self.contents: dict = {}
        self.announcements: dict = {}
        self.assignments: dict = {}  # course_id -> [{"cmid", "introattachments": [...]}]
        self.files: dict = {}  # caminho do pluginfile -> bytes
        self._revision = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                fake._handle(self)

            def do_POST(self):
                fake._handle(self)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.base_url = "http://127.0.0.1:%d" % self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever,
                                        kwargs={"poll_interval": 0.05}, daemon=True)
        self._thread.start()
        self._default_course()

    def __enter__(self) -> FakeMoodle:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    # -- montagem ---------------------------------------------------------

    def add_section(self, course_id: int, section_id: int, name: str, **extra) -> dict:
        section = dict({"id": section_id, "name": name, "section": len(self.contents[course_id]),
                        "summary": "", "uservisible": True, "component": None,
                        "itemid": None, "modules": []}, **extra)
        self.contents[course_id].append(section)
        return section

    def section(self, course_id: int, section_id: int) -> dict:
        return next(s for s in self.contents[course_id] if s["id"] == section_id)

    def module(self, course_id: int, cmid: int) -> dict | None:
        return next((m for s in self.contents[course_id] for m in s["modules"] if m["id"] == cmid), None)

    def add_module(self, course_id: int, section_id: int, cmid: int, modname: str, name: str,
                   *, index: int | None = None, **extra) -> dict:
        module = dict({"id": cmid, "instance": cmid, "modname": modname, "name": name,
                       "uservisible": True}, **extra)
        modules = self.section(course_id, section_id)["modules"]
        modules.insert(len(modules) if index is None else index, module)
        return module

    def file_entry(self, cmid: int, filename: str, data: bytes, *, component: str = "mod_resource",
                   filepath: str = "/", timemodified: int = 1) -> dict:
        """Registra os bytes e devolve a entrada de 'contents'."""
        self._revision += 1
        path = "/webservice/pluginfile.php/%d/%s/content/%d%s%s" % (
            cmid, component, self._revision, filepath, filename)
        self.files[path] = data
        return {"type": "file", "filename": filename, "filepath": filepath, "filesize": len(data),
                "fileurl": self.base_url + quote(path) + "?forcedownload=1",
                "timemodified": timemodified}

    def add_file(self, course_id: int, section_id: int, cmid: int, filename: str, data: bytes, *,
                 index: int | None = None, timemodified: int = 1) -> None:
        """Cria o modulo (resource) ou grava nova versao do arquivo dentro dele."""
        module = self.module(course_id, cmid)
        if module is None:
            module = self.add_module(course_id, section_id, cmid, "resource",
                                     filename.rsplit(".", 1)[0], index=index, contents=[])
        component = "mod_%s" % module["modname"]
        entry = self.file_entry(cmid, filename, data, component=component, timemodified=timemodified)
        contents = module.setdefault("contents", [])
        for i, old in enumerate(contents):
            if old.get("filename") == filename:
                contents[i] = entry
                return
        contents.append(entry)

    def _default_course(self) -> None:
        """O curso dos prints: abas como secoes, uma subsecao no fim da lista."""
        c = COURSE_ID
        self.courses.append({"id": c, "shortname": "X-101",
                             "fullname": "Example Course (X-101)"})
        self.contents[c] = []
        self.announcements[c] = [{"id": 1, "subject": "Welcome", "modified": 1}]
        self.add_section(c, 1, "Généralités")
        self.add_section(c, 2, "Python basics")
        self.add_file(c, 2, 201, "Introduction.pdf", b"%PDF introduction")
        self.add_file(c, 2, 202, "Schedule.pdf", b"%PDF schedule")
        self.add_module(c, 2, 203, "subsection", "Expressions and variables", instance=7)
        self.add_section(c, 3, "Algorithms")
        self.add_module(c, 3, 301, "folder", "Exercises", contents=[
            self.file_entry(301, "ex1.py", b"print(1)\n", component="mod_folder"),
            self.file_entry(301, "sol1.py", b"print(2)\n", component="mod_folder",
                            filepath="/solutions/")])
        self.add_module(c, 3, 302, "url", "Python docs", contents=[
            {"type": "url", "filename": "Python docs", "fileurl": "https://docs.python.org/3/",
             "filesize": 0, "timemodified": 1}])
        self.add_module(c, 3, 303, "label", "Week 1", description="<p>Week 1</p>")
        self.add_section(c, 9, "Expressions and variables", component="mod_subsection", itemid=7)
        self.add_file(c, 9, 204, "Expressions.pdf", b"%PDF expressions")
        self.add_file(c, 9, 205, "Variables.pdf", b"%PDF variables")

    # -- servidor ---------------------------------------------------------

    def _handle(self, handler) -> None:
        parts = urlsplit(handler.path)
        params = dict(parse_qsl(parts.query, keep_blank_values=True))
        length = int(handler.headers.get("Content-Length") or 0)
        if length:
            params.update(parse_qsl(handler.rfile.read(length).decode("utf-8"),
                                    keep_blank_values=True))
        self.requests.append((handler.command, parts.path, params))
        if parts.path == "/login/token.php":
            self._json(handler, self._login(params))
        elif parts.path == "/webservice/rest/server.php":
            self._json(handler, self._rest(params))
        elif parts.path.startswith("/webservice/pluginfile.php/"):
            self._file(handler, unquote(parts.path), params)
        else:
            self._send(handler, 404, b"<html>not found</html>", "text/html")

    @staticmethod
    def _error(code: str, message: str = "") -> dict:
        return {"exception": "moodle_exception", "errorcode": code, "message": message or code}

    def _global_error(self) -> dict | None:
        if self.fail == "invalidtoken":
            return self._error("invalidtoken", "Invalid token - token not found")
        if self.fail == "servicedisabled":
            return self._error("enablewsdescription", "Web services must be enabled")
        return None

    def _login(self, params: dict) -> dict:
        error = self._global_error()
        if error:
            return error
        if (params.get("username"), params.get("password")) != self.password_login:
            return {"error": "Invalid login", "errorcode": "invalidlogin"}
        return {"token": self.token, "privatetoken": None}

    def _rest(self, params: dict):
        error = self._global_error()
        if error:
            return error
        if params.get("wstoken") != self.token:
            return self._error("invalidtoken")
        function = params.get("wsfunction")
        if function == "core_webservice_get_site_info":
            return {"userid": 42, "fullname": "Fake Student", "sitename": "Fake Moodle"}
        if function == "core_enrol_get_users_courses":
            return self.courses
        if function == "core_course_get_contents":
            course_id = int(params["courseid"])
            if course_id in self.fail_courses or course_id not in self.contents:
                return self._error("errorcoursecontextnotvalid")
            return self.contents[course_id]
        if function == "mod_forum_get_forums_by_courses":
            return [{"id": i, "course": i, "type": "news"} for i in _listed(params, "courseids")]
        if function == "mod_forum_get_forum_discussions":
            return {"discussions": [
                {"id": p["id"] * 10, "discussion": p["id"], "name": p["subject"],
                 "modified": p["modified"]}
                for p in self.announcements.get(int(params["forumid"]), [])], "warnings": []}
        if function == "mod_assign_get_assignments":
            return {"courses": [{"id": i, "assignments": self.assignments.get(i, [])}
                                for i in _listed(params, "courseids")]}
        return self._error("accessexception")

    def _file(self, handler, path: str, params: dict) -> None:
        error = self._global_error()
        if error is None and params.get("token") != self.token:
            error = self._error("invalidtoken")
        if error:
            return self._json(handler, error)
        data = self.files.get(path)
        if data is None:
            return self._send(handler, 404, b"not found", "text/plain")
        if self.fail == "download500":
            return self._send(handler, 500, b"boom", "text/plain")
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("Content-Disposition", "attachment")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        if self.fail == "truncated":
            data = data[:len(data) // 2]
            handler.close_connection = True
        handler.wfile.write(data)

    def _json(self, handler, payload) -> None:
        self._send(handler, 200, json.dumps(payload).encode("utf-8"), "application/json")

    @staticmethod
    def _send(handler, status: int, body: bytes, ctype: str) -> None:
        handler.send_response(status)
        handler.send_header("Content-Type", ctype)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
