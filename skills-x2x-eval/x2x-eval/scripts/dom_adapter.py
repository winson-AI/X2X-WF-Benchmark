#!/usr/bin/env python3
"""DOM 冻结格式适配对齐层（methodology §3 结构层的树通道补充）。

本模块把双端原始树归一到统一冻结 schema，对齐
组件类型/数量/参数的可比口径，并显式披露各端能力（文本缺失不冒充）。

统一冻结 schema（dom.json，进 replay 证据目录）：
  {
    "version": 1, "stateId": "...", "engine": "...",
    "format": "uiautomator|runtime-tree",
    "capabilities": {"text": bool|'ocr', "role": bool,
                     "clickable": true|'none-flagged'|'receipt'},
    "viewport": [w, h],
    "nodes": [{"id", "role", "text", "bounds": [x, y, w, h], "depth", "clickable"}]
  }

角色归一两步（dom_role 一致性归一，roleParity 之前）：
  1) 引擎角色（rawRole）：两端组件类型映射到同一词表 text|image|container|scroll|input|button|web|list
  2) 语义角色（role，默认开启）：text（有文本）/ image（ImageView 或像素推断）/ scrollable（可滚动容器）
     / container（其余）。两端节点粒度可能不同。
     直接比引擎角色是把「通道标注差异」算成结构差异；语义角色只表达用户可感知的类别。

结构归一（两端同规则）：
  · 透明包装折叠：容器只有一个子节点且边界与其重合（IoU≥0.9）、自身不可点/不可滚/无文本 → 子节点顶替
    该容器（引擎多包一层 View 不再虚增节点数与深度）；
  · 零尺寸节点不进可比集；
  · 叶子像素推断（infer_images）：无文本叶子容器在截图上的区域去重色数 ≥ 阈值 → image（两端同规则，
    节点标 imageInferred=pixel）；
  · OCR 文本回填（merge_ocr_text）：一端树零文本节点（部分运行时 View 不暴露 text）时，用截图
    OCR 结果给重叠的叶子节点补 text（新增节点标 origin=ocr），capabilities.text 记 'ocr' 而非冒充 true。

用法：
  dom_adapter.py --input <raw> --format uiautomator|runtime-tree \
      --state <stateId> --output <dom.json> [--viewport WxH] [--engine <name>]
"""
import argparse
from capture_evidence import load_evidence
import geometry_contract as geometry
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter

# ---------------------------------------------------------------- 角色归一表

UIAUTOMATOR_ROLE = [
    (re.compile(r'TextView|EditText|TextInput', re.I), 'text'),
    (re.compile(r'ImageView|SurfaceView', re.I), 'image'),
    (re.compile(r'ScrollView|RecyclerView|ViewPager|HorizontalScrollView|AbsListView', re.I), 'scroll'),
    (re.compile(r'ListView|GridView', re.I), 'list'),
    (re.compile(r'EditText', re.I), 'input'),
    (re.compile(r'Button|CheckBox|RadioButton|Switch|Toggle', re.I), 'button'),
    (re.compile(r'WebView', re.I), 'web'),
]

RUNTIME_ROLE = [
    (re.compile(r'^([a-z]+-)?text$|label', re.I), 'text'),
    (re.compile(r'^([a-z]+-)?image$|img', re.I), 'image'),
    (re.compile(r'^([a-z]+-)?scroll-view$|scrollview', re.I), 'scroll'),
    (re.compile(r'^([a-z]+-)?input$|textarea|editor', re.I), 'input'),
    (re.compile(r'^([a-z]+-)?button$|btn', re.I), 'button'),
    (re.compile(r'^([a-z]+-)?list-view$|virtual-list', re.I), 'list'),
    (re.compile(r'^([a-z]+-)?view$|page|root|custom|wrapper|block|slot|component', re.I), 'container'),
]


def normalize_role(class_name, table):
    for pat, role in table:
        if pat.search(class_name or ''):
            return role
    return 'other'


SEMANTIC_ROLE = {'text': 'text', 'image': 'image', 'scroll': 'scrollable', 'list': 'scrollable'}
SEMANTIC_ROLES = ('text', 'image', 'scrollable', 'container')


def semantic_role(raw_role, node=None):
    """引擎角色 → 语义角色：有文本即 text；image 保持；scroll/list → scrollable；其余 container。"""
    n = node or {}
    if n.get('text'):
        return 'text'
    if n.get('scrollable'):
        return 'scrollable'
    return SEMANTIC_ROLE.get(raw_role, 'container' if raw_role != 'other' else 'container')


def _iou_xyxy(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _rect_px(el):
    b = BOUNDS_RE.search(el.get('bounds') or '')
    if not b:
        return None
    x1, y1, x2, y2 = (int(b.group(i)) for i in range(1, 5))
    return (x1, y1, x2, y2) if x2 > x1 and y2 > y1 else None


def _effective(el):
    """透明包装折叠：返回顶替 el 的最内层节点（el 自身或其唯一同界子节点，迭代）。"""
    cur = el
    for _ in range(64):
        if (cur.get('text') or '').strip() or cur.get('clickable') == 'true' \
                or cur.get('scrollable') == 'true':
            return cur
        kids = [c for c in cur if _rect_px(c) is not None]
        if len(kids) != 1:
            return cur
        r0, r1 = _rect_px(cur), _rect_px(kids[0])
        if r0 is None or _iou_xyxy(r0, r1) < 0.9:
            return cur
        cur = kids[0]
    return cur


BOUNDS_RE = re.compile(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]')


def _norm_bounds_box(rect, viewport):
    """归一化 bounds 到 [0,1] 视口相对坐标（公平性：两端视口差异被吸收）。"""
    x, y, w, h = rect
    vw, vh = viewport
    # Clip both edges, including partially offscreen runtime nodes.
    left, top = max(0, min(vw, x)), max(0, min(vh, y))
    right, bottom = min(vw, x + w), min(vh, y + h)
    return [left / vw, top / vh, max(0, right - left) / vw, max(0, bottom - top) / vh]


# ---------------------------------------------------------------- uiautomator XML


def from_uiautomator(path, state, viewport, engine):
    tree = ET.parse(path)
    root = tree.getroot()
    nodes = []

    def walk(el, depth):
        el = _effective(el)                      # 透明包装折叠（两端同规则）
        text = (el.get('text') or '').strip()
        cls = el.get('class') or ''
        r = _rect_px(el)
        clickable = (el.get('clickable') == 'true')
        scrollable = (el.get('scrollable') == 'true')
        kids = [c for c in el]
        rect = _norm_bounds_box((r[0], r[1], r[2] - r[0], r[3] - r[1]), viewport) if r else None
        if rect and rect[2] > 0 and rect[3] > 0:
            role = normalize_role(cls, UIAUTOMATOR_ROLE)
            if role == 'text' and not text:
                role = 'container'  # 空文本的 TextView 归容器，避免角色虚增
            nodes.append({'id': el.get('resource-id') or '',
                          'role': role, 'text': text or None,
                          'bounds': rect, 'depth': depth,
                          'clickable': clickable, 'scrollable': scrollable,
                          'leaf': not any(_rect_px(c) for c in kids)})
        for child in kids:
            walk(child, depth + 1)

    walk(root, 0)
    # 可点击能力如实记录：树里有节点被标 clickable 才记 True；一个都没有时记 'none-flagged'——
    # 可能是页面确实没有可交互元素，也可能是渲染运行时自己分发点击、不向系统层暴露（两者单凭树无法区分）
    caps = {'text': any(n['text'] for n in nodes), 'role': True,
            'clickable': True if any(n['clickable'] for n in nodes) else 'none-flagged'}
    return _finish(state, engine, 'uiautomator', caps, viewport, nodes)


# ---------------------------------------------------------------- 运行时树


def from_runtime_tree(path, state, viewport, engine):
    """结构化树探针产物（runtime-tree.json / tree-evidence.json 的快照数组）。

    输入形态兼容：
      - runtime-tree.json：{'snapshots': [{..., 'nodes':[node], 'windowInfo':{...},
        'coordinateSpace':'PAGE_LOGICAL'}]}——取最后一份完整快照；
      - 扁平节点数组：[{id, class, rect:[x,y,w,h]}]。
    单节点 rect 双形态：
      - 字典 {'left','top','width','height','right','bottom'}（探针真实产物）；
      - 4 元数组 [x, y, w, h]。
    class 可能位于 node.class 或 node.attributes.class；id 取 attributes.id/id/index。
    宿主不返回文本（能力披露 text=false）；rect 为页面逻辑坐标（PAGE_LOGICAL），
    优先按该快照 windowInfo.{windowWidth,windowHeight} 归一化，否则用 config 视口。
    零尺寸节点不进可比集（与 uiautomator 同口径）。"""
    with open(path) as _f:
        data = json.load(_f)
    meta = data if isinstance(data, dict) else {}
    if isinstance(data, dict):
        snapshots = data.get('snapshots') or data.get('nodes') or []
        if snapshots and isinstance(snapshots[0], dict) and 'nodes' in snapshots[0]:
            last = snapshots[-1]  # 取最后一份完整快照
            meta = {**meta, **last}
            snapshots = last.get('nodes') or []
    else:
        snapshots = data
    wi = meta.get('windowInfo') or {}
    ww, wh = wi.get('windowWidth'), wi.get('windowHeight')
    effective_viewport = [ww, wh] if ww and wh else meta.get('viewport', viewport)
    nodes = []
    for n in snapshots:
        if not isinstance(n, dict):
            continue
        rect = n.get('rect') or n.get('bounds')
        if rect is None:
            continue
        layout = n.get('rectFormat', meta.get('rectFormat', 'xywh'))
        if isinstance(rect, dict):
            origin = [rect.get('left', rect.get('x')), rect.get('top', rect.get('y'))]
            extent = ([rect.get('right'), rect.get('bottom')] if layout == 'ltrb' else
                      [rect.get('width', rect.get('w')), rect.get('height', rect.get('h'))])
            rect = origin + extent
        rect = geometry.xywh(rect, layout, allow_empty=True)
        if not rect[2] or not rect[3]:
            continue
        source = {**meta, 'viewport': effective_viewport,
                  'coordinateSpace': n.get('coordinateSpace', meta.get('coordinateSpace', 'logical'))}
        # Geometry metadata can override the tree default, independently of business labels.
        if 'boundsUnit' in n or ('unit' in n and ('coordinateSpace' in n or 'rectFormat' in n)):
            source['boundsUnit'] = n.get('boundsUnit', n.get('unit'))
        bounds = _norm_bounds_box(receipt_rect(source, rect, viewport), viewport)
        if not bounds[2] or not bounds[3]:
            continue
        attrs = n.get('attributes') or {}
        cls = str(n.get('class') or n.get('type') or attrs.get('class') or '')
        role = normalize_role(cls, RUNTIME_ROLE)
        aria = (n.get('aria') or n.get('ariaLabel') or n.get('label')
                or attrs.get('aria-label'))
        node_id = str(n.get('id') or attrs.get('id') or n.get('index') or '')
        nodes.append({'id': node_id,
                      'role': role, 'text': str(aria) if aria else None,
                      'bounds': bounds,
                      'depth': int(n.get('depth') or 0), 'clickable': None,
                      'scrollable': role in ('scroll', 'list'), 'leaf': None})
    return _finish(state, engine, 'runtime-tree', {'text': any(n['text'] for n in nodes),
                                                        'role': True, 'clickable': False},
                   viewport, nodes)


def _finish(state, engine, fmt, caps, viewport, nodes):
    for n in nodes:                              # 语义角色（roleParity 之前的两端同规则归一）
        n['rawRole'] = n['role']
        n['role'] = semantic_role(n['rawRole'], n)
    return {'version': 1, 'stateId': state, 'engine': engine, 'format': fmt,
            'capabilities': caps, 'viewport': list(viewport),
            'rectFormat': 'xywh', 'coordinateSpace': 'raw-screen', 'unit': 'ratio',
            'nodeCount': len(nodes),
            'roles': dict(Counter(n['role'] for n in nodes)),
            'nodes': sorted(nodes, key=lambda n: (n['bounds'][1], n['bounds'][0]))}


# ---------------------------------------------------------------- 叶子像素推断 / OCR 文本回填


def _px_box(bounds, viewport):
    """归一化 bounds → 像素裁剪框 (x0,y0,x1,y1)（按截图实际尺寸）。"""
    vw, vh = viewport
    x, y, w, h = bounds
    return (int(max(0, round(x * vw))), int(max(0, round(y * vh))),
            int(min(vw, round((x + w) * vw))), int(min(vh, round((y + h) * vh))))


def _region_colors(png, box):
    try:
        from PIL import Image
        im = Image.open(png).convert('RGB').crop(box)
        colors = im.getcolors(maxcolors=1 << 20)
        return len(colors) if colors else (1 << 20)
    except Exception:
        return None


def infer_images(dom, png, min_colors=200, min_side_px=32):
    """叶子容器（无文本）在截图上去重色数 ≥ min_colors 且边长 ≥ min_side_px → image。
    两端同规则；节点标 imageInferred=pixel。返回推断数量。"""
    if not png or not os.path.exists(png):
        return 0
    from PIL import Image
    with Image.open(png) as im:
        vw, vh = im.size
    n_inf = 0
    for n in dom['nodes']:
        if n['role'] != 'container' or n.get('text') or not n.get('leaf', True):
            continue
        x0, y0, x1, y1 = _px_box(n['bounds'], (vw, vh))
        if x1 - x0 < min_side_px or y1 - y0 < min_side_px:
            continue
        c = _region_colors(png, (x0, y0, x1, y1))
        if c is not None and c >= min_colors:
            n['role'], n['imageInferred'] = 'image', 'pixel'
            n_inf += 1
    dom['roles'] = dict(Counter(x['role'] for x in dom['nodes']))
    dom['imageInference'] = {'method': 'leaf-region-distinct-colors', 'minColors': min_colors,
                             'minSidePx': min_side_px, 'inferred': n_inf}
    return n_inf


def merge_ocr_text(dom, ocr_els, min_iou=0.3):
    """OCR 文本回填：ocr_els=[(text, cx, cy, w, h)]（像素坐标，左上原点）。

    OCR 框与「无文本叶子节点」IoU ≥ min_iou 或中心落入其内 → 给该节点补 text（节点数不变）；
    无匹配 → 新增 text 节点（origin=ocr，depth 取包含它的最小节点深度+1）。
    capabilities.text 记 'ocr'（如实披露：文本来自截图 OCR，不是树通道）。返回 (filled, added)。"""
    leaves = [n for n in dom['nodes'] if not n.get('text')]
    filled = added = 0
    for text, cx, cy, w, h in ocr_els:
        box = _norm_bounds_box([cx - w / 2, cy - h / 2, w, h], dom['viewport'])
        if not box[2] or not box[3]:
            continue
        best, best_iou = None, 0.0
        for n in leaves:
            iou = _iou_norm(box, n['bounds'])
            inside = (n['bounds'][0] <= box[0] + box[2] / 2 <= n['bounds'][0] + n['bounds'][2]
                      and n['bounds'][1] <= box[1] + box[3] / 2 <= n['bounds'][1] + n['bounds'][3])
            if (iou >= min_iou or (inside and iou >= min_iou / 3)) and iou > best_iou:
                best, best_iou = n, iou
        if best is not None:
            best['text'], best['role'], best['textSource'] = text, 'text', 'ocr'
            leaves.remove(best)
            filled += 1
        else:
            parent = [n for n in dom['nodes']
                      if n['bounds'][0] <= box[0] and n['bounds'][1] <= box[1]
                      and n['bounds'][0] + n['bounds'][2] >= box[0] + box[2] - 1e-6
                      and n['bounds'][1] + n['bounds'][3] >= box[1] + box[3] - 1e-6]
            depth = (min(n['depth'] for n in parent) + 1) if parent else 0
            dom['nodes'].append({'id': '', 'role': 'text', 'rawRole': 'other', 'text': text,
                                 'bounds': [round(v, 5) for v in box], 'depth': depth,
                                 'clickable': None, 'scrollable': False, 'leaf': True,
                                 'origin': 'ocr', 'textSource': 'ocr'})
            added += 1
    dom['nodeCount'] = len(dom['nodes'])
    dom['nodes'].sort(key=lambda n: (n['bounds'][1], n['bounds'][0]))
    dom['roles'] = dict(Counter(n['role'] for n in dom['nodes']))
    if filled or added:
        dom['capabilities']['text'] = 'ocr'
        dom['textSource'] = 'ocr'
    return filled, added


RECEIPT_TAG = '[INTERACTIVITY_RECEIPT'


def receipt_from_log(text, state=None):
    """从 logcat 文本里取某一状态的交互元素回执，返回 (回执 or None, 失败原因 or None)。

    页面脚本就绪后打印 `[INTERACTIVITY_RECEIPT] {json}`；元素较多时分片打印
    `[INTERACTIVITY_RECEIPT k/n] {json}`，每片都是完整 JSON、stateId 相同，各片的 elements 合并
    （不在字符中间切 JSON）。回执带 stateId 时只取与 state 相符的最后一条——logcat 窗口里可能
    残留此前状态的回执；回执不带 stateId 时无法归属，不采用。分片不齐或 JSON 损坏返回原因，
    不猜测补全。"""
    recs, parts = [], {}
    for line in (text or '').splitlines():
        i = line.find(RECEIPT_TAG)
        if i < 0:
            continue
        # 宿主会把每条 console.error 另记进监控通道（RuntimeMonitor*），回执 JSON 在那里是被转义的
        # 字符串。只认原始回执行，转述行不参与（否则「取最后一条」会取到转述行而解析失败）。
        if 'RuntimeMonitor' in line[:i]:
            continue
        m = re.match(r'\[INTERACTIVITY_RECEIPT(?: (\d+)/(\d+))?\]\s*(.*)$', line[i:])
        if not m:
            continue
        try:
            rec = json.loads(m.group(3))
        except ValueError:
            recs.append((None, 'RECEIPT_MALFORMED（JSON 解析失败）'))
            continue
        if not isinstance(rec, dict) or not isinstance(rec.get('elements'), list):
            recs.append((None, 'RECEIPT_MALFORMED（不是含 elements 数组的 JSON 对象）'))
            continue
        sid = rec.get('stateId')
        if state and sid is not None and sid != state:
            continue
        if not isinstance(sid, str) and sid is not None:
            recs.append((None, 'RECEIPT_MALFORMED'))
            continue
        if not m.group(1):
            parts.pop(sid, None)
            recs.append((rec, None))
            continue
        # Never complete a later sample using an old fragment of the same state.
        index, total = int(m.group(1)), int(m.group(2))
        if index == 1:
            parts[sid] = (total, [])
        count, group = parts.get(sid, (0, []))
        if (not 1 <= index <= total or total != count or index != len(group) + 1
                or type(rec.get('part', index)) is not int or rec.get('part', index) != index):
            parts.pop(sid, None)
            recs.append((None, 'RECEIPT_INCOMPLETE（分片序号无效）'))
            continue
        group.append(rec)
        if index < total:
            recs.append((None, 'RECEIPT_INCOMPLETE（分片不齐：%d/%d）' % (index, total)))
            continue
        parts.pop(sid, None)
        merged = dict(group[0])
        identity = ('viewport', 'coordinateSpace', 'captureSpace', 'rotation', 'rectFormat', 'unit', 'boundsUnit')
        if any(part.get(k) != merged.get(k) for part in group for k in identity):
            recs.append((None, 'RECEIPT_GEOMETRY_MISMATCH'))
            continue
        merged['elements'] = [e for part in group for e in part['elements']]
        recs.append((merged, None))
    # 倒序：同状态多条时取最后一条
    recs = list(reversed(recs))
    if state:
        recs = [r for r in recs if r[0] is None or r[0].get('stateId') == state
                or r[0].get('stateId') is None]
        if recs and recs[0][0] is not None and recs[0][0].get('stateId') is None:
            return None, 'RECEIPT_UNATTRIBUTED（回执缺少 stateId，无法归属到状态）'
    if not recs:
        return None, 'RECEIPT_NOT_FOUND（日志中没有该状态的交互元素回执）'
    return recs[0][0], recs[0][1]


def receipt_rect(receipt, rect, screen_wh):
    """Map one XYWH from the declared probe space to device pixels, before rounding."""
    screen = geometry.viewport(screen_wh)
    capture = receipt.get('captureSpace')
    destination = [0, 0, *screen]
    if capture is not None:
        capture = geometry.validate_space(capture)
        if capture['rawViewport'] != screen:
            raise ValueError('receipt rawViewport differs from device')
        destination = capture['contentBounds']
    rotation = receipt.get('rotation', 0)
    space = receipt.get('coordinateSpace', 'logical')
    unit = receipt.get('boundsUnit', receipt.get('unit'))
    allowed = {
        'device-px': ('px',), 'raw-screen': ('px',), 'app-content': ('px',),
        'normalized': ('ratio',), 'page-px': ('px', 'css-px'),
        'logical': ('logical', 'dp', 'vp', 'pt', 'css-px'),
        'PAGE_LOGICAL': ('logical', 'dp', 'vp', 'pt', 'css-px'),
    }
    if unit is not None and unit not in allowed.get(space, ()):
        raise ValueError('incompatible probe coordinateSpace and unit')
    if space in ('device-px', 'raw-screen'):
        if type(rotation) is not int or rotation:
            raise ValueError('device coordinates already include display rotation')
        return rect
    if space == 'normalized':
        viewport = [1, 1]
    elif space == 'app-content':
        viewport = destination[2:]
    elif space in ('page-px', 'PAGE_LOGICAL', 'logical'):
        viewport = receipt.get('viewport')
        if not viewport:
            raise ValueError('logical coordinates require viewport')
    else:
        raise ValueError('unsupported coordinateSpace: %s' % space)
    return geometry.map_rect(rect, viewport, destination, rotation=rotation)


def merge_interactivity_receipt(dom, receipt, min_iou=0.5):
    """交互元素回执回填：树通道不带可点击标记时，用运行时导出的「带点击处理的元素」回执补全。

    适用情形：目标端由自绘分发点击的渲染运行时渲染，系统层级导出里所有节点 clickable=false
    （capabilities.clickable='none-flagged'），但源码里确有点击绑定。
    receipt = {'source': '<回执来源说明>', 'coordinateSpace': 'device-px'|'normalized',
               'elements': [{'rect': [x, y, w, h], 'handler': 'tap'|'longpress', 'text': 可选}]}
    页面逻辑坐标须带 viewport；缺省按逻辑坐标处理。显式采集空间优先，禁止按数值大小猜测。
    每个元素与「非铺满」节点按 IoU 取最大者，IoU ≥ min_iou 才命中 → 该节点 clickable=True、
    clickableOrigin='receipt'、handler；无命中且元素带 text 时按文本精确匹配兜底。未命中只计数。
    命中 ≥ 1 时 capabilities.clickable 记 'receipt'（如实披露：可点击性来自回执，不是树通道）。
    返回 (命中数, 未命中数)。"""
    els = (receipt or {}).get('elements') or []
    space = (receipt or {}).get('coordinateSpace')
    if receipt and receipt.get('stateId', dom.get('stateId')) != dom.get('stateId'):
        raise ValueError('interactivity receipt belongs to another state')
    local = dom.get('coordinateSpace') == 'app-content'
    capture = (receipt or {}).get('captureSpace')
    if capture:
        capture = geometry.validate_space(capture)
        if local and capture['contentViewport'] != dom['viewport']:
            raise ValueError('interactivity receipt content viewport mismatch')
    elif local and space in ('device-px', 'raw-screen'):
        raise ValueError('raw receipt on content DOM requires captureSpace')
    cands = [n for n in dom['nodes'] if n['bounds'][2] * n['bounds'][3] < 0.99]
    # [page-origin offset] The page coordinate system of the receipt (page-px) differs from the tree's screen coordinate system by a
    # systematically shifted (host content band / alignPad). First do a small-range translation search with the overall best IoU (single
    # global offset, data-driven, no hardcoded constants), and only match after alignment; the offset is recorded in interactivitySource and disclosed.
    boxes = []
    for e in els:
        rect = e.get('rect')
        if not (rect and len(rect) == 4):
            boxes.append(None)
            continue
        rect = geometry.xywh(rect, receipt.get('rectFormat', 'xywh'))
        raw = receipt_rect(receipt, rect, capture['rawViewport'] if local and capture else dom['viewport'])
        if local and capture:
            raw = [raw[0] - capture['contentBounds'][0], raw[1] - capture['contentBounds'][1], *raw[2:]]
        boxes.append(_norm_bounds_box(raw, dom['viewport']))

    def _score(dx, dy):
        tot = 0.0
        for b in boxes:
            if b is None:
                continue
            box = [max(0.0, b[0] + dx), max(0.0, b[1] + dy), b[2], b[3]]
            tot += max((_iou_norm(box, n['bounds']) for n in cands), default=0.0)
        return tot

    off = (0.0, 0.0)
    if space == 'page-px' and not receipt.get('captureSpace') and any(b is not None for b in boxes):
        _rng = [i * 0.004 for i in range(-20, 21)]       # ±8% viewport, step 0.4%
        _best = _score(0.0, 0.0)
        for axis in (0, 1):
            cur = off
            for d in _rng:
                cand = (d, cur[1]) if axis == 0 else (cur[0], d)
                sc = _score(*cand)
                if sc > _best:
                    _best, off = sc, cand
    hit = miss = 0
    for e, b in zip(els, boxes):
        node = None
        if b is not None:
            box = [max(0.0, b[0] + off[0]), max(0.0, b[1] + off[1]), b[2], b[3]]
            best = max(((_iou_norm(box, n['bounds']), i, n) for i, n in enumerate(cands)),
                       key=lambda t: t[0], default=(0.0, -1, None))
            node = best[2] if best[0] >= min_iou else None
        if node is None and e.get('text'):
            node = next((n for n in cands if (n.get('text') or '') == e['text']), None)
        if node is None:
            miss += 1
            continue
        hit += 1
        node.update(clickable=True, clickableOrigin='receipt', handler=e.get('handler') or 'tap')
    if hit:
        dom['capabilities']['clickable'] = 'receipt'
        dom['interactivitySource'] = {'channel': 'receipt', 'source': (receipt or {}).get('source'),
                                      'matched': hit, 'unmatched': miss}
        if off != (0.0, 0.0):
            dom['interactivitySource']['pageOffsetApplied'] = [round(off[0], 4), round(off[1], 4)]
    return hit, miss


def _iou_norm(a, b):
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


ADAPTERS = {'uiautomator': from_uiautomator, 'runtime-tree': from_runtime_tree}


def load_dom(path):
    """读取统一冻结 schema（dom.json）；非统一格式时报错提示先经适配层。"""
    with open(path) as _f:
        d = load_evidence(_f.read())
    if (not isinstance(d, dict) or type(d.get('version')) is not int or d['version'] != 1
            or 'nodes' not in d or 'capabilities' not in d):
        raise SystemExit(f'{path}: 非统一 DOM 冻结格式——先经 dom_adapter.py 归一')
    return validate_dom(d, path)


def validate_dom(d, path='DOM'):
    """Use the same frozen geometry checks before publishing and after reading."""
    if (type(d.get('version')) is not int or d['version'] != 1 or not isinstance(d.get('capabilities'), dict)
            or d.get('rectFormat', 'xywh') != 'xywh' or d.get('unit', 'ratio') != 'ratio'
            or d.get('boundsUnit', 'ratio') != 'ratio'
            or d.get('coordinateSpace', 'raw-screen') not in ('raw-screen', 'app-content', 'normalized', 'device-px')):
        raise ValueError(f'{path}: expected normalized XYWH DOM bounds')
    geometry.viewport(d.get('viewport'))
    if not isinstance(d.get('nodes'), list) or not d['nodes']:
        raise ValueError(f'{path}: missing DOM nodes')
    for n in d['nodes']:
        if (not isinstance(n, dict) or n.get('rectFormat', 'xywh') != 'xywh'
                or n.get('boundsUnit', 'ratio') != 'ratio' or n.get('unit', 'ratio') != 'ratio'
                or n.get('coordinateSpace', d.get('coordinateSpace')) != d.get('coordinateSpace')):
            raise ValueError(f'{path}: conflicting DOM node geometry')
        x, y, w, h = geometry.xywh(n.get('bounds'))
        if min(x, y) < 0 or x + w > 1.00001 or y + h > 1.00001:
            raise ValueError(f'{path}: DOM bounds outside normalized viewport')
    return d


def _selftest():
    """语义角色归一 / 透明包装折叠 / 叶子像素推断 / OCR 回填 / text 能力如实记录。"""
    import tempfile
    from PIL import Image
    tmp = tempfile.mkdtemp(prefix='dom-adapter-selftest-')
    vp = (1000, 2000)
    src = ('<?xml version="1.0"?><hierarchy rotation="0">'
           '<node class="android.widget.FrameLayout" bounds="[0,0][1000,2000]">'
           '<node class="android.view.View" bounds="[0,0][1000,2000]">'          # 透明包装（应折叠）
           '<node class="android.widget.ScrollView" scrollable="true" bounds="[0,100][1000,1900]">'
           '<node class="android.widget.TextView" text="推荐" bounds="[20,120][200,200]"/>'
           '<node class="android.widget.TextView" text="" bounds="[20,220][200,300]"/>'   # 空文本→container
           '<node class="android.widget.ImageView" bounds="[20,320][400,700]"/>'
           '</node></node></node></hierarchy>')
    tgt = ('<?xml version="1.0"?><hierarchy rotation="0">'
           '<node class="android.view.View" bounds="[0,0][1000,2000]">'
           '<node class="android.view.View" bounds="[0,100][1000,1900]">'
           '<node class="android.view.View" bounds="[20,120][200,200]"/>'          # 无文本（部分运行时）
           '<node class="android.view.View" bounds="[20,220][200,300]"/>'
           '<node class="android.view.View" bounds="[20,320][400,700]"/>'
           '</node></node></hierarchy>')
    fa, fb = os.path.join(tmp, 'a.xml'), os.path.join(tmp, 'b.xml')
    open(fa, 'w', encoding='utf-8').write(src)
    open(fb, 'w', encoding='utf-8').write(tgt)
    png = os.path.join(tmp, 'b.png')
    im = Image.new('RGB', vp, (255, 255, 255))
    px = im.load()
    for y in range(320, 700):                                   # 图片区域：彩色渐变
        for x in range(20, 400):
            px[x, y] = ((x * 7) % 256, (y * 3) % 256, 128)
    im.save(png)
    da = from_uiautomator(fa, 'st', vp, 'source')
    db = from_uiautomator(fb, 'st', vp, 'target')
    problems = []
    if len(da['nodes']) != 4:                                   # 根+同界透明包装折叠为 1 层 → scroll + 3 子
        problems.append('透明包装未折叠：%d' % len(da['nodes']))
    if [n['role'] for n in sorted(da['nodes'], key=lambda n: n['bounds'][1])] != \
            ['scrollable', 'text', 'container', 'image']:
        problems.append('源端语义角色错误：%s' % [n['role'] for n in da['nodes']])
    if da['capabilities']['text'] is not True or db['capabilities']['text'] is not False:
        problems.append('capabilities.text 未如实记录：%s / %s' % (da['capabilities'], db['capabilities']))
    if any(n['role'] not in SEMANTIC_ROLES for n in da['nodes'] + db['nodes']):
        problems.append('存在非语义角色')
    if any(n.get('rawRole') != n['role'] for n in da['nodes'] if n['role'] == 'container'):
        pass                                                    # rawRole 保留引擎角色供排查
    n_inf = infer_images(db, png, min_colors=200, min_side_px=32)
    if n_inf != 1:
        problems.append('叶子像素推断应识别 1 个图片，实得 %d' % n_inf)
    filled, added = merge_ocr_text(db, [('推荐', 110, 160, 160, 60), ('更多', 500, 160, 100, 50)])
    if filled != 1 or added != 1:
        problems.append('OCR 回填 filled/added 应为 1/1，实得 %d/%d' % (filled, added))
    if db['capabilities']['text'] != 'ocr' or db['textSource'] != 'ocr':
        problems.append('OCR 回填后 text 能力应记 ocr')
    texts = sorted(n['text'] for n in db['nodes'] if n.get('text'))
    if texts != ['推荐', '更多'] or any(n['role'] != 'text' for n in db['nodes'] if n.get('text')):
        problems.append('OCR 文本节点错误：%s' % texts)
    if any(n.get('origin') != 'ocr' for n in db['nodes'] if n.get('text') == '更多'):
        problems.append('新增 OCR 节点应标 origin=ocr')
    # 可点击能力如实记录：无节点被标 clickable → 'none-flagged'（不再一律记 True）
    if da['capabilities']['clickable'] != 'none-flagged':
        problems.append('无点击节点时 clickable 能力应记 none-flagged：%s' % da['capabilities'])
    # 交互元素回执回填：设备像素矩形命中节点 → clickable + 来源回执；无命中只计数；文本兜底
    img = next(n for n in db['nodes'] if n['role'] == 'image')
    receipt = {'source': 'selftest', 'coordinateSpace': 'device-px',
               'elements': [{'rect': [20, 320, 380, 380], 'handler': 'tap'},
                            {'rect': [800, 1800, 100, 100], 'handler': 'tap'},
                            {'text': '推荐', 'handler': 'longpress'}]}
    hit, miss = merge_interactivity_receipt(db, receipt)
    if (hit, miss) != (2, 1):
        problems.append('交互元素回执命中/未命中应为 2/1，实得 %d/%d' % (hit, miss))
    if not img.get('clickable') or img.get('clickableOrigin') != 'receipt' or img.get('handler') != 'tap':
        problems.append('回执命中的节点应标 clickable + clickableOrigin=receipt')
    if db['capabilities']['clickable'] != 'receipt' or db.get('interactivitySource', {}).get('matched') != 2:
        problems.append('回填后 clickable 能力应记 receipt：%s' % db['capabilities'])
    if problems:
        print('SELF-TEST FAILED')
        for x in problems:
            print(' -', x)
        return 1
    print('SELF-TEST PASS（语义角色 text/image/scrollable/container + 透明包装折叠 + 空文本归容器 + '
          'capabilities.text 如实记录 + 叶子像素推断 + OCR 文本回填（补文本/新增节点））')
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--input')
    ap.add_argument('--format', choices=sorted(ADAPTERS))
    ap.add_argument('--state')
    ap.add_argument('--output')
    ap.add_argument('--viewport', default='1080x2400', help='宽x高，x 分隔（如 1080x2400）')
    ap.add_argument('--engine', default=None)
    ap.add_argument('--dom', help='已归一的 dom.json：只做交互元素回执回填（不重新适配原始树）')
    ap.add_argument('--interactivity', help='交互元素回执 json（见 merge_interactivity_receipt）')
    args = ap.parse_args()
    if args.self_test:
        return _selftest()
    if args.dom:
        if not (args.interactivity and args.output):
            ap.error('--dom 需要同时给出 --interactivity 与 --output')
        dom = load_dom(args.dom)
        hit, miss = merge_interactivity_receipt(dom, _load_json(args.interactivity))
        _write_dom(dom, args.output)
        print(f'interactivity receipt: matched {hit} / unmatched {miss}; '
              f'capabilities.clickable={dom["capabilities"]["clickable"]}')
        return 0
    if not (args.input and args.output and args.format and args.state):
        ap.error('需要 --input/--format/--state/--output（或 --self-test）')
    viewport = tuple(int(x) for x in args.viewport.split('x'))
    engine = args.engine or args.format
    dom = ADAPTERS[args.format](args.input, args.state, viewport, engine)
    if args.interactivity:
        hit, miss = merge_interactivity_receipt(dom, _load_json(args.interactivity))
        print(f'interactivity receipt: matched {hit} / unmatched {miss}')
    _write_dom(dom, args.output)
    from collections import Counter
    print(f'{args.state}: {dom["nodeCount"]} nodes '
          f'({json.dumps(dict(Counter(n["role"] for n in dom["nodes"])), ensure_ascii=False)}) '
          f'caps={dom["capabilities"]}')


def _load_json(path):
    with open(path) as _f:
        return json.load(_f)


def _write_dom(dom, path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, 'w') as _f:
        json.dump(dom, _f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    sys.exit(main())
