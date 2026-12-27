#!/usr/bin/env python3
"""楼层/页面粒度单元。

从冻结包的真实组合数据（各 functionId 响应里的完整楼层/组件组合对象）派生楼层单元：
  - 楼层 = 一个完整的楼层组合数据（不是页面截图裁剪），来源 frozen:<requestId>#<jsonPath>
  - 直接注入：同一份组合 mock 注入双端隔离宿主，同一 hash；不得直接截图
  - 对齐规格：视口/状态栏/边缘对齐/scroll 偏移/设计宽度，逐项披露
  - UI 维度指标：楼层层 S_pixel / S_state / S_pixel_state 与页面层同口径

本脚本只产出**代码级/数据级分母**与对齐规格；楼层完整截图由 P2 双端隔离宿主渲染后回填，
未渲染者一律 N/A 留分母，不编造、不裁剪。

用法：floor_units.py --config <C>/eval-config.json
输出：<outputRoot>/metrics/floor-units.json
"""
import argparse
import hashlib
import json
import os
import sys

import pixel_scoring as PS


def log(m):
    print(f'[floor_units] {m}', file=sys.stderr, flush=True)


def lj(p):
    with open(p) as f:
        return json.load(f)


def sha(o):
    return hashlib.sha256(json.dumps(o, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--config', required=True)
    args = ap.parse_args()
    cfg = lj(args.config)
    contract = cfg['dataContract']
    data_path = contract.get('compositionPath', '')
    out_root = cfg['run']['outputRoot']
    bundle_path = contract.get('frozenBundle') or contract['bundle']
    b = lj(os.path.join(bundle_path, 'bundle.json'))

    floors = []
    for st in b.get('states', []):
        for r in st.get('requests', []):
            rid = r['requestId']
            p = r['request'].get('parameters', {})
            fid = p.get('functionId') or rid
            raw = open(os.path.join(bundle_path, 'bytes', r['response']['sha256']),
                       encoding='utf-8', errors='replace').read()
            try:
                d = json.loads(raw)
            except json.JSONDecodeError:
                continue
            inner = d
            for key in data_path.split('.') if data_path else ():
                inner = inner.get(key) if isinstance(inner, dict) else None
            path = '$.' + data_path if data_path else '$'
            # 完整楼层/组合数据：顶层 dict 或 list 作为一个楼层组合体
            if isinstance(inner, dict):
                groups = [(k, v) for k, v in inner.items()
                          if isinstance(v, list) and v and isinstance(v[0], dict)]
                floor_data = {'composition': inner,
                              'listGroups': {k: len(v) for k, v in groups}}
                comp_count = sum(len(v) for _k, v in groups)
            elif isinstance(inner, list):
                floor_data = {'composition': inner}
                comp_count = len(inner)
            else:
                continue
            floors.append({
                'floorId': f'floor:{fid}', 'functionId': fid,
                'provenance': f'frozen:{rid}#{path}',
                'granularity': 'floor',
                'mockHash': sha(floor_data),
                'componentCount': comp_count,
                'compositionBytes': len(json.dumps(floor_data, ensure_ascii=False)),
                'injection': {'mode': 'direct-injection', 'sameDataBothEnds': True,
                              'sourceHost': cfg['ends']['source'].get('probeRoot'),
                              'targetHost': cfg['ends']['target'].get('probeRoot'),
                              'failClosed': True,
                              'note': '同一份楼层组合 mock 双端注入同一 hash；不得用页面截图裁剪'},
                # 边缘对齐规格（宿主校准为待执行项，逐项披露）
                'alignment': {
                    'viewport': contract.get('viewport'),
                    'designWidthRx': contract.get('designWidth'),
                    'statusBarMask': contract.get('statusBarMask'),
                    'edgeAlignment': '楼层上/下边缘与双端宿主同 y 起点对齐后比较（需 scroll offset 归零）',
                    'scrollOffset': 0,
                    'method': '完整楼层组合数据注入 → 双端独立渲染 → 楼层完整截图边缘对齐 → 像素/布局/状态分',
                    'status': 'SPEC_ONLY（P2 楼层隔离宿主渲染与对齐尚未执行，留分母 N/A）',
                },
                'renderStatus': 'N/A',
                'renderStatusReason': '楼层隔离宿主的完整组合渲染 + 边缘对齐截图未采集，禁止用整页截图裁剪冒充',
                'S_pixel': None, 'S_state': None, 'S_pixel_state': None,
                'capturePaths': {
                    'source': f"captures/floors/{fid}/source.png",
                    'target': f"captures/floors/{fid}/target.png",
                },
            })

    # 页面层（全屏聚合）—— 与 ui_scores.page 对应，作为页面锚点说明
    page = {
        'pageId': 'page:' + str(b['states'][0]['stateId']) if b.get('states') else None, 'granularity': 'page',
        'stateId': b['states'][0]['stateId'] if b.get('states') else None,
        'compositionFrom': f'frozen bundle ({len(floors)} 楼层组合)',
        'injection': '整页状态由冻结包同数据下发（源真实录制 / 目标 fail-closed 回放）',
        'alignment': {'viewport': contract.get('viewport'),
                      'scrollOffset': 0,
                      'method': '双端全屏全页真实截图对齐比较（非独立组件渲染效果）'},
        'note': '页面层=状态矩阵聚合；源端真实全页截图与（若成功）目标端回放全页截图在 ui-scores.json/page 计分',
    }

    out = {
        'version': 1, 'round': cfg['run'].get('id'), 'granularity': ['floor', 'page'],
        'denominatorLabel': cfg['run'].get('denominatorLabel', 'frozen'),
        'method': 'floors from real frozen composition data (direct injection, no screenshot cropping)',
        'floorCount': len(floors),
        'floors': floors, 'page': page,
        'uiMetricsSpec': {
            'S_pixel': PS.formula(PS.weights(cfg)),
            'S_state': 'mean(eventUi)', 'S_pixel_state': 'S_pixel × S_state',
            'layout': '楼层完整截图边缘对齐后的布局分（待 P2 采集）',
        },
        'note': '楼层/页面锚点：完整组合数据、直接注入、对齐规格、UI 指标口径齐全；'
                '功能维度仍为独立必要评估（见功能板块），不与 UI 加权。'
                '所有楼层渲染未执行 → N/A 留分母。',
    }
    outp = os.path.join(out_root, 'metrics', 'floor-units.json')
    os.makedirs(os.path.dirname(outp), exist_ok=True)
    with open(outp, 'w') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({'floorCount': len(floors),
                      'floorIds': [f['floorId'] for f in floors],
                      'page': page['pageId']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
