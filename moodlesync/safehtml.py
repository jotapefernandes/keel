"""Paginas .html baixadas abrem do disco no navegador: tira delas o poder de agir.

Scripts, formularios e redirecionamento automatico ficam bloqueados.
Quadro embutido (iframe) so de site de video conhecido: um quadro de tela cheia de outro site
seria uma tela de login falsa, que nenhuma regra desta pagina limita.
"""
from __future__ import annotations

import re
from pathlib import Path

SUFFIXES = (".html", ".htm", ".shtml", ".shtm", ".ehtml")
# o indice so liga o que o navegador nao executa (e as paginas protegidas acima). Lista do que
# pode, nunca do que nao pode: sempre sobra um .xhtm ou .rss que roda script
LINKABLE = frozenset(SUFFIXES + (
    ".pdf", ".txt", ".md", ".csv", ".tsv", ".rtf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
    ".odt", ".odp", ".ods", ".pages", ".key", ".numbers", ".png", ".jpg", ".jpeg", ".gif", ".heic",
    ".webp", ".tif", ".tiff", ".bmp", ".mp3", ".m4a", ".wav", ".mp4", ".mov", ".m4v", ".srt", ".vtt",
    ".epub", ".ipynb", ".py", ".java", ".c", ".h", ".cpp", ".m", ".r", ".sql", ".tex", ".log", ".json",
    ".zip", ".gz", ".tar", ".7z", ".rar", ".webloc"))
# tipos que o navegador executa no duplo clique e que nao da para proteger por dentro:
# ganham .txt no fim, e passam a abrir como texto
ACTIVE = (".svg", ".svgz", ".xhtml", ".xht", ".xhtm", ".mht", ".mhtml", ".webarchive")


def inert(name: str) -> str:
    return name + ".txt" if name.lower().endswith(ACTIVE) else name


POLICY = (b'<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
          b'frame-src https://www.youtube.com https://www.youtube-nocookie.com https://player.vimeo.com '
          b'https://www.dailymotion.com; img-src https: data: file:; media-src https: data: file:; '
          b'style-src \'unsafe-inline\' https: file:; font-src https: data:; '
          b'form-action \'none\'; base-uri \'none\'" />\n')
# so os espacos do HTML: com outro caractere antes, o navegador abriria o corpo e ignoraria a regra
_DOCTYPE = re.compile(rb"[\t\n\f\r ]*<!doctype[^>]*>", re.I)
# nomes de atributo nao aceitam entidades, entao trocar o nome desliga qualquer <meta refresh>
# sem interpretar o HTML; so o content-type (acentos de paginas antigas) continua valendo
_EQUIV = re.compile(rb"http-equiv(?=[\t\n\f\r ]*=)"
                    rb"(?![\t\n\f\r ]*=[\t\n\f\r ]*([\"']?)content-type\1[\t\n\f\r />])", re.I)


def protect(data: bytes) -> bytes:
    """Devolve a pagina protegida; chamar de novo nao muda nada."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # UTF-16: passa a UTF-8 para a regra valer
        data = data.decode("utf-16", "replace").encode("utf-8-sig")
    bom = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
    body = data[len(bom):]
    doctype = _DOCTYPE.match(body)
    at = doctype.end() if doctype and doctype.end() < 1024 else 0
    rest = body[at:]
    # so conta como protegida se a regra estiver exatamente aqui (e nao num comentario)
    if rest.startswith(POLICY):
        rest = rest[len(POLICY):]
    # ESC: em ISO-2022-JP some na leitura e esconderia "http-<ESC>(Bequiv"
    rest = _EQUIV.sub(b"data-equiv", rest.replace(b"\x1b", b" "))
    return bom + body[:at] + POLICY + rest


def protect_file(path: Path) -> bool:
    """Reescreve no mesmo arquivo (mantem quarentena e etiquetas do Finder)."""
    if path.suffix.lower() not in SUFFIXES or path.is_symlink() or not path.is_file():
        return False
    data = path.read_bytes()
    safe = protect(data)
    if safe == data:
        return False
    path.write_bytes(safe)
    return True
