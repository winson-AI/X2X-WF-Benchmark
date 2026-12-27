"""只读扫描页面控制器与资源，递归核对入口引用和监听事件。"""
from collections import Counter, defaultdict
import os
from pathlib import Path
import re
from xml.parsers import expat


_EVENTS = {
    "setOnClickListener": "click", "setOnLongClickListener": "longClick",
    "setOnItemClickListener": "itemClick", "setOnItemLongClickListener": "itemLongClick",
    "setOnMenuItemClickListener": "select", "setOnRefreshListener": "refresh",
    "setOnCheckedChangeListener": "change", "addTextChangedListener": "input",
    "setOnTouchListener": "touch", "setOnEditorActionListener": "submit",
    "setOnDismissListener": "dismiss", "setOnCancelListener": "cancel",
}
_CALLBACKS = {"onClick": "click", "onLongClick": "longClick", "onValueChange": "input",
              "onCheckedChange": "change", "onDismissRequest": "dismiss"}
_CLUES = {
    "lifecycle": r"\b(?:onCreate|onResume|onPause|onDestroy|onStart|onStop|LaunchedEffect|DisposableEffect)\b",
    "navigation": r"\b(?:navigate|popBackStack|startActivity|startActivityForResult|finish)\b",
    "network": r"@(?:GET|POST|PUT|PATCH|DELETE)\b|\b(?:newCall|enqueue|HttpURLConnection)\b",
    "storage": r"\b(?:getSharedPreferences|SharedPreferences|DataStore|putString|getWritableDatabase)\b",
    "effect": r"\b(?:sendBroadcast|postDelayed|logEvent|trackEvent|requestPermissions)\b",
}
_SKIP = re.compile(r'//[^\n]*|/\*.*?\*/|""".*?"""|"(?:\\.|[^"\\])*"|'
                   r"'(?:\\.|[^'\\])*'", re.S)
_LISTENER = re.compile(r"\b(?:(?P<receiver>\w+)\s*\??\.\s*)?(?P<symbol>" +
                       "|".join(_EVENTS) + r")\s*(?:\(\s*(?!null\s*\))|\{)")
_CALLBACK = re.compile(r"\b(" + "|".join(_CALLBACKS) + r")\s*=\s*(?![=])")


class Scanner:
    def __init__(self, root):
        self.paths = defaultdict(list)
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in
                       {"build", "dist", "vendor", "node_modules"}]
            folder = Path(folder)
            for file in files:
                path = folder / file
                if path.suffix == ".xml" and folder.parent.name == "res":
                    key = folder.name.partition("-")[0], path.stem
                elif path.suffix in (".java", ".kt"):
                    key = "class", path.stem
                else:
                    continue
                self.paths[key].append(path.relative_to(root).as_posix())

    def _xml(self, name, data):
        parser = expat.ParserCreate(namespace_separator="|")
        rows, links = [], []
        counts = Counter()
        ns = "http://schemas.android.com/apk/res/android|"
        tools = "http://schemas.android.com/tools|"

        def element(tag, attrs):
            line = parser.CurrentLineNumber
            counts[tag] += 1
            receiver = attrs.get(ns + "id", "").split("/")[-1] or f"{tag}[{counts[tag]}]"
            handler = attrs.get(ns + "onClick")
            menu = tag == "item" and Path(name).parent.name.partition("-")[0] == "menu"
            if handler or menu:
                rows.append(dict(kind="interaction", line=line, symbol=handler or tag, receiver=receiver,
                                 action="select" if menu else "click"))
            for key, value in attrs.items():
                if key.startswith(tools):
                    continue
                match = re.fullmatch(r"@(layout|menu|navigation)/(\w+)", value)
                if match:
                    links.append((line, value, self.paths[match.groups()]))

        parser.StartElementHandler = element
        if re.search(r"<!DOCTYPE\b", data, re.I):
            raise ValueError("unsafe XML declaration: " + name)
        try:
            parser.Parse(data, True)
        except expat.ExpatError as exc:
            raise ValueError(f"invalid XML: {name}: {exc}") from exc
        return rows, links

    def scan(self, name, data):
        if Path(name).suffix == ".xml":
            return self._xml(name, data)
        if Path(name).suffix not in (".java", ".kt"):
            raise ValueError("unsupported mobile source: " + name)
        rows, links = [], []
        code = _SKIP.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), data)

        def line(match, group=0):
            return code.count("\n", 0, match.start(group)) + 1

        for m in _LISTENER.finditer(code):
            symbol = m["symbol"]
            rows.append(dict(kind="interaction", line=line(m, "symbol"), symbol=symbol,
                             receiver=m["receiver"] or "this", action=_EVENTS[symbol]))
        for m in _CALLBACK.finditer(code):
            rows.append(dict(kind="interaction", line=line(m), symbol=m[1], receiver=m[1],
                             action=_CALLBACKS[m[1]]))
        for kind, pattern in _CLUES.items():
            for m in re.finditer(pattern, code):
                rows.append(dict(kind=kind, line=line(m), symbol=m[0]))
        for m in re.finditer(r"(?<!android\.)\bR\.(layout|menu|navigation)\.(\w+)", code):
            links.append((line(m), m[0], self.paths[m.groups()]))
        for m in re.finditer(r"\b([A-Z]\w*)Binding\b", code):
            layout = re.sub(r"(?<!^)(?=[A-Z])", "_", m[1]).lower()
            paths = self.paths["layout", layout]
            if paths:
                links.append((line(m), m[0], paths))
        for m in re.finditer(r"\b([A-Z]\w+)\s*\(", code):
            for path in self.paths.get(("class", m[1]), []):
                if path != name:
                    links.append((line(m), m[1], [path]))
        return rows, links
