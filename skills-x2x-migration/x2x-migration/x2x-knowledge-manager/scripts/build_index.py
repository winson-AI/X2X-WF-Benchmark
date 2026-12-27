"""知识索引摘要刷新工具。

For maintainers only. Refresh after reviewing article changes."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "knowledge"


def main():
    index = ROOT / "index.json"
    files = {}
    for file in sorted(ROOT.rglob("*")):
        if file.is_symlink():
            raise ValueError("unexpected symlink: " + str(file))
        if file.is_file() and file != index and file.suffix in {".md",".json"}:
            files[file.relative_to(ROOT).as_posix()] = hashlib.sha256(file.read_bytes()).hexdigest()
    data = dict(schema="knowledge", skill="x2x-knowledge-manager", files=files)
    index.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
