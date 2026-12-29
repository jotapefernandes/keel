"""JSON de core_course_get_contents -> arvore ordenada."""
from __future__ import annotations

import html
import os
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from .api import pluginfile_url
from .i18n import tr


@dataclass
class Node:
    key: str
    kind: str  # root|section|folder|file|link|label
    title: str
    children: list[Node] = field(default_factory=list)
    cmid: int | None = None
    fileurl: str | None = None
    filename: str | None = None
    timemodified: int = 0
    filesize: int = 0
    url: str | None = None
    restricted: bool = False
    disk: str | None = None  # nome no disco, se diferente do nome original
    author: str = ""  # quem enviou o arquivo, segundo o Moodle


_TAG = re.compile(r"<(?:[^>\"']|\"[^\"]*\"|'[^']*')*>")
_TAG_NAME = re.compile(r"</?([a-zA-Z][^\s/>]*)")
_USED = {"a", "video", "audio", "source", "br", "p", "div", "li"}


class _Text(HTMLParser):
    """Recebe uma etiqueta por vez, de _parse."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text: list = []
        self.links: list = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)
        elif tag in ("video", "audio", "source"):
            src = dict(attrs).get("src")
            if src:
                self.links.append(src)
        elif tag in ("br", "p", "div", "li"):
            self.text.append(" ")


def _parse(fragment) -> _Text:
    """Uma so passada: o HTMLParser sozinho leva tempo quadratico com HTML malicioso."""
    parser, source = _Text(), str(fragment or "")
    at, quotes = 0, True
    while True:
        start = source.find("<", at)
        parser.text.append(html.unescape(source[at:] if start < 0 else source[at:start]))
        if start < 0:
            return parser
        if source.startswith("<!--", start):
            end = source.find("-->", start + 4) + 3
            if end < 3:
                return parser
            at = end
            continue
        following = source[start + 1:start + 2]
        if not (following in ("/", "!", "?") or following.isascii() and following.isalpha()):
            parser.text.append("<")
            at = start + 1
            continue
        match = _TAG.match(source, start) if quotes else None
        quotes = match is not None  # aspas sem par: dali em diante vale o primeiro ">"
        end = match.end() if match else source.find(">", start) + 1
        if not end:
            return parser
        name = _TAG_NAME.match(source, start, end)
        if name and source[start + 1] != "/" and name.group(1).lower() in _USED:
            parser.reset()
            parser.feed(source[start:end])
        at = end


def _plain(fragment) -> str:
    return " ".join("".join(_parse(fragment).text).split())


def _name(value) -> str:
    return " ".join(html.unescape(re.sub(r"<[^<>]*>", "", str(value or ""))).split())


def _visible(data: dict) -> bool:
    return data.get("uservisible", True) not in (False, 0)


def _embedded(fragment, base_url: str, owner: str, cmid) -> list:
    """Links <a href> para pluginfile do proprio site dentro de um HTML."""
    out = []
    for href in _parse(fragment).links:
        url = pluginfile_url(base_url, href)
        if url is None:
            continue
        path = urlsplit(url).path.split("/pluginfile.php", 1)[1]
        name = unquote(path.rsplit("/", 1)[-1])
        if not name:
            continue
        out.append(Node("f:%s:%s" % (owner, unquote(path)), "file", name,
                        cmid=cmid, fileurl=url, filename=name))
    return out


def _leaf(content: dict, key: str, title: str, cmid: int, base_url: str) -> Node:
    node = _leaf_node(content, key, title, cmid, base_url)
    node.author = _name(content.get("author"))[:100]
    return node


def _leaf_node(content: dict, key: str, title: str, cmid: int, base_url: str) -> Node:
    fileurl = content.get("fileurl")
    name = content.get("filename") or title
    modified = int(content.get("timemodified") or 0)
    if content.get("type") != "url" and fileurl and pluginfile_url(base_url, fileurl):
        return Node(key, "file", title, cmid=cmid, fileurl=fileurl, filename=name,
                    timemodified=modified, filesize=int(content.get("filesize") or 0))
    return Node(key, "link", title, cmid=cmid, url=fileurl, filename=title + ".webloc",
                timemodified=modified)


def _folder_of(cmid: int, title: str, files: list, base_url: str) -> Node:
    root = Node("m:%d" % cmid, "folder", title, cmid=cmid)
    dirs = {"/": root}
    for content in files:
        path = content.get("filepath") or "/"
        parent, walked = root, "/"
        for part in [p for p in path.split("/") if p]:
            walked += part + "/"
            if walked not in dirs:
                dirs[walked] = Node("m:%d:%s" % (cmid, walked), "folder", part, cmid=cmid)
                parent.children.append(dirs[walked])
            parent = dirs[walked]
        name = content.get("filename") or tr('arquivo', 'file')
        key = "f:%d:%s%s" % (cmid, path, name)
        parent.children.append(_leaf(content, key, name, cmid, base_url))
    return root


def _module(module: dict, base_url: str) -> list:
    cmid = int(module["id"])
    modname = module.get("modname") or ""
    title = _name(module.get("name")) or "%s %d" % (modname, cmid)
    if not _visible(module):
        return [Node("r:%d" % cmid, "folder" if modname in ("folder", "subsection") else "file",
                     title, cmid=cmid, restricted=True)]
    description = module.get("description") or ""
    links = _embedded(description, base_url, str(cmid), cmid)
    if modname == "label":
        text = _plain(description) or title
        return [Node("l:%d" % cmid, "label", text[:200], cmid=cmid)] + links
    contents = [c for c in module.get("contents") or []
                if c.get("fileurl") and c.get("type") in ("file", "url", None)]
    if not contents:
        if modname == "assign" and links:
            return [Node("m:%d" % cmid, "folder", title, links, cmid=cmid)]
        return links
    if modname == "url":
        return [_leaf(contents[0], "f:%d:main" % cmid, title, cmid, base_url)] + links
    if modname == "resource":
        # o primeiro e o principal; extras ficam ao lado, sem trocar a chave dele
        extras = []
        for content in contents[1:]:
            name = content.get("filename") or tr('arquivo', 'file')
            key = "f:%d:%s%s" % (cmid, content.get("filepath") or "/", name)
            extras.append(_leaf(content, key, name, cmid, base_url))
        main = _leaf(contents[0], "f:%d:main" % cmid, title, cmid, base_url)
        if main.kind == "file":  # nome do arquivo = titulo que aparece no Moodle
            ext = os.path.splitext(main.filename)[1]
            main.disk = title if title.lower().endswith(ext.lower()) else title + ext
        return [main] + extras + links
    if modname == "page" and len(contents) == 1:
        node = _leaf(contents[0], "f:%d:/index.html" % cmid, title, cmid, base_url)
        if node.kind == "file":
            node.filename = title + ".html"
        return [node] + links
    folder = _folder_of(cmid, title, contents, base_url)
    if modname == "assign":
        folder.children.extend(links)
        return [folder]
    return [folder] + links


def build(contents: list[dict], base_url: str) -> Node:
    delegated = {}
    for section in contents:
        if section.get("component") == "mod_subsection" and section.get("itemid") is not None:
            delegated[int(section["itemid"])] = section
    used: set = set()
    seen: set = set()

    def unique(nodes: list) -> list:
        out = []
        for node in nodes:
            if node.key not in seen:
                seen.add(node.key)
                out.append(node)
        return out

    def section_node(section: dict) -> Node:
        sid = int(section["id"])
        used.add(sid)
        title = tr('Outros', 'Other') if sid == -1 else (
            _name(section.get("name")) or tr('Secao %s', 'Section %s') % section.get("section", sid))
        node = Node("s:%d" % sid, "section", title, restricted=not _visible(section))
        seen.add(node.key)
        node.children.extend(unique(_embedded(section.get("summary"), base_url, "s%d" % sid, None)))
        for module in section.get("modules") or []:
            if module.get("modname") == "subsection":
                sub = delegated.get(int(module.get("instance") or -1))
                if sub is not None and int(sub["id"]) not in used:
                    child = section_node(sub)
                    child.cmid = int(module["id"])
                    child.restricted = child.restricted or not _visible(module)
                    node.children.append(child)
                    continue
            node.children.extend(unique(_module(module, base_url)))
        return node

    root = Node("", "root", "")
    # "itemid == instance": mod/subsection/lib.php (create_delegated / update_instance)
    referenced = {
        int(m.get("instance") or -1)
        for s in contents for m in s.get("modules") or [] if m.get("modname") == "subsection"}
    for section in contents:
        if section.get("component") == "mod_subsection" and int(section.get("itemid") or -1) in referenced:
            continue
        root.children.append(section_node(section))
    for section in delegated.values():  # seguranca: nenhuma subsecao se perde
        if int(section["id"]) not in used:
            root.children.append(section_node(section))
    return root
