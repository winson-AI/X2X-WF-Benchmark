"""Stage the actual independent evaluator alongside detached migration skills."""
import os
from pathlib import Path
import shutil


def install_evaluator(root):
    package = Path(__file__).resolve().parents[1]
    if "EVAL_SCRIPTS" in os.environ:
        src = Path(os.environ["EVAL_SCRIPTS"]).resolve().parent
    else:
        src = next(p for p in (package / "node_modules/@winson_ai/x2x-eval/x2x-eval",
                               package.parent / "skills-x2x-eval/x2x-eval",
                               package.parent / "x2x-eval/x2x-eval") if p.is_dir())
    shutil.copytree(src, root / "x2x-eval", ignore=shutil.ignore_patterns("__pycache__", ".DS_Store"))
