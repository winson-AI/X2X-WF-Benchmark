#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""功能语义判定（functional semantics）——FP 迁移状态的证据模型。

设计目标（替代目录/文件路径匹配）：
  FP 的迁移状态由「目标端是否存在同一功能，并且该功能被真实接线、可触发、
  行为锚一致」决定，而不是由目标端是否存在同名目录决定。

判定单元（unit）：
  - page            页面入口（一个页面路由）
  - page-capability 页面级、用户可见的能力（生命周期/交互/服务编排）
  - component       组件集合中的一个真实组件声明
  - hook            自定义 hook（或等价状态/副作用能力）
  - request         请求函数
  - util / common   工具函数 / 公共桥接函数

证据通道（互相独立，判定时合成）：
  semantic 目标端是否有语义等价的功能声明（名称归一、组件/hook/函数类型匹配）
  wiring   该功能是否被页面/组件导入、注册、JSX 使用或调用（真实接线）
  behavior 行为锚是否一致（事件名、埋点名、functionId、路由、状态键）

状态规则（预注册）：
  full     功能声明存在 + 语义等价达当前阈值 + 已真实接线
  part     功能声明存在，但语义只能部分对齐 / 未接线 / 仅有行为锚无声明
  none     目标端检索不到对应功能（无声明且无行为锚）
  none-platform 源端平台专属且目标统一运行时无对应场景

三 pass 只在语义等价阈值上敏感（strict 0.99 / balanced 0.85 / lenient 0.70），
接线要求三档一致；行为锚只在无符号命中时用于发现改名实现（记 part），
不因 不同框架的 事件名差异反向否定已接线的符号命中。

本模块只做确定性静态证据；不冒充运行时回放。所有证据均为 `file:line token`。
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict

SKIP_DIRS = {'node_modules', '.git', 'dist', 'pack', 'build', 'coverage',
             '.homegraph', '.codegraph', '.generated-routes', '__pycache__'}
CODE_EXTS = ('.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs')

# 组件/能力的结构性词，不承载业务语义；匹配时剔除
STOP_TOKENS = {
    'index', 'view', 'component', 'container', 'box', 'item', 'card', 'list',
    'panel', 'section', 'group', 'pop', 'popup', 'floor', 'bar', 'page',
    'layout', 'wrapper', 'base', 'common', 'default',
    'to', 'of', 'for', 'with', 'and',
}
# 页面能力的用户可见动词（页面级声明过滤）
VISIBLE_VERBS = (
    'load', 'fetch', 'query', 'refresh', 'more', 'page', 'scroll', 'share',
    'follow', 'search', 'publish', 'sign', 'checkin', 'tab', 'jump', 'open',
    'close', 'login', 'report', 'track', 'init', 'reset', 'retry', 'click',
    'tap', 'handle', 'submit', 'send', 'save', 'delete', 'collect', 'like',
    'comment', 'exposure', 'show', 'hide', 'change', 'select', 'toggle',
    'expand', 'collapse', 'back', 'forward', 'pull', 'drag', 'swipe',
)
LIFECYCLE = (
    'onLoad', 'onShow', 'onReady', 'onHide', 'onUnload', 'onPullDownRefresh',
    'onReachBottom', 'onShareAppMessage', 'onShareTimeline', 'onPageScroll',
    'onResize', 'onTabItemTap', 'onAddToFavorites', 'onMount', 'onCleanup',
    'createEffect', 'createMemo', 'componentDidMount', 'componentDidShow',
    'componentDidHide', 'componentWillUnmount', 'mounted', 'unmounted',
)
CONTROL_KW = {'if', 'for', 'while', 'switch', 'catch', 'function', 'return',
              'constructor', 'super', 'typeof', 'await', 'new', 'else', 'do',
              'try', 'finally', 'case', 'default'}
RUNTIME_ONLY = ('webview', 'draggable', 'gesture', 'touchmove', 'touchstart',
                'touchend', 'canvas', 'animation', 'resize', 'intersection',
                'observer', 'video', 'audio', 'live', 'native', 'bridge',
                'hotresize', 'scroll-view', 'swiper', 'transition', 'transform')


def die(msg):
    print(f'[functional-semantics] FAIL {msg}', file=sys.stderr)
    sys.exit(2)


def log(msg):
    print(f'[functional-semantics] {msg}', file=sys.stderr)


# ─────────────────────────── 名称归一与等价 ───────────────────────────

def split_name(name):
    name = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', name or '')
    parts = re.split(r'[^A-Za-z0-9]+', name)
    return [p.lower() for p in parts if p]


def tokens(name):
    parts = split_name(name)
    meaningful = [t for t in parts if t not in STOP_TOKENS]
    # 纯结构名（View/Box/index）剔除后为空时保留原词，避免身份塌成空串
    return meaningful or parts


def norm_key(name):
    return ''.join(tokens(name))


def equiv_score(a, b):
    """语义等价分：1.0 完全等价；0.5~0.95 部分；0 不等价。"""
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 1.0
    inter = ta & tb
    if not inter:
        # 允许单侧带业务前缀（CustomBannerItem vs BannerItem）
        na, nb = norm_key(a), norm_key(b)
        if len(na) >= 4 and len(nb) >= 4 and (na in nb or nb in na):
            return 0.70
        return 0.0
    j = len(inter) / len(ta | tb)
    if inter == ta or inter == tb:
        # 子集关系：CustomBannerItem vs BannerItem → 0.80
        return max(0.80, min(0.95, 0.80 + 0.15 * j))
    return round(max(0.50, min(0.95, j)), 4)


def line_token(root, rel, no):
    full = os.path.join(root, rel)
    if not os.path.exists(full):
        return f'{rel}:{no}'
    lines = open(full, encoding='utf-8', errors='replace').read().splitlines()
    if not lines:
        return f'{rel}:{no}'
    no = max(1, min(no, len(lines)))
    tok = next((t for t in lines[no - 1].strip().split() if t), '')
    tok = tok.replace('"', '').replace("'", '')[:48]
    return f'{rel}:{no} {tok}'.strip()


# ─────────────────────────── 源码读取与解析 ───────────────────────────

def iter_code(root, scope=None):
    out = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for f in sorted(files):
            if not f.endswith(CODE_EXTS) or f.endswith('.d.ts'):
                continue
            rel = os.path.relpath(os.path.join(base, f), root).replace(os.sep, '/')
            if scope and not rel.startswith(tuple(scope)):
                continue
            out.append(rel)
    return out


def read_text(root, rel):
    try:
        return open(os.path.join(root, rel), encoding='utf-8', errors='replace').read()
    except OSError:
        return ''


def resolve_relative(root, importer, spec):
    if not spec.startswith('.'):
        return None
    p = os.path.normpath(os.path.join(os.path.dirname(importer), spec))
    for cand in (p, p + '.ts', p + '.tsx', p + '.js', p + '.jsx',
                 p + '/index.ts', p + '/index.tsx', p + '/index.js'):
        if os.path.isfile(os.path.join(root, cand)):
            return cand.replace(os.sep, '/')
    return None


IMPORT_RE = re.compile(
    r"import\s+(?:type\s+)?(?:([A-Za-z_$][\w$]*)\s*,?\s*)?(?:\{([^}]*)\})?\s*from\s*"
    r"['\"]([^'\"]+)['\"]|import\s*['\"]([^'\"]+)['\"]")
EXPORT_DEFAULT_RE = re.compile(
    r'export\s+default\s+(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)'
    r'|export\s+default\s+([A-Za-z_$][\w$]*)')
EXPORT_NAMED_RE = re.compile(
    r'export\s+(?:async\s+)?(?:function|class)\s+([A-Za-z_$][\w$]*)'
    r'|export\s+(?:const|let|var)\s+([A-Za-z_$][\w$]*)')
EXPORT_LIST_RE = re.compile(r'export\s*\{([^}]*)\}')
FUNC_RE = re.compile(r'^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)')
ARROW_RE = re.compile(
    r'^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*'
    r'(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>')
CLASS_METHOD_RE = re.compile(r'^\s{2,}([A-Za-z_$][\w$]*)\s*\([^;{}]*\)\s*\{')
OBJ_METHOD_RE = re.compile(r'^\s*([A-Za-z_$][\w$]*)\s*:\s*(?:async\s*)?(?:function\b|\()')
JSX_TAG_RE = re.compile(r'<([A-Z][A-Za-z0-9_$]*)\b')
BIND_RE = re.compile(r'\b(?:bind|catch)[A-Za-z]*\s*=\s*["\']([^"\']+)["\']')
ON_RE = re.compile(r'\b(on[A-Z][A-Za-z0-9_]*)\s*[=:]')
TRIGGER_RE = re.compile(r'triggerEvent\(\s*["\']([^"\']+)["\']')
TRACK_LITERAL_RE = re.compile(r'["\']([ab]\d{3,8}\.[a-z]\d{3,12}(?:\.[a-z]\d{2,12}){0,3})["\']')


def parse_declarations(text):
    """返回 {name: {'line','kind','exported','default'}}（确定性、同名取首个）。"""
    out = {}
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        for m in (EXPORT_DEFAULT_RE, EXPORT_NAMED_RE, FUNC_RE, ARROW_RE,
                  CLASS_METHOD_RE, OBJ_METHOD_RE):
            mm = m.search(line)
            if not mm:
                continue
            name = next((g for g in mm.groups() if g), None)
            if not name or name in CONTROL_KW:
                continue
            if name not in out:
                out[name] = {
                    'line': i, 'kind': 'method' if m in (CLASS_METHOD_RE, OBJ_METHOD_RE)
                    else 'function',
                    'exported': bool(EXPORT_NAMED_RE.search(line)
                                     or EXPORT_DEFAULT_RE.search(line)
                                     or EXPORT_LIST_RE.search(line)),
                    'default': bool(EXPORT_DEFAULT_RE.search(line)),
                }
    for m in EXPORT_LIST_RE.finditer(text):
        for part in m.group(1).split(','):
            name = part.strip().split(' as ')[-1].strip()
            if re.match(r'^[A-Za-z_$][\w$]*$', name) and name not in out:
                out[name] = {'line': text[:m.start()].count('\n') + 1,
                             'kind': 'export', 'exported': True, 'default': False}
    return out


def parse_imports(text):
    out = []
    for m in IMPORT_RE.finditer(text):
        default, named, spec = m.group(1), m.group(2), m.group(3) or m.group(4)
        if not spec:
            continue
        names = []
        if default:
            names.append(default)
        if named:
            for part in named.split(','):
                n = part.strip().split(' as ')[-1].strip()
                if re.match(r'^[A-Za-z_$][\w$]*$', n):
                    names.append(n)
        out.append((spec, names))
    return out


def behavior_anchors(text, inventory_ids=None):
    """提取行为锚：event:/track:/net:/route: 前缀，便于跨端同名/改名匹配。"""
    anchors = set()
    for m in BIND_RE.finditer(text):
        anchors.add('event:' + m.group(1))
    for m in ON_RE.finditer(text):
        anchors.add('event:' + m.group(1))
    for m in TRIGGER_RE.finditer(text):
        anchors.add('event:' + m.group(1))
    for m in TRACK_LITERAL_RE.finditer(text):
        anchors.add('track:' + m.group(1))
    if inventory_ids:
        for key in inventory_ids:
            if key and key in text:
                anchors.add(key)
    return sorted(anchors)


def _decl_body(text, line, name=None):
    """取一个声明的近似函数体，避免把整文件锚点复制给每个子能力。"""
    lines = text.splitlines()
    if not lines:
        return text
    i = max(0, min(line - 1, len(lines) - 1))
    start = lines[i]
    indent = len(start) - len(start.lstrip())
    body = [start]
    decl = re.compile(r'^(?:export\s+)?(?:async\s+)?'
                      r'(?:function|class|const|let|var|interface|type)\b|'
                      r'^[A-Za-z_$][\w$]*\s*\(')
    for j in range(i + 1, len(lines)):
        s = lines[j]
        stripped = s.strip()
        if stripped:
            ind = len(s) - len(s.lstrip())
            if ind <= indent and decl.match(stripped):
                break
        body.append(s)
    return '\n'.join(body)


def is_function_decl(text, line, name):
    """区分函数/类声明与普通常量（埋点 ID、尺寸常量、配置对象不建 FP）。"""
    lines = text.splitlines()
    if not lines or not name:
        return False
    i = max(0, min(line - 1, len(lines) - 1))
    window = '\n'.join(lines[i:i + 3])
    pat = (r'\b(?:async\s+)?function\s+' + re.escape(name) + r'\b'
           r'|\bclass\s+' + re.escape(name) + r'\b'
           r'|\b(?:const|let|var)\s+' + re.escape(name) + r'\s*=\s*'
           r'(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>|\()')
    return bool(re.search(pat, window))


def is_component_source(rel, text):
    if re.search(r'\b(?:Component|defineComponent|Page)\s*\(', text):
        return True
    if rel.endswith(('.tsx', '.jsx')):
        if re.search(r'\b(?:Component|defineComponent|Page)\s*\(', text):
            return True
        if re.search(r'export\s+default\s+(?:function|class)?\s*[A-Z]', text):
            return True
        if re.search(r'export\s+(?:function|const|class)\s+[A-Z]', text):
            return True
        if re.search(r'return\s*\(?\s*<[A-Za-z]', text):
            return True
    return False


def is_plain_text_file(rel):
    base = rel.rsplit('/', 1)[-1]
    return (base in ('config.ts', 'types.ts', 'model.ts', 'constants.ts')
            or base.endswith(('.styles.ts', '.style.ts', '.d.ts'))
            or '/styles/' in rel or '/types/' in rel)


# ─────────────────────────── 单元构建 ───────────────────────────

def _page_entries(root, scope):
    out = []
    for rel in iter_code(root, scope):
        if re.match(r'^src/pages/[^/]+/index\.tsx$', rel):
            out.append(rel)
    return sorted(out)


def _closure(root, entries, scope):
    seen, stack = set(), list(entries)
    while stack:
        rel = stack.pop()
        if rel in seen or not os.path.isfile(os.path.join(root, rel)):
            continue
        seen.add(rel)
        text = read_text(root, rel)
        for spec, _ in parse_imports(text):
            nxt = resolve_relative(root, rel, spec)
            if nxt and (not scope or nxt.startswith(tuple(scope))) and nxt not in seen:
                stack.append(nxt)
    return seen


def _module_of(path, module_map):
    for prefix, mod in module_map:
        if path.startswith(prefix):
            return mod
    return 'CORE'


def _humanize(name):
    parts = re.findall(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+', name)
    return ' '.join(p.lower() for p in parts) if parts else name


def _unit(kind, path, symbol, line, module_map, inventory_ids=None, owner=None,
          text=None, symbol_id=None, runtime_only=False):
    module = _module_of(path, module_map)
    if kind == 'page':
        trigger, observable = 'route', 'ui'
    elif kind == 'page-capability':
        trigger, observable = 'state', 'ui'
        low = symbol.lower()
        if any(k in low for k in ('load', 'fetch', 'init', 'mount', 'show')):
            trigger, observable = 'mount', 'state'
        elif any(k in low for k in ('click', 'tap', 'handle', 'share', 'follow',
                                    'search', 'publish', 'sign', 'submit')):
            trigger, observable = 'click', 'ui'
        elif any(k in low for k in ('track', 'report', 'expose', 'exposure')):
            trigger, observable = 'state', 'tracking'
    elif kind == 'hook':
        trigger, observable = 'mount', 'state'
    elif kind == 'request':
        trigger, observable = 'network', 'request'
    elif kind == 'component':
        trigger, observable = 'mount', 'ui'
    else:
        trigger, observable = 'other', 'state'
    return {
        'kind': kind,
        'module': module,
        'symbol': symbol,
        'title': _humanize(symbol) if kind != 'page' else symbol,
        'path': path,
        'line': line,
        'sourceEvidence': f'{path}:{line}',
        'symbolId': symbol_id or f'{kind}:{path}#{symbol}',
        'owner': owner or '',
        'trigger': trigger,
        'observable': observable,
        'acceptance': f'{symbol} {"reachable" if trigger == "route" else "renders and behaves"}',
        'behaviorAnchors': behavior_anchors(text or '', inventory_ids),
        'runtimeOnly': bool(runtime_only),
    }


def _page_capabilities(page_rel, text, inventory_by_file, module_map):
    decls = parse_declarations(text)
    out = []
    page_name = page_rel.split('/')[-2]
    # 生命周期：始终纳入
    for name in LIFECYCLE:
        if name in decls:
            d = decls[name]
            out.append(_unit('page-capability', page_rel, name, d['line'], module_map,
                             inventory_by_file.get(page_rel), owner=page_name,
                             text=_decl_body(text, d['line'], name),
                             symbol_id=f'pagecap:{page_name}:{name}'))
    # 页面级用户可见声明：只收有接线证据的
    for name, d in sorted(decls.items(), key=lambda kv: (kv[1]['line'], kv[0])):
        if name in LIFECYCLE or not d.get('exported') and d.get('kind') == 'method':
            pass
        low = name.lower()
        visible = any(low.startswith(v) or v in low for v in VISIBLE_VERBS)
        if not visible:
            continue
        if not is_function_decl(text, d['line'], name):
            continue
        # 接线证据：同名出现 ≥2 次（声明 + 使用），或出现在事件/埋点/请求锚
        if len(re.findall(r'\b' + re.escape(name) + r'\b', text)) < 2:
            continue
        out.append(_unit('page-capability', page_rel, name, d['line'], module_map,
                         inventory_by_file.get(page_rel), owner=page_name,
                         text=_decl_body(text, d['line'], name),
                         symbol_id=f'pagecap:{page_name}:{name}'))
    # 去重
    seen, dedup = set(), []
    for u in out:
        if u['symbolId'] in seen:
            continue
        seen.add(u['symbolId'])
        dedup.append(u)
    return dedup


def _component_units(rel, text, module_map, inventory_ids=None):
    decls = parse_declarations(text)
    base = rel.rsplit('/', 1)[-1]
    dirname = rel.rsplit('/', 2)[-2] if base.startswith('index.') else base.split('.')[0]
    out = []
    candidates = []
    for name, d in decls.items():
        if not name or name in CONTROL_KW:
            continue
        if not re.match(r'^[A-Z]', name) and not d.get('default'):
            continue
        if not is_function_decl(text, d['line'], name):
            continue
        if d.get('kind') == 'method' and not d.get('exported'):
            continue
        candidates.append((name, d))
    if not candidates:
        candidates = [(dirname, {'line': 1, 'kind': 'component',
                                 'exported': True, 'default': True})]
    for name, d in sorted(candidates, key=lambda kv: (kv[1]['line'], kv[0])):
        symbol_id = f'component:{rel}#{name}'
        out.append(_unit('component', rel, name, d['line'] or 1, module_map,
                         inventory_ids, symbol_id=symbol_id,
                         text=_decl_body(text, d['line'] or 1, name)))
    return out


def _function_units(rel, text, kind, module_map, inventory_ids=None):
    decls = parse_declarations(text)
    out = []
    for name, d in sorted(decls.items(), key=lambda kv: (kv[1]['line'], kv[0])):
        if name in CONTROL_KW:
            continue
        if not d.get('exported') and d.get('kind') == 'method':
            continue
        # 只收函数型导出；普通常量（埋点 ID/URL）留给 TRK/UI，不建 FP
        if not d.get('exported'):
            continue
        if not is_function_decl(text, d['line'], name):
            continue
        out.append(_unit(kind, rel, name, d['line'] or 1, module_map,
                         inventory_ids, symbol_id=f'{kind}:{rel}#{name}',
                         text=_decl_body(text, d['line'] or 1, name)))
    if not out and kind in ('util', 'request', 'common'):
        base = rel.rsplit('/', 1)[-1].split('.')[0]
        out.append(_unit(kind, rel, base, 1, module_map, inventory_ids,
                         symbol_id=f'{kind}:{rel}#{base}', text=text))
    return out


def build_units(root, scope, module_map, inventory=None, src_rows=None):
    """从源码 + code graph census 构建真实功能单元集合。"""
    scope = tuple(scope or ('src/',))
    inventory = inventory or {}
    inv = inventory.get('categories') or {}
    inventory_by_file = defaultdict(set)
    for cat in ('events', 'tracking', 'network', 'routes'):
        for key, anchors in (inv.get(cat, {}).get('source') or {}).items():
            for a in anchors:
                p = a.split(':')[0]
                inventory_by_file[p].add(key)

    entries = _page_entries(root, scope)
    reachable = _closure(root, entries, scope)
    units = []

    # 页面 + 页面能力
    for rel in sorted(entries):
        if not rel.startswith(scope):
            continue
        text = read_text(root, rel)
        page_name = rel.split('/')[-2]
        units.append(_unit('page', rel, page_name, 1, module_map,
                           inventory_by_file.get(rel), symbol_id=f'page:{rel}',
                           text=text, owner=page_name))
        units.extend(_page_capabilities(rel, text, inventory_by_file, module_map))

    # 组件集合 / hooks / request / utils / common（只收可达文件）
    for rel in sorted(reachable):
        if not rel.startswith(scope):
            continue
        text = read_text(root, rel)
        if '/components/' in rel and is_component_source(rel, text) and not is_plain_text_file(rel):
            units.extend(_component_units(rel, text, module_map, inventory_by_file.get(rel)))
        elif re.match(r'^src/hooks/use[^/]*\.ts$', rel):
            units.extend(_function_units(rel, text, 'hook', module_map,
                                         inventory_by_file.get(rel)))
        elif re.match(r'^src/request/[^/]*\.ts$', rel):
            units.extend(_function_units(rel, text, 'request', module_map,
                                         inventory_by_file.get(rel)))
        elif re.match(r'^src/utils/[^/]*\.ts$', rel) and not rel.endswith('/index.ts'):
            units.extend(_function_units(rel, text, 'util', module_map,
                                         inventory_by_file.get(rel)))
        elif re.match(r'^src/common/[^/]*\.ts$', rel):
            units.extend(_function_units(rel, text, 'common', module_map,
                                         inventory_by_file.get(rel)))

    # 去重（symbolId）
    seen, dedup = set(), []
    for u in units:
        if u['symbolId'] in seen:
            continue
        seen.add(u['symbolId'])
        dedup.append(u)
    return dedup


def attach_census_refs(units, census_rows):
    """把 census 的 strong/import refs 绑到最具体的符号；找不到符号时退回文件级。"""
    by_path = defaultdict(list)
    by_path_sym = {}
    for r in census_rows:
        if not r.get('path'):
            continue
        by_path[r['path']].append(r)
        by_path_sym[(r['path'], r.get('symbol'))] = r
    for u in units:
        rs = by_path_sym.get((u['path'], u['symbol']))
        rs = [rs] if rs else by_path.get(u['path'], [])
        u['_refs'] = sum((r.get('strongRefs') or 0) for r in rs)
        u['_importRefs'] = sum((r.get('importRefs') or 0) for r in rs)
        u['_wired'] = any(r.get('wired') for r in rs) or bool(u.get('behaviorAnchors'))
        u['_censusMatched'] = bool(rs)
    return units


# ─────────────────────────── 目标端语义索引 ───────────────────────────

class SemanticIndex:
    def __init__(self, root, scope, census_rows=None, inventory=None):
        self.root = root
        self.scope = tuple(scope or ('src/',))
        self.files = iter_code(root, self.scope)
        self.text = {rel: read_text(root, rel) for rel in self.files}
        self.lines = {rel: t.splitlines() for rel, t in self.text.items()}
        self.decls = {}
        self.symbols = []
        for rel in self.files:
            for name, d in parse_declarations(self.text[rel]).items():
                rec = {'name': name, 'path': rel, 'line': d['line'],
                       'kind': d['kind'], 'exported': d['exported'],
                       'default': d['default']}
                self.symbols.append(rec)
                self.decls.setdefault(name, []).append(rec)
        # 声明式 组件常以 `Component({...})` 声明，图谱/词法里没有组件名；
        # 组件身份由目录名承载（组件文件本身的稳定命名），补一条合成声明，
        # 否则目标端真实组件会被判成「无声明 → none」。
        self._add_component_identities()
        self.by_norm = defaultdict(list)
        for rec in self.symbols:
            self.by_norm[norm_key(rec['name'])].append(rec)
        self.jsx = defaultdict(list)
        for rel in self.files:
            for i, line in enumerate(self.lines[rel], 1):
                for m in JSX_TAG_RE.finditer(line):
                    self.jsx[m.group(1)].append((rel, i))
        self.imports = defaultdict(list)
        self.import_graph = defaultdict(set)
        self.importers = defaultdict(set)
        for rel in self.files:
            for spec, names in parse_imports(self.text[rel]):
                tgt = resolve_relative(root, rel, spec)
                if tgt:
                    self.import_graph[rel].add(tgt)
                    self.importers[tgt].add(rel)
                for n in names:
                    self.imports[n].append((rel, tgt))
        self.registrations = []
        self.registered_paths = {}
        for base, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for fn in sorted(files):
                if not fn.endswith('.json'):
                    continue
                rel = os.path.relpath(os.path.join(base, fn), root).replace(os.sep, '/')
                if not rel.startswith(self.scope):
                    continue
                try:
                    data = json.load(open(os.path.join(root, rel), encoding='utf-8'))
                except (OSError, ValueError):
                    continue
                using = data.get('usingComponents') if isinstance(data, dict) else None
                if not isinstance(using, dict):
                    continue
                lines = self.lines.get(rel) or []
                for tag, val in sorted(using.items()):
                    if not isinstance(val, str) or not val.startswith('.'):
                        continue
                    tgt = resolve_relative(root, rel, val)
                    if not tgt:
                        continue
                    line = next((i for i, x in enumerate(lines, 1) if val in x), 1)
                    self.registered_paths[tgt] = (rel, line)
                    self.registrations.append((rel, line, val))
        self.route_files = set()
        for rel in self.files:
            if re.match(r'^src/pages/[^/]+/index\.(tsx|ts)$', rel):
                self.route_files.add(rel.rsplit('/', 1)[0])
        for rel in self.files:
            if rel.rsplit('/', 1)[-1] in ('app.json', 'app.config.ts', 'app.config.js'):
                for m in re.finditer(r'["\']([^"\']*pages/[^"\']+)["\']', self.text[rel]):
                    p = 'src/' + m.group(1).strip('/')
                    p = re.sub(r'/index(?:\.[A-Za-z0-9]+)?$', '', p)
                    self.route_files.add(p)
        self.route_names = {rel.rsplit('/', 1)[-1] for rel in self.route_files}
        self.census = census_rows or []
        self.inventory = inventory or {}

    def _add_component_identities(self):
        """为组件文件补目录名身份（不覆盖同文件真实同名声明）。"""
        have = {(rec['path'], rec['name']) for rec in self.symbols}
        for rel in self.files:
            if '/components/' not in rel:
                continue
            text = self.text[rel]
            if not is_component_source(rel, text):
                continue
            base = rel.rsplit('/', 1)[-1]
            dirname = rel.rsplit('/', 2)[-2] if base.startswith('index.') else base.split('.')[0]
            if not dirname or (rel, dirname) in have:
                continue
            rec = {'name': dirname, 'path': rel, 'line': 1, 'kind': 'component',
                   'exported': True, 'default': True, 'synthetic': True}
            self.symbols.append(rec)
            self.decls.setdefault(dirname, []).append(rec)
            have.add((rel, dirname))

    # -------- 命中 --------
    def _candidate_score(self, unit, rec):
        score = equiv_score(unit['symbol'], rec['name'])
        if score <= 0:
            return 0
        # 类型亲和：组件优先大写/default；hook 优先 use 前缀；request 优先请求词
        k = unit['kind']
        if k == 'component':
            if rec['name'][:1].isupper() or rec['default']:
                score += 0.05
            if rec['kind'] not in ('function', 'method', 'component'):
                score -= 0.10
        elif k == 'hook':
            if rec['name'].startswith('use'):
                score += 0.05
        elif k in ('util', 'request', 'common'):
            if rec['name'][:1].isupper():
                score -= 0.10
        return round(min(score, 1.0), 4)

    def best_symbol(self, unit, pool=None):
        best = None
        for rec in (pool if pool is not None else self.symbols):
            s = self._candidate_score(unit, rec)
            if s <= 0:
                continue
            if best is None or s > best[0]:
                best = (s, rec)
        if not best:
            return None
        return {'score': best[0], **best[1]}

    def anchor_hits(self, unit):
        hits = []
        for anchor in unit.get('behaviorAnchors') or []:
            kind, _, val = anchor.partition(':')
            if not val:
                continue
            rx = re.compile(r'(?<![\w$])' + re.escape(val) + r'(?![\w$])'
                            if kind == 'event' else re.escape(val))
            for rel in self.files:
                for i, line in enumerate(self.lines[rel], 1):
                    if rx.search(line):
                        hits.append({'anchor': anchor, 'path': rel, 'line': i})
        return hits

    def best_behavior(self, unit):
        hits = self.anchor_hits(unit)
        if not hits:
            return None
        # 优先命中页面/组件源码，其次其它
        def rank(h):
            return (0 if h['path'].startswith('src/pages/') else 1, h['path'], h['line'])
        return sorted(hits, key=rank)[0]

    def is_wired(self, unit, hit):
        if not hit:
            return False, None
        path, name = hit['path'], hit['name']
        if unit['kind'] == 'page':
            route = path.rsplit('/', 1)[0]
            if route in self.route_files:
                return True, f'{path}:{hit["line"]}'
            return False, None
        if unit['kind'] == 'component':
            # 真实接线：有文件 import 该组件文件；或 JSX 使用了同名标签；或 JSON
            # usingComponents 注册了该目录。三者任一即可，不以目录树同构冒充接线。
            importers = sorted(self.importers.get(path) or [])
            if importers:
                return True, f'{importers[0]}:1'
            if self.registered_paths.get(path):
                rel, line = self.registered_paths[path]
                return True, f'{rel}:{line}'
            if self.jsx.get(name):
                return True, f'{self.jsx[name][0][0]}:{self.jsx[name][0][1]}'
            for rel, i, val in self.registrations:
                if path.rsplit('/', 1)[0].endswith(val.rsplit('/', 1)[-1]):
                    return True, f'{rel}:{i}'
            return False, None
        if unit['kind'] == 'hook':
            rx = re.compile(r'\b' + re.escape(name) + r'\s*\(')
            for rel in self.files:
                if rel == path:
                    continue
                for i, line in enumerate(self.lines[rel], 1):
                    if rx.search(line):
                        return True, f'{rel}:{i}'
            return False, None
        # util / request / common / page-capability：定义文件外的调用/引用
        rx = re.compile(r'\b' + re.escape(name) + r'\b')
        if unit['kind'] == 'page-capability':
            owner = unit.get('owner') or unit['path'].rsplit('/', 2)[-2]
            for rel in self.files:
                if not rel.startswith(f'src/pages/{owner}/'):
                    continue
                for i, line in enumerate(self.lines[rel], 1):
                    if rx.search(line):
                        return True, f'{rel}:{i}'
            return False, None
        for rel in self.files:
            if rel == path:
                continue
            for i, line in enumerate(self.lines[rel], 1):
                if rx.search(line):
                    return True, f'{rel}:{i}'
        return False, None

    def judge(self, unit, policy):
        low = (unit['path'] + ' ' + unit['symbol']).lower()

        # 页面身份 = 路由；路由存在即完整迁移，不靠目录相似度。
        if unit['kind'] == 'page':
            page_name = unit['path'].rsplit('/', 2)[-2]
            if page_name in self.route_names:
                cand = sorted(f for f in self.files
                              if f.startswith(f'src/pages/{page_name}/index.'))
                ev = f'{cand[0]}:1' if cand else f'src/pages/{page_name}/index.tsx:1'
                return 'full', ev, f'route={page_name};policy={policy}'
            return 'none', None, f'route={page_name};target-route-missing'

        pool = None
        if unit['kind'] == 'page-capability':
            owner = unit.get('owner') or unit['path'].rsplit('/', 2)[-2]
            pool = [r for r in self.symbols
                    if r['path'].startswith(f'src/pages/{owner}/')]
        hit = self.best_symbol(unit, pool)
        behav = self.best_behavior(unit)
        if not hit and not behav:
            return 'none', None, 'no-semantic-match;no-behavior-anchor'
        behavior_only = False
        if not hit:
            behavior_only = True
            hit = {'name': unit['symbol'], 'path': behav['path'],
                   'line': behav['line'], 'score': 0.50, 'kind': 'behavior'}
        sem = hit['score']
        wire, wire_ev = self.is_wired(unit, hit)
        beh_ok = None if not unit.get('behaviorAnchors') else bool(behav)
        impl = bool(hit.get('line'))

        # full 的必要条件：真实声明/行为 + 已接线/已注册 + 行为锚不冲突。
        # 三 pass 只在语义等价阈值上敏感，不在“有没有接线”上翻案。
        thresholds = {'strict': 0.99, 'balanced': 0.85, 'lenient': 0.70}
        thr = thresholds.get(policy, 0.85)
        if not impl:
            status = 'none'
        elif behavior_only:
            # 只有行为锚（如埋点/事件）没有声明：能证明能力存在，不能证明身份完整。
            # 页面能力以「路由存在 + 该页行为锚」为完整证据；其它单元只到 part。
            owner = unit.get('owner') or unit['path'].rsplit('/', 2)[-2]
            status = 'full' if (unit['kind'] == 'page-capability'
                                and owner in self.route_names) else 'part'
        elif not wire:
            status = 'part'
        elif sem >= thr:
            status = 'full'
        else:
            status = 'part'
        ev = None
        if status != 'none':
            if behav and (status == 'full' or not wire_ev):
                ev = line_token(self.root, behav['path'], behav['line'])
            ev = ev or wire_ev
            if not ev:
                ev = line_token(self.root, hit['path'], hit['line'])
        note = (f'semantic={sem:.2f};wiring={wire};behavior={beh_ok};'
                f'hit={hit["path"]}:{hit["line"]};policy={policy}')
        return status, ev, note


# ─────────────────────────── 三视角审计 ───────────────────────────

def views_of(units):
    top, bottom, tax = [], [], []
    for it in units:
        kind = it.get('kind')
        if kind in ('page', 'page-capability', 'component') or it.get('_importRefs', 0) > 0:
            top.append(it)
        if (it.get('_refs', 0) > 0 or it.get('_importRefs', 0) > 0
                or it.get('_wired') or it.get('behaviorAnchors')):
            bottom.append(it)
        if kind in ('page', 'page-capability', 'component', 'hook',
                    'request', 'util', 'common'):
            tax.append(it)
    return {'top-down': top, 'bottom-up': bottom, 'taxonomy': tax}


def exclusion_audit(units, views, core_keys, feature_key):
    top = {feature_key(x) for x in views['top-down']}
    bottom = {feature_key(x) for x in views['bottom-up']}
    tax = {feature_key(x) for x in views['taxonomy']}
    out = []
    for u in units:
        key = feature_key(u)
        if key in core_keys:
            continue
        in_top, in_bottom, in_tax = key in top, key in bottom, key in tax
        reasons = []
        if not in_top:
            reasons.append('top-down: 非页面/组件/页面能力且 importRefs=0')
        if not in_bottom:
            reasons.append('bottom-up: strongRefs=0 且 wired=false 且无行为锚')
        if not in_tax:
            reasons.append('taxonomy: 无法归类')
        out.append({
            'id': u.get('id'), 'symbol': u.get('symbol'), 'path': u.get('path'),
            'kind': u.get('kind'), 'inTopDown': in_top, 'inBottomUp': in_bottom,
            'inTaxonomy': in_tax, 'importRefs': u.get('_importRefs', 0),
            'strongRefs': u.get('_refs', 0), 'wired': bool(u.get('_wired')),
            'behaviorAnchors': len(u.get('behaviorAnchors') or []),
            'reason': '；'.join(reasons) or 'intersection-miss',
        })
    return {'universe': len(units), 'core': len(core_keys), 'excluded': out}


# ─────────────────────────── 自检 ───────────────────────────

def _self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, 'src')
        os.makedirs(os.path.join(src, 'pages/p/components/Alpha'), exist_ok=True)
        os.makedirs(os.path.join(src, 'pages/p/components/CenteredBox'), exist_ok=True)
        os.makedirs(os.path.join(src, 'pages/p/components/Beta'), exist_ok=True)
        os.makedirs(os.path.join(src, 'pages/p'), exist_ok=True)
        os.makedirs(os.path.join(src, 'utils'), exist_ok=True)
        os.makedirs(os.path.join(src, 'request'), exist_ok=True)
        open(os.path.join(src, 'pages/p/index.tsx'), 'w').write(
            "import Alpha from './components/Alpha'\n"
            "import CenteredBox from './components/CenteredBox'\n"
            "import Beta from './components/Beta'\n"
            "import { click } from '../../utils/tracking'\n"
            "import { getFeeds } from '../../request/sample'\n"
            "export function handleLoadMore() { loadMore() }\n"
            "export function onShareAppMessage() { return { title: 'x' } }\n"
            "const loadMore = () => fetch('functionId', 'a0132.b002119')\n"
            "export default function Page() { handleLoadMore(); click('x');\n"
            "  getFeeds(); return <Alpha /> & <Beta /> }\n")
        open(os.path.join(src, 'pages/p/components/Alpha/index.tsx'), 'w').write(
            "import CenteredBox from './CenteredBox'\n"
            "export default function Alpha() { return <CenteredBox /> }\n")
        open(os.path.join(src, 'pages/p/components/CenteredBox/index.tsx'), 'w').write(
            "export default function CenteredBox() { return <View /> }\n")
        open(os.path.join(src, 'pages/p/components/Beta/index.tsx'), 'w').write(
            "export default function Beta() { return <View /> }\n")
        open(os.path.join(src, 'utils/tracking.ts'), 'w').write(
            "export function click(id) { track('a0132.b002119', id) }\n"
            "export function expo(id) { track('a0132.b002120', id) }\n")
        open(os.path.join(src, 'request/sample.ts'), 'w').write(
            "export function getFeeds() { return gateway('a0248.b003210') }\n")

        # 目标端：Alpha/CenteredBox 存在且接线；Beta 缺失；tracking 改名内联；request 缺失
        tgt = os.path.join(td, 'tgt')
        os.makedirs(os.path.join(tgt, 'src/pages/p/components/Alpha'), exist_ok=True)
        os.makedirs(os.path.join(tgt, 'src/pages/p/components/CenteredBox'), exist_ok=True)
        os.makedirs(os.path.join(tgt, 'src/pages/p'), exist_ok=True)
        open(os.path.join(tgt, 'src/pages/p/index.ts'), 'w').write(
            "import Alpha from './components/Alpha'\n"
            "Component({ methods: { onLoad() { this.loadMore() },\n"
            "  loadMore() { report('a0132.b002119') } } })\n")
        open(os.path.join(tgt, 'src/pages/p/index.json'), 'w').write(
            '{"usingComponents":{"alpha":"./components/Alpha/index"}}\n')
        open(os.path.join(tgt, 'src/pages/p/components/Alpha/index.ts'), 'w').write(
            "import CenteredBox from '../CenteredBox'\n"
            "Component({ usingComponents: { 'centered-box': '../CenteredBox/index' } })\n")
        open(os.path.join(tgt, 'src/pages/p/components/CenteredBox/index.ts'), 'w').write(
            "Component({})\n")
        open(os.path.join(tgt, 'src/pages/p/components/CenteredBox/index.json'), 'w').write(
            '{"component":true}\n')

        inv = {'categories': {
            'events': {'source': {'handleLoadMore': ['src/pages/p/index.tsx:4']}},
            'tracking': {'source': {'a0132.b002119': ['src/utils/tracking.ts:2']}},
            'network': {'source': {'a0132.b002119': ['src/request/sample.ts:1']}},
            'routes': {'source': {'pages/p': ['src/pages/p/index.tsx:1']}},
        }}
        mm = [['src/pages/', 'PAGE'], ['src/utils/', 'UTIL'],
              ['src/request/', 'REQUEST'], ['src/', 'CORE']]
        units = build_units(td, ['src/'], mm, inv)
        by = {u['symbolId']: u for u in units}
        assert any(u['symbol'] == 'CenteredBox' for u in units), 'default-export 组件未入分母'
        assert any(u['kind'] == 'page-capability' and u['symbol'] == 'handleLoadMore'
                   for u in units), '页面能力未入分母'

        idx = SemanticIndex(tgt, ['src/'])
        alpha = next(u for u in units if u['symbol'] == 'Alpha')
        centered = next(u for u in units if u['symbol'] == 'CenteredBox')
        beta = next(u for u in units if u['symbol'] == 'Beta')
        util = next(u for u in units if u['symbol'] == 'click' and u['kind'] == 'util')
        req = next(u for u in units if u['symbol'] == 'getFeeds')
        st, ev, note = idx.judge(alpha, 'strict')
        assert st == 'full' and ev, (st, ev, note)
        st, ev, note = idx.judge(centered, 'strict')
        assert st == 'full' and ev, (st, ev, note)
        st, ev, note = idx.judge(beta, 'strict')
        assert st == 'none', (st, ev, note)
        st, ev, note = idx.judge(util, 'balanced')
        assert st in ('part', 'full'), (st, ev, note)
        st, ev, note = idx.judge(req, 'lenient')
        assert st in ('part', 'none'), (st, ev, note)

        views = views_of(attach_census_refs(units, []))
        assert any(u['symbol'] == 'CenteredBox' for u in views['top-down']), \
            'default-export 组件必须进入 top-down'
        print('[functional-semantics] SELF-TEST PASS（语义匹配/接线/行为锚/'
              '默认导出组件入分母/页面能力入分母）')
        return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--source', required=True)
    ap.add_argument('--source-scope', default='src/')
    ap.add_argument('--module-map', required=True,
                    help='JSON 文件或内联 [[prefix, MODULE], ...]')
    ap.add_argument('--out', required=True)
    ap.add_argument('--self-test', action='store_true')
    a = ap.parse_args()
    if a.self_test:
        return _self_test()
    mm = json.load(open(a.module_map, encoding='utf-8')) if os.path.exists(a.module_map) \
        else json.loads(a.module_map)
    scope = [x.strip() for x in a.source_scope.split(',') if x.strip()]
    units = build_units(a.source, scope, [tuple(x) for x in mm])
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
    with open(a.out, 'w', encoding='utf-8') as f:
        for u in units:
            f.write(json.dumps(u, ensure_ascii=False) + '\n')
    log(f'units={len(units)} → {a.out}')
    return 0


if __name__ == '__main__':
    if '--self-test' in sys.argv:
        sys.exit(_self_test())
    sys.exit(main())
