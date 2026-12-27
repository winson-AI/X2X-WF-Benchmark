#!/usr/bin/env python3
"""评估粒度拆分发现器（三层评估单元；methodology §6 粒度口径）。

用法：discover_units.py --config eval-config.json [--manual units-manual.json]
      [--output outputRoot/units.json]

遵从设计准则发现三层对比对象：
  component 组件/卡片（最小粒度）
    - extracted：从源工程抽取（src/pages/**/components 组件清单 + 卡型启发）
    - manual：人工输入补充（抽取盲区：动态渲染/组合卡片）
    - 对齐方式：anchor（OCR 锚文本定位）或 region（归一化矩形）；抽取单元
      只证明"源端存在该组件"，区域可由 anchor/人工补——不虚构区域
  floor 楼层/大组件（中颗粒）
    - config units.floors 声明：unitId + 绑定回放状态 + region/anchor
    - 数据由回放录制设计（冻结包按楼层状态下发）
  page 完整页面（完整对象）
    - stateMatrix 逐页聚合，数据由回放录制设置

分母口径：组件层分母=抽取∪人工（不缩水）；楼层/页面分母=声明集。
"""
import argparse
import json
import os
import re

import eval_lib as L

COMPONENT_DIR_RE = re.compile(r'src/pages/(.+)/components/(.+)\.(tsx|ts|html)$')
CARD_HINT = re.compile(r'(Card|Item|Cell|Tile|Module|Floor|Banner|Entry|Block)', re.I)


def discover_components(project):
    """源工程组件抽取：pages/**/components 下每个组件文件 = 组件单元候选。

    卡型启发：文件名含 Card/Item/... 归 card 类（byCardType 加权键）；
    其余归 component 类。证据=源文件相对路径（含引用计数）。"""
    units = []
    if not os.path.isdir(project):
        return units
    refs = {}
    for root, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in ('node_modules', 'dist', 'build', '.git')]
        for name in files:
            if name.endswith(('.tsx', '.ts', '.html')):
                path = os.path.join(root, name)
                rel = os.path.relpath(path, project).replace(os.sep, '/')
                m = COMPONENT_DIR_RE.search(rel)
                if not m:
                    continue
                unit_id = f'comp:{m.group(2)}'
                refs.setdefault(unit_id, set()).add(rel)
                units.append({
                    'unitId': unit_id, 'level': 'component', 'discovery': 'extracted',
                    'page': m.group(1),
                    'cardType': 'card' if CARD_HINT.search(m.group(2)) else 'component',
                    'sourceEvidence': sorted(refs[unit_id]),
                })
    # 去重（同名组件多文件保留全部证据）
    merged = {}
    for u in units:
        if u['unitId'] in merged:
            merged[u['unitId']]['sourceEvidence'] = sorted(
                set(merged[u['unitId']]['sourceEvidence']) | set(u['sourceEvidence']))
        else:
            merged[u['unitId']] = u
    return list(merged.values())


def floors_from_config(cfg):
    """楼层单元：config units.floors 声明（回放录制设计的楼层状态绑定）。"""
    out = []
    for f in (cfg.get('units') or {}).get('floors', []):
        if not f.get('unitId') or not f.get('state'):
            raise SystemExit(f'units.floors 声明缺 unitId/state: {f}')
        out.append({'unitId': f['unitId'], 'level': 'floor', 'discovery': 'config',
                    'state': f['state'],
                    'region': f.get('region') or None, 'anchor': f.get('anchor'),
                    'cardType': f.get('cardType') or 'floor'})
    return out


def pages_from_config(cfg):
    """页面单元：stateMatrix 逐页聚合（完整页面对象）。"""
    by_page = {}
    for s in cfg['stateMatrix']:
        by_page.setdefault(s['page'], []).append(s['state'])
    return [{'unitId': f'page:{p}', 'level': 'page', 'discovery': 'config',
             'page': p, 'states': states, 'cardType': 'page'}
            for p, states in sorted(by_page.items())]


def apply_manual(units, manual_path):
    """人工输入：add 补盲区（动态渲染/组合卡片）、note 补区域、remove 剔除需理由。"""
    if not manual_path or not os.path.exists(manual_path):
        return units, []
    manual = json.load(open(manual_path))
    by_id = {u['unitId']: u for u in units}
    removed = []
    for rid in manual.get('remove', []):
        if rid in by_id:
            removed.append(rid)
            del by_id[rid]
    for u in manual.get('add', []):
        if not u.get('unitId') or u.get('level') != 'component':
            raise SystemExit(f'manual.add 仅支持 component 级补充: {u}')
        entry = dict(u)
        entry['discovery'] = 'manual'
        by_id[entry['unitId']] = entry
    for patch in manual.get('note', []):
        uid = patch.get('unitId')
        if uid in by_id:
            by_id[uid].update({k: v for k, v in patch.items() if k != 'unitId'})
    return list(by_id.values()), removed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    ap.add_argument('--manual', default=None, help='人工输入 units-manual.json')
    ap.add_argument('--output', default=None)
    args = ap.parse_args()
    cfg = L.load_config(args.config)
    dirs = L.out_dirs(cfg)
    project = cfg['ends']['source']['project']

    units = (discover_components(project) + floors_from_config(cfg)
             + pages_from_config(cfg))
    units, removed = apply_manual(units, args.manual)
    out = {
        'version': 1,
        'granularity': ['component', 'floor', 'page'],
        'counts': {lv: sum(1 for u in units if u['level'] == lv)
                   for lv in ('component', 'floor', 'page')},
        'removedByManual': removed,
        'note': ('组件层分母=抽取∪人工（anchor/region 定区域，不虚构）；楼层层'
                 '绑定回放状态（数据由冻结包下发）；页面层=状态矩阵聚合'),
        'units': sorted(units, key=lambda u: (u['level'], u['unitId'])),
    }
    path = args.output or f'{dirs["root"]}/units.json'
    json.dump(out, open(path, 'w'), ensure_ascii=False, indent=1)
    print(f'component={out["counts"]["component"]} floor={out["counts"]["floor"]} '
          f'page={out["counts"]["page"]} -> {path}')


if __name__ == '__main__':
    main()
