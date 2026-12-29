"""Leitura e gravacao de config.json no diretorio de estado."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .models import Config
from .i18n import tr


def default_state_dir() -> Path:
    env = os.environ.get("MOODLESYNC_STATE_DIR")
    if env:
        return Path(env).expanduser().absolute()
    return Path.home() / "Library" / "Application Support" / "moodle-sync"


def validate_base_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if any(c.isspace() or ord(c) < 32 or c == "\\" for c in url):  # S8
        raise ValueError(tr('a URL nao pode ter espacos, barras invertidas ou caracteres de controle', 'the URL cannot contain spaces, backslashes or control characters'))
    parts = urlsplit(url)
    host = parts.hostname
    if not host:
        raise ValueError(tr('URL sem servidor: use algo como https://moodle.exemplo.fr', 'URL has no server: use something like https://moodle.example.edu'))
    if parts.username or parts.password or parts.query or parts.fragment or "?" in url or "#" in url:
        raise ValueError(tr('a URL do Moodle nao pode ter usuario, parametros ou ancora', 'the Moodle URL cannot contain a user, parameters or an anchor'))
    if parts.scheme == "http":
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("use https (http so e aceito em 127.0.0.1/localhost)")
    elif parts.scheme != "https":
        raise ValueError(tr('a URL precisa comecar com https://', 'the URL must start with https://'))
    path = parts.path.lower()
    if path.endswith(".php") or path.endswith("/my"):
        raise ValueError(tr('use so o endereco do site, sem %s', 'use only the site address, without %s') % parts.path)
    parts.port  # ValueError se a porta for invalida
    return url


def load(state_dir: Path) -> Config:
    state_dir = Path(state_dir)
    with open(state_dir / "config.json", encoding="utf-8") as fh:
        data = json.load(fh)
    return Config(
        base_url=validate_base_url(data["base_url"]) if data["base_url"] else "",
        root=Path(data["root"]).expanduser(),
        state_dir=state_dir,
        course_ids=tuple(int(i) for i in data.get("course_ids", ())),
        max_file_mb=int(data.get("max_file_mb", 500)),
        service=data.get("service", "moodle_mobile_app"),
        language=data.get("language", "pt"),
        naming=data.get("naming", "title"),
        group=bool(data.get("group", False)),
        extra_ids=tuple(int(i) for i in data.get("extra_ids", ())),
        semesters=tuple((int(i), str(v)) for i, v in data.get("semesters", ())),
        closed=tuple((int(i), bool(v)) for i, v in data.get("closed", ())),
        hidden=tuple(int(i) for i in data.get("hidden", ())),
        term_start=str(data.get("term_start", "")),
        # sem a chave (versao anterior): liga so para quem ja tinha escolhido alguma
        others_enabled=bool(data.get("others_enabled", bool(data.get("extra_ids")))),
    )


def save(cfg: Config) -> None:
    state_dir = Path(cfg.state_dir)
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(state_dir, 0o700)
    data = {
        "base_url": validate_base_url(cfg.base_url) if cfg.base_url else "",
        "root": str(cfg.root),
        "course_ids": list(cfg.course_ids),
        "max_file_mb": cfg.max_file_mb,
        "service": cfg.service,
        "language": cfg.language,
        "naming": cfg.naming,
        "group": cfg.group,
        "extra_ids": list(cfg.extra_ids),
        "semesters": [list(p) for p in cfg.semesters],
        "closed": [list(p) for p in cfg.closed],
        "hidden": list(cfg.hidden),
        "term_start": cfg.term_start,
        "others_enabled": cfg.others_enabled,
    }
    fd, tmp = tempfile.mkstemp(prefix=".config-", dir=str(state_dir))  # 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, str(state_dir / "config.json"))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
