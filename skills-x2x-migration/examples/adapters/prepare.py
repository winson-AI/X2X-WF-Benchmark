"""将参考适配器和测试输入组合为独立的可运行项目。"""
import argparse
from pathlib import Path
import shutil


def prepare(name, destination):
    if name not in {"price", "counter"}:
        raise ValueError("unknown sample")
    adapters = Path(__file__).resolve().parent
    source = adapters.parents[1] / "tests/fixtures" / name
    shutil.copytree(source, destination)
    for script in (adapters / name).iterdir():
        if script.suffix in {".py", ".js", ".cjs"}:
            shutil.copy2(script, destination / script.name)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=("price", "counter"))
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    print(prepare(args.name, args.destination.resolve()) / "profile.json")
