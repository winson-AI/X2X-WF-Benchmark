"""测试时在独立目录中组装项目。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples/adapters"))
from prepare import prepare
