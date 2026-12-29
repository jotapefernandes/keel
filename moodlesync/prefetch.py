"""Baixa em paralelo os proximos arquivos, para uma pasta de espera.

A sincronizacao continua decidindo tudo em ordem (numeros, versoes, banco);
aqui so se adianta a transferencia pela rede.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .models import MoodleError

WORKERS = 16
RETRY = {"http429", "http502", "http503", "http504", "network", "truncated"}
STAGING = ".ms-espera"


def pending(root_node, records: dict, limit: int) -> list:
    """Arquivos que a sincronizacao vai precisar baixar, em ordem."""
    out: list = []

    def walk(node) -> None:
        for child in node.children:
            if child.kind == "file" and not child.restricted and child.filesize <= limit:
                record = records.get(child.key)
                if (record is None or not record["relpath"]
                        or record["timemodified"] != child.timemodified
                        or record["filesize"] != child.filesize):
                    out.append(child)
            walk(child)

    walk(root_node)
    return out


class Gate:
    """Limita downloads simultaneos; o limite cai se o servidor reclamar."""

    def __init__(self, limit: int) -> None:
        self.limit, self.active = limit, 0
        self.cond = threading.Condition()

    def __enter__(self):
        with self.cond:
            while self.active >= self.limit:
                self.cond.wait()
            self.active += 1

    def __exit__(self, *exc):
        with self.cond:
            self.active -= 1
            self.cond.notify_all()

    def slow_down(self) -> None:
        with self.cond:
            self.limit = max(2, self.limit // 2)


def _key(node):
    """Nome estavel na area de espera; None se o Moodle nao diz a versao do arquivo."""
    size, stamp = getattr(node, "filesize", 0), getattr(node, "timemodified", 0)
    if not size or not stamp:
        return None
    text = "%s|%s|%s" % (node.fileurl, stamp, size)
    return ".ms-" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:32] + ".ok"


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Prefetcher:
    """Uma fila unica para todas as disciplinas.

    O que chega inteiro fica na area de espera ate a sincronizacao terminar:
    se ela for cancelada, a proxima reaproveita.
    """

    def __init__(self, client, root: Path, nodes: list, limit: int, arrived=None) -> None:
        self.client, self.limit, self.arrived = client, limit, arrived
        self.folder = root / STAGING
        for leftover in self.folder.glob(".ms-*.part"):
            leftover.unlink()  # pedacos de uma execucao interrompida
        self.gate = Gate(WORKERS)
        self.pool = ThreadPoolExecutor(max_workers=WORKERS) if nodes else None
        self.futures = {id(n): self.pool.submit(self._staged, n) for n in nodes}

    def _count(self, size: int, fresh: bool = True) -> None:
        if self.arrived and size:
            self.arrived(size, fresh)

    def _fetch(self, node, dest: Path):
        for attempt in (1, 2, 3):
            seen = [0]

            def chunk(size: int) -> None:
                seen[0] += size
                self._count(size)

            try:
                with self.gate:
                    return self.client.download(node.fileurl, dest, max_bytes=self.limit, on_chunk=chunk)
            except MoodleError as exc:
                self._count(-seen[0])
                if exc.code not in RETRY or attempt == 3:
                    raise
                self.gate.slow_down()
                time.sleep(attempt)

    def _staged(self, node):
        self.folder.mkdir(parents=True, exist_ok=True)
        key = _key(node)
        if key:
            ready = self.folder / key
            if ready.is_file() and ready.stat().st_size == node.filesize:
                self._count(node.filesize, False)
                return str(ready), _sha(ready), node.filesize
        fd, name = tempfile.mkstemp(prefix=".ms-", suffix=".part", dir=str(self.folder))
        os.close(fd)
        try:
            sha, size = self._fetch(node, Path(name))
        except BaseException:
            os.unlink(name)
            raise
        if key and size == node.filesize:
            os.replace(name, str(self.folder / key))
            name = str(self.folder / key)
        return name, sha, size

    def get(self, node, dest: Path):
        """Coloca o arquivo em dest e devolve (sha256, tamanho). Erros sobem como no download."""
        future = self.futures.pop(id(node), None)
        if future is None:
            return self._fetch(node, dest)
        name, sha, size = future.result()
        if not os.path.exists(name):  # o mesmo arquivo aparece em dois lugares
            return self._fetch(node, dest)
        os.chmod(name, 0o644)
        os.replace(name, str(dest))
        return sha, size

    def close(self, finished: bool = True) -> None:
        if self.pool:
            for future in self.futures.values():
                future.cancel()
            self.pool.shutdown(wait=True)
        if finished:
            shutil.rmtree(str(self.folder), ignore_errors=True)
