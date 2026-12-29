#!/usr/bin/env node
'use strict'
const fs = require('node:fs')
const path = require('node:path')
const {spawnSync} = require('node:child_process')
const join = path.join

function inventory(root) {
  const entries = []
  for (const name of fs.readdirSync(root).sort()) {
    if (name === '__pycache__' || name === '.DS_Store') continue
    const file = join(root, name)
    const info = fs.lstatSync(file)
    if (info.isDirectory()) entries.push(...inventory(file).map(f => join(name, f)))
    else if (info.isFile()) entries.push(name)
    else throw Error('Unsupported entry ' + file)
  }
  return entries
}

function main([command, ...args]) {
  if (!['doctor','install'].includes(command) || (args.length && (args.length !== 2 || args[0] !== '--dest' || !args[1])))
    throw Error('Usage: x2x-skills doctor|install [--dest DIR]')
  const dest = path.resolve(args[1] || '.agents/skills')
  const pkg = require('../package.json')
  const dep = '@winson_ai/x2x-eval'
  const manifest = require.resolve(dep + '/package.json')
  const evaluator = require(manifest)
  if (evaluator.name !== dep || evaluator.version !== pkg.dependencies[dep]) throw Error('Incompatible x2x-eval')
  const root = join(__dirname, '../x2x-migration')
  const skills = fs.readdirSync(root).filter(n => n.startsWith('x2x-')).map(n => join(root,n))
  if (skills.length !== 13) throw Error('Incomplete x2x-migration')
  for (const name of ['x2x-capture','x2x-eval']) skills.push(join(path.dirname(manifest),name))
  const engine = join(root,'x2x-migration-orchestrator/scripts')
  const evalScripts = join(skills.at(-1),'scripts')
  for (const file of [join(engine,'x2x.py'),join(engine,'migration_loop.py'),join(engine,'workflow_evaluation.py'),
                      join(engine,'runtime_readiness.py'),join(engine,'candidate_set.py'),join(engine,'application_probe.py'),join(skills.at(-2),'scripts/probe_session.py'),
                      join(engine,'motion_attribution.py'),join(engine,'candidate_repair.py'),join(engine,'timing_evidence.py'),
                      join(root,'x2x-knowledge-manager/knowledge/index.json'),join(evalScripts,'evaluation_adapter.py'),
                      join(skills.at(-2),'scripts/capture.py')])
    if (!fs.statSync(file).size) throw Error('Missing runtime asset ' + file)
  for (const name of ['workflow_contract.py','metric_contract.py'])
    if (!fs.readFileSync(join(engine,name)).equals(fs.readFileSync(join(evalScripts,name))))
      throw Error('Incompatible evaluation contract ' + name)
  const pending = []
  for (const src of skills) {
    const name = path.basename(src)
    const target = join(dest,name)
    const marker = fs.readFileSync(join(src,'SKILL.md'),'utf8').split('---')[1]
    if (!marker || !new RegExp('^name:\\s*["\']?' + name + '["\']?\\s*$','m').test(marker))
      throw Error('Invalid skill ' + name)
    const files = inventory(src)
    const existing = fs.lstatSync(target,{throwIfNoEntry:false})
    if (!existing) pending.push({src,target,files})
    else if (!existing.isDirectory() || JSON.stringify(inventory(target)) !== JSON.stringify(files) ||
             files.some(f => !fs.readFileSync(join(src,f)).equals(fs.readFileSync(join(target,f)))))
      throw Error('Refusing to replace ' + target)
  }
  const probe = spawnSync(process.env.PYTHON || 'python3',
    ['-B',join(skills.at(-1),'scripts/workflow_adapter.py'),'--describe'],{encoding:'utf8',timeout:15000})
  if (probe.status !== 0 || JSON.parse(probe.stdout).protocol !== 'x2x.workflow-evaluation')
    throw Error('Check Python and x2x-eval workflow adapter')
  if (command === 'install') {
    fs.mkdirSync(dest,{recursive:true})
    for (const {src,target,files} of pending) {
      fs.mkdirSync(target)
      for (const file of files) {
        fs.mkdirSync(path.dirname(join(target,file)),{recursive:true})
        fs.copyFileSync(join(src,file),join(target,file),fs.constants.COPYFILE_EXCL)
      }
    }
  }
  console.log(JSON.stringify({dest,skills:skills.map(p=>path.basename(p)),missing:command==='install'?[]:pending.map(p=>path.basename(p.src))}))
  if (command==='doctor' && pending.length) process.exitCode=1
}
try { main(process.argv.slice(2)) } catch (e) { console.error(e.message); process.exitCode=1 }
