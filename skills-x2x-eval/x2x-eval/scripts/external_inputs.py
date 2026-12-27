"""Resolve trusted evaluation tools from explicit inputs only (Python 3.9+)."""
import importlib.util
import json
from pathlib import Path


STAGES = {
    'offline': (),
    'identity': ('replayBundle',),
    'freeze': ('sourceRequestRecord', 'replayBundle'),
    'capture': ('captureProducer',),
    'adapters': ('adapterFiles',),
}


class InputError(ValueError):
    """An input is absent, invalid or incompatible with its consumer."""


def read_config(path):
    if not path:
        return {}
    try:
        with open(path, encoding='utf-8') as f:
            cfg = json.load(f)
    except (OSError, ValueError) as exc:
        raise InputError(f'无法读取 --config {path}: {exc}') from exc
    if not isinstance(cfg, dict):
        raise InputError('--config 必须为 JSON 对象')
    if not isinstance(cfg.get('externalInputs', {}), dict):
        raise InputError('externalInputs 必须为 JSON 对象')
    return cfg


def resolve(cfg, config_path, key, override=None):
    """CLI paths are cwd-relative. Config paths are relative to the config file."""
    field = 'externalInputs.' + key
    base = Path.cwd()
    value = override
    if value is None:
        inputs = cfg.get('externalInputs', {})
        if not isinstance(inputs, dict):
            raise InputError('externalInputs 必须为 JSON 对象')
        value = inputs.get(key)
        if value is None and key == 'captureProducer':
            value = (cfg.get('capture') or {}).get('producer')
            if value is not None:
                field = 'capture.producer'
        if config_path:
            base = Path(config_path).absolute().parent
    if key == 'adapterFiles':
        if not isinstance(value, list) or not value:
            raise InputError(f'{field} 必须为非空文件路径列表')
        return [_file_path(item, base, f'{field}[{i}]') for i, item in enumerate(value)]
    return _file_path(value, base, field)


def _file_path(value, base, field):
    if not isinstance(value, str) or not value.strip():
        raise InputError(f'缺少 {field}，请提供本阶段所需的本地路径')
    try:
        path = (base / Path(value).expanduser()).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise InputError(f'{field} 路径无效: {exc}') from exc
    if not path.is_file():
        raise InputError(f'{field} 文件不存在: {path}')
    return str(path)


def load_replay(cfg, config_path, override=None):
    """Import the supplied identity implementation without mutating sys.path."""
    path = resolve(cfg, config_path, 'replayBundle', override)
    try:
        spec = importlib.util.spec_from_file_location('_x2x_replay_bundle', path)
        if not spec or not spec.loader:
            raise ValueError('需要 Python 模块')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        for name in ('validate_normalizations', 'apply_normalizations', 'request_identity'):
            if not callable(getattr(module, name, None)):
                raise ValueError(f'缺少函数 {name}')
    except (Exception, SystemExit) as exc:
        raise InputError(f'externalInputs.replayBundle 无法加载 {path}: {exc}') from exc
    return module


def capture_channels(cfg):
    cap = cfg.get('capture') or {}
    if not isinstance(cap, dict):
        raise InputError('capture 必须为 JSON 对象')
    if cap.get('enabled') is False:
        return False, False
    video, dom = cap.get('video') or {}, cap.get('dom') or {}
    if not isinstance(video, dict) or not isinstance(dom, dict):
        raise InputError('capture.video 和 capture.dom 必须为 JSON 对象')
    return video.get('enabled', bool(video)), dom.get('enabled', bool(dom))


def target_files(cfg, config_path):
    """Return one nonempty file per declared module requirement, before any probes."""
    target = (cfg.get('ends') or {}).get('target') or {}
    if 'requiredFiles' not in target:
        return {}
    patterns = target['requiredFiles']
    field = 'ends.target.requiredFiles'
    if not isinstance(patterns, list) or not patterns:
        raise InputError(f'{field} 必须是非空列表')
    project = target.get('project')
    if not isinstance(project, str) or not project.strip():
        raise InputError(f'{field} 需要 ends.target.project')
    base = Path(config_path).absolute().parent if config_path else Path.cwd()
    matches = {}
    try:
        root = (base / project).resolve()
        if not root.is_dir():
            raise InputError(f'目标项目目录不存在: {root}')
        for i, pattern in enumerate(patterns):
            if (not isinstance(pattern, str) or not pattern.strip()
                    or Path(pattern).is_absolute() or '..' in Path(pattern).parts
                    or not Path(pattern).parts):
                raise InputError(f'{field}[{i}] 必须是项目内相对文件路径或 glob')
            for path in root.glob(pattern):
                if (path.resolve().is_relative_to(root) and path.is_file()
                        and path.stat().st_size > 0):
                    matches[pattern] = path.relative_to(root).as_posix()
                    break
    except InputError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise InputError(f'{field} 检查失败: {exc}') from exc
    missing = [p for p in patterns if p not in matches]
    if missing:
        raise InputError(f'{root} 缺少目标交付物或文件为空: {", ".join(missing)}。请核对版本和模块路径')
    return matches


def require_target(cfg, config_path):
    """Guard standalone entry points that bypass the intent router."""
    try:
        target_files(cfg, config_path)
    except InputError as exc:
        import sys
        print(f'BLOCKED [R9] {exc}', file=sys.stderr)
        raise SystemExit(2)
