"""Shared source extensions and file:line syntax for identity and extraction."""
import re

CODE_EXTS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.html', '.css',
             '.json', '.ets', '.vue', '.xml', '.arkts', '.java', '.kt', '.kts')
_FILE = r'([\w./@\\-]+?(?:' + '|'.join(map(re.escape, CODE_EXTS)) + r'))(?!\w)'
ANCHOR_RE = re.compile(_FILE)
_RANGE = r'L?(\d+)(?:\s*-\s*L?\d+)?'
LOC_RE = re.compile(_FILE + r':\s*' + _RANGE + r'(?=[)），;；:：,，\s｜|/、。`]|$)')
_MORE = re.compile(r'[,，]\s*' + _RANGE + r'(?![\w./])')


def extract_locs(text):
    """Each comma-separated location contributes its first line, including ranges."""
    out = []
    for match in LOC_RE.finditer(text or ''):
        path, first = match.groups()
        out.append((path, int(first)))
        pos = match.end()
        while extra := _MORE.match(text, pos):
            out.append((path, int(extra.group(1))))
            pos = extra.end()
    return out
