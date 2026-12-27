#!/usr/bin/env node
/**
 * 组件引用完整性机审（静态 structure 客观锚点，S0/T0 阶段通用）。
 *
 * 为什么需要：ui_analysis_gate 只校验摘要 JSON 自洽，不校验「摘要里声称存在的组件」
 * 在真实工程里能否被解析。跨引擎迁移最常见的
 * 静态故障是 usingComponents 指向不存在/拼错/漏文件的路径，运行期表现为组件不渲染（空白壳）。
 * 本脚本零依赖、纯 Node，可在没有设备的静态轮直接给出 0 悬空的客观证据，作为 code-fidelity
 * structure 子分与 S0 分母可信度的锚点。
 *
 * 扫描给定目录下所有组件描述 JSON（index.json、app.json 等），
 * 解析 usingComponents 的每个引用：
 *   - 裸包名/别名（@scope/... 或非 ./ ../ 开头）→ external（不判悬空，只登记）
 *   - 相对路径 → 按可解析候选扩展名逐一核验，找不到即 missing（退出码 2）
 *
 * 用法：
 *   node check_component_refs.cjs --root <工程组件目录> [--ext html,wxml,js,ts,json]
 *        [--key usingComponents] [--out <回执.json>]
 *   node check_component_refs.cjs --root /path/to/src/pages/sample --out receipts/refs.json
 * 退出码：0=内部引用全部可解析（允许有外部包引用）；2=存在悬空内部引用；1=运行错误。
 */
'use strict';
const fs = require('fs');
const path = require('path');

function parseArgs(argv) {
  const args = { ext: 'html,wxml,js,ts,json', key: 'usingComponents' };
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--root') args.root = argv[++i];
    else if (a === '--ext') args.ext = argv[++i];
    else if (a === '--key') args.key = argv[++i];
    else if (a === '--out') args.out = argv[++i];
    else if (a === '--help' || a === '-h') args.help = true;
  }
  return args;
}

function walk(dir) {
  const out = [];
  for (const name of fs.readdirSync(dir)) {
    if (name === 'node_modules' || name.startsWith('.')) continue;
    const p = path.join(dir, name);
    const st = fs.statSync(p);
    if (st.isDirectory()) out.push(...walk(p));
    else if (name.endsWith('.json')) out.push(p);
  }
  return out;
}

function main() {
  const args = parseArgs(process.argv);
  if (args.help || !args.root) {
    process.stderr.write('用法: node check_component_refs.cjs --root <dir> [--ext html,...] [--key usingComponents] [--out json]\n');
    process.exit(args.help ? 0 : 1);
  }
  const root = path.resolve(args.root);
  if (!fs.existsSync(root)) {
    process.stderr.write('root 不存在: ' + root + '\n');
    process.exit(1);
  }
  const resolveExt = args.ext.split(',').map((s) => s.trim()).filter(Boolean);
  const jsonFiles = walk(root);
  let total = 0;
  const missing = [];
  const external = [];
  const rows = [];
  const parseErrors = [];

  for (const jsonPath of jsonFiles) {
    let cfg;
    try {
      cfg = JSON.parse(fs.readFileSync(jsonPath, 'utf8'));
    } catch (e) {
      parseErrors.push({ file: path.relative(root, jsonPath), error: e.message });
      continue;
    }
    const refs = cfg[args.key] || {};
    if (typeof refs !== 'object' || refs === null) continue;
    const dir = path.dirname(jsonPath);
    for (const [tag, ref] of Object.entries(refs)) {
      if (typeof ref !== 'string') continue;
      total += 1;
      if (!ref.startsWith('.')) {
        external.push({ from: path.relative(root, jsonPath), tag, ref });
        continue;
      }
      const base = path.resolve(dir, ref);
      const candidates = [
        ...resolveExt.map((e) => base + '.' + e),
        ...resolveExt.map((e) => path.join(base, 'index.' + e)),
      ];
      const ok = candidates.some((c) => fs.existsSync(c));
      rows.push({ tag, resolved: ok, ref, from: path.relative(root, jsonPath) });
      if (!ok) missing.push({ from: path.relative(root, jsonPath), tag, ref, tried: candidates.map((c) => path.relative(root, c)) });
    }
  }

  const internal = rows.length;
  const resolved = rows.filter((r) => r.resolved).length;
  const doc = {
    contract: 'component-refs-audit-v1',
    generatedAt: new Date().toISOString(),
    root,
    componentJsonCount: jsonFiles.length,
    refKey: args.key,
    totalRefs: total,
    internalRefs: internal,
    internalResolved: resolved,
    internalUnresolved: internal - resolved,
    externalPackageRefs: external.length,
    externalSamples: external.slice(0, 20),
    jsonParseErrors: parseErrors,
    missing,
  };
  const text = JSON.stringify(doc, null, 2);
  if (args.out) {
    fs.mkdirSync(path.dirname(path.resolve(args.out)), { recursive: true });
    fs.writeFileSync(args.out, text);
  }
  process.stdout.write(text + '\n');
  process.exit(missing.length || parseErrors.length ? 2 : 0);
}

main();
