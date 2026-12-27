"""HTML templates, destinations and link checks shared by planning and delivery."""
import hashlib
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ASSETS = Path(__file__).resolve().parent.parent / 'assets'
# key -> template, generating stage, default filename
REPORTS = {
    'ui': ('ui_report_template.html', 'report-ui', 'report-ui.html'),
    'functional': ('functional_report_template.html', 'functional-eval', 'report-functional.html'),
    'codeQuality': ('code_quality_report_template.html', 'report-code-quality', 'report-code-quality.html'),
    'summary': ('dashboard_template.html', 'report-summary', 'report.html'),
}
SLOT = re.compile(r'__[A-Z][A-Z0-9_]*?__')


def paths(run):
    """Resolve all report links relative to the same directory, regardless of build order."""
    art = Path(run['outputRoot']).absolute().parent
    names = run.get('reports') or {}
    if not isinstance(names, dict):
        raise ValueError('run.reports 须为对象')
    result = {}
    for key, (_, _, default) in REPORTS.items():
        name = names.get(key) or default
        if not isinstance(name, str) or not name.endswith('.html') or any(c in name for c in '?#\n\r'):
            raise ValueError('run.reports.%s 须为 HTML 文件路径' % key)
        result[key] = os.path.abspath(art / name)
    if len({os.path.realpath(p) for p in result.values()}) != len(result):
        raise ValueError('run.reports 的各报告路径不能重复')
    return result


def template_plan(run, keys):
    dest = paths(run)
    return {key: {'template': 'assets/' + REPORTS[key][0], 'stage': REPORTS[key][1],
                  'path': dest[key]} for key in keys}


class Links(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.targets = set()
        self.cross = False
        self.directory = path.parent

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'xlinks' in (attrs.get('class') or '').split():
            self.cross = True
        if tag == 'a':
            url = urlsplit(attrs.get('href') or '')
            if not url.scheme and not url.netloc and url.path.endswith('.html'):
                self.targets.add((self.directory / unquote(url.path)).resolve())


def inspect_report(key, path):
    """Validate the actual template structure, not just the filename or a marker."""
    template = (ASSETS / REPORTS[key][0]).read_text(encoding='utf-8')
    body = path.read_text(encoding='utf-8')
    if SLOT.search(body):
        raise ValueError('存在未填充的模板占位符')
    pos = 0
    for literal in SLOT.split(template):
        pos = body.find(literal, pos)
        if pos < 0:
            raise ValueError('内容与 %s 不匹配' % REPORTS[key][0])
        pos += len(literal)
    links = Links(path)
    links.feed(body)
    links.close()
    return links


def verify(plan, run):
    """Check real destinations. Older standalone generators may have used outputRoot."""
    files = {}
    for key, spec in plan['templates'].items():
        path = Path(spec['path'])
        if not path.is_file() and not (run.get('reports') or {}).get(key):
            path = Path(run['outputRoot']) / path.name
        files[key] = path.resolve()
    errors = []
    for key, path in files.items():
        try:
            links = inspect_report(key, path)
        except (OSError, ValueError) as exc:
            errors.append('%s · %s' % (path.name, exc))
            continue
        missing = set(files.values()) - {path} - links.targets
        if missing:
            errors.append('%s 缺互链 %s' % (path.name, '、'.join(sorted(p.name for p in missing))))
        if len(files) == 1 and (links.cross or links.targets.intersection(
                Path(p).resolve() for p in paths(run).values())):
            errors.append('%s 单项评估仍含跨报告入口' % path.name)
    return errors


def render(plan):
    """Run only the selected local generators. Never replay capture or performance stages."""
    stages = {stage['name']: stage for stage in plan['stages']}
    results = {}
    for key, spec in plan['templates'].items():
        path = Path(spec['path'])
        template = ASSETS / REPORTS[key][0]
        record = results[key] = dict(spec, status='BLOCKED')
        try:
            record['templateSha256'] = hashlib.sha256(template.read_bytes()).hexdigest()
            path.parent.mkdir(parents=True, exist_ok=True)
            cmd = stages[spec['stage']]['cmd']
            proc = subprocess.run([sys.executable, *cmd[1:]], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, errors='replace')
            if proc.returncode:
                raise ValueError(proc.stdout.strip()[-1500:] or '生成器退出码 %s' % proc.returncode)
            inspect_report(key, path)
            record.update(status='GENERATED', sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        except (OSError, ValueError) as exc:
            record['error'] = str(exc)
            break
    return results
