// 通用 TS/MTS ESM loader：用工程内 esbuild 把 .ts/.mts/.cts 即时转译为 ESM，
// 让 Node（含不支持 --experimental-strip-types 的旧版本，如 Node 20）能直接跑 .mts/.ts 测试。
//
// 用法（esbuild 解析顺序：--esbuild 显式路径 > NODE_ESBUILD_PATH 环境变量 > 被测工程
//       node_modules（默认取 cwd）> 向上逐级查找 node_modules）：
//   node --loader /abs/path/to/ts_esbuild_loader.mjs <test.mts>
//   NODE_ESBUILD_PATH=/proj/node_modules/esbuild/lib/main.js node --loader <loader> test.mts
//   node --loader <loader> --esbuild /proj/node_modules/esbuild/lib/main.js test.mts
//
// 说明：Node 20.6+ 推荐 --import，但 --loader 仍兼容；本 loader 仅转译 TS，不做类型检查
// （类型错误不阻断机械测试执行，与 esbuild 语义一致）。
import { pathToFileURL, fileURLToPath } from 'node:url';
import { readFile } from 'node:fs/promises';
import { createRequire } from 'node:module';
import path from 'node:path';
import fs from 'node:fs';

const TS_EXT = new Set(['.ts', '.mts', '.cts']);
const here = path.dirname(fileURLToPath(import.meta.url));

function resolveEsbuild() {
  // 1) 命令行 --esbuild（loader 参数透传不易，主要走环境变量）
  if (process.env.NODE_ESBUILD_PATH && fs.existsSync(process.env.NODE_ESBUILD_PATH)) {
    return process.env.NODE_ESBUILD_PATH;
  }
  const require = createRequire(path.join(process.cwd(), 'noop.js'));
  // 2) 被测工程 node_modules（cwd 起，逐级向上）
  let dir = process.cwd();
  for (let i = 0; i < 12; i++) {
    const candidate = path.join(dir, 'node_modules', 'esbuild', 'lib', 'main.js');
    if (fs.existsSync(candidate)) return candidate;
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  // 3) 技能自身或同级 node_modules（兜底）
  for (const base of [here, path.join(here, '..'), process.cwd()]) {
    try {
      return require.resolve('esbuild', { paths: [base] });
    } catch {}
  }
  throw new Error(
    'ts_esbuild_loader: 找不到 esbuild。请在被测工程安装 esbuild，或设置 NODE_ESBUILD_PATH 指向 esbuild/lib/main.js');
}

const { transform } = await import(pathToFileURL(resolveEsbuild()).href);

export async function resolve(specifier, context, nextResolve) {
  if (specifier.startsWith('.') || specifier.startsWith('/') || specifier.startsWith('file:')) {
    const parentURL = context.parentURL || pathToFileURL(path.join(process.cwd(), '/')).href;
    const base = fileURLToPath(new URL(specifier, parentURL));
    const candidates = [base];
    if (!path.extname(base)) {
      candidates.push(base + '.ts', base + '.mts', base + '.cts',
        path.join(base, 'index.ts'), path.join(base, 'index.mts'));
    }
    for (const c of candidates) {
      try {
        await readFile(c);
        return { url: pathToFileURL(c).href, shortCircuit: true };
      } catch {}
    }
  }
  return nextResolve(specifier, context);
}

export async function load(url, context, nextLoad) {
  if (url.startsWith('file:')) {
    const filePath = fileURLToPath(url);
    const ext = path.extname(filePath);
    if (TS_EXT.has(ext)) {
      const source = await readFile(filePath, 'utf8');
      const result = await transform(source, {
        loader: ext === '.cts' ? 'cts' : 'ts',
        format: 'esm',
        target: 'es2022',
        sourcemap: 'inline',
      });
      return { format: 'module', source: result.code, shortCircuit: true };
    }
  }
  return nextLoad(url, context);
}
