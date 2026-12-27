"""Run a declared probe in a disposable copy of the selected project files."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import governance as gov
from governance import require


def pins(command, base):
    require(isinstance(command, list) and command and all(isinstance(a, str) and a.strip() for a in command),
            "invalid project probe command")
    files = {a[7:]: gov.sha(gov.local(base, a[7:])) for a in command if a.startswith("{base}/")}
    require(files, "use a pinned project probe under {base}/")
    return files


def execute(check, tree, names, base, request, *, expected=None):
    for name, stamp in check["pins"].items():
        require(gov.sha(gov.local(base, name)) == stamp, "project probe changed")

    def resolve(arg):
        if arg == "{python}":
            return sys.executable
        return str(gov.local(base, arg[7:])) if arg.startswith("{base}/") else arg

    cmd = [resolve(a) for a in check["command"]]
    with TemporaryDirectory() as tmp:
        for name in sorted(names):
            src = gov.local(tree, name)
            if expected is not None:
                require(src.is_file(), "missing probe input: " + name)
            if src.is_file():
                dst = Path(tmp) / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                if expected is not None:
                    require(gov.sha(dst) == expected[name], "probe inventory changed: " + name)
        try:
            proc = subprocess.run(cmd, input=json.dumps(request).encode(),
                                  cwd=tmp, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError("project probe timed out: " + check["id"]) from exc
    return proc
