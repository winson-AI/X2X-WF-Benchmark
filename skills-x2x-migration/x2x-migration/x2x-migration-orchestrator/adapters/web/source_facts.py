"""从静态标签和显式事件注册提取待核实行为。"""
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
import posixpath
import re
from urllib.parse import urlsplit


_SKIP = re.compile(r"""//[^\n]*|/\*.*?\*/|'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|\x60(?:\\.|[^\x60\\])*\x60""", re.S)
_LISTENER = re.compile(
    r"""(?:getElementById\(\s*['"](?P<id>[^'"]+)['"]\s*\)|(?P<name>[\w$]+))\s*\.\s*"""
    r"""(?P<symbol>addEventListener)\s*\(\s*['"](?P<event>[\w:-]+)['"]"""
)
_CLUES = {
    "network": r"\b(?:fetch|XMLHttpRequest|WebSocket)\b",
    "storage": r"\b(?:localStorage|sessionStorage|indexedDB)\b",
    "navigation": r"\b(?:pushState|replaceState|location\.(?:assign|replace))\b",
    "effect": r"\b(?:dispatchEvent|postMessage|sendBeacon|setTimeout)\b",
}


def _script(data, offset, rows):
    clean = _SKIP.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), data)
    for m in _LISTENER.finditer(data):
        if clean[m.start("symbol")] == " ":
            continue
        rows.append(dict(kind="interaction", line=offset + data.count("\n", 0, m.start("symbol")),
                         symbol=m["symbol"], action=m["event"], receiver=m["id"] or m["name"]))
    for kind, pattern in _CLUES.items():
        for m in re.finditer(pattern, clean):
            rows.append(dict(kind=kind, line=offset + clean.count("\n", 0, m.start()), symbol=m[0]))


class _Page(HTMLParser):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.rows, self.links = [], []
        self.counts = Counter()
        self.script = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.counts[tag] += 1
        receiver = attributes.get("id") or attributes.get("name") or f"{tag}[{self.counts[tag]}]"
        line = self.getpos()[0]
        raw = self.get_starttag_text()
        for key, value in attrs:
            if value and re.fullmatch(r"on[a-z]+", key):
                match = re.search(r"\s(" + key + r")\s*=", raw, re.I)
                if match:
                    self.rows.append(dict(kind="interaction", receiver=receiver, action=key[2:],
                                          symbol=match[1], line=line + raw.count("\n", 0, match.start(1))))
        if tag == "script":
            src = attributes.get("src")
            self.script = not src and attributes.get("type") in (None, "module", "text/javascript",
                                                                "application/javascript")
            if src:
                url = urlsplit(src)
                if not (url.netloc or url.scheme) and url.path:
                    target = posixpath.join(posixpath.dirname(self.name), url.path)
                    self.links.append((line, src, [posixpath.normpath(target).lstrip("/")]))

    def handle_data(self, data):
        if self.script:
            _script(data, self.getpos()[0], self.rows)

    def handle_endtag(self, tag):
        if tag == "script":
            self.script = False


class Scanner:
    def __init__(self, root):
        pass

    def scan(self, name, data):
        suffix = Path(name).suffix.lower()
        if suffix in (".html", ".htm"):
            page = _Page(name)
            page.feed(data)
            page.close()
            return page.rows, page.links
        if suffix not in (".js", ".mjs", ".cjs", ".ts"):
            raise ValueError("unsupported web source: " + name)
        rows = []
        _script(data, 1, rows)
        return rows, []
