const fs = require('node:fs');
const path = require('node:path');
const req = JSON.parse(fs.readFileSync(0, 'utf8'));
const file = path.join(req.target, 'price.js');
const src = fs.readFileSync(file, 'utf8');
const out = {ok:true};
const stage = req.role.split('.')[1];
if (stage === 'build') {
  new (require('node:vm').Script)(src);
  out.evidence = 'vm.Script compiled';
} else {
  const {payable} = require(file);
  if (stage === 'run') out.evidence = {startupValue: payable(0,0,0)};
  if (stage === 'analyze') {
    if (typeof payable !== 'function') throw new Error('missing function');
    out.anchors = Object.fromEntries(Object.keys(req.mapping).map(id => [id,{file:'price.js',symbol:'payable'}]));
  }
  if (stage === 'observe') {
    const c = req.case;
    const api = payable.toString().match(/\(([^)]*)\)/)[1].split(',').map(x=>x.trim());
    const args = api.map(k=>c.input[k]);
    Object.assign(out,{id:c.id, consumedInput:Object.fromEntries(api.map((k,i)=>[k,args[i]])),
      actions:['payable'], observations:{logic:payable(...args),api}});
  }
}
console.log(JSON.stringify(out));
