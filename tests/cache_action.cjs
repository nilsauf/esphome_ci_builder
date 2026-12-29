'use strict';
// Exercise the JS entrypoints using a temporary checkout fixture, including
// the same environment variable names used by the GitHub Actions toolkit.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const run = require('../.github/actions/remote/cache.cjs');
const temp = fs.mkdtempSync(path.join(process.cwd(), 'esp-cache-test-'));
const cwd = process.cwd();
try {
  process.chdir(temp);
  for (const mode of ['restore','save']) {
    const dir = path.join('.actions-cache',mode);
    fs.mkdirSync(dir,{recursive:true});
    const dist = path.join('.actions-cache','dist',mode+'-only');
    fs.mkdirSync(dist,{recursive:true});
    fs.writeFileSync(path.join(dir,'action.yml'),
       "runs:\n  using: 'node24'\n  main: '../dist/"+mode+"-only/index.js'\n");
    fs.writeFileSync(path.join(dist,'index.js'),
      'const e = process.env; require("node:fs").writeFileSync("result",JSON.stringify([e.INPUT_PATH,e.INPUT_KEY,e["INPUT_RESTORE-KEYS"]]))');
    for (const kind of ['objects','tools']) {
      const prefix = 'esp-v3-' + [24,64,32,64].map(n=>'a'.repeat(n)).join('-')+'-'+kind+'-';
      const key = prefix + '42-1-' + 'b'.repeat(16);
      const file = path.join(temp,kind+'.enc');
      assert.equal(run(mode,file,key,prefix),0);
      assert.deepEqual(JSON.parse(fs.readFileSync('result')), [file,key,mode==='restore'?prefix:null]);
      assert.throws(()=>run(mode,file,key,'esp-v3-'));
    }
  }
  console.log('Per-YAML cache entrypoints OK');
} finally {
  process.chdir(cwd);
  fs.rmSync(temp,{recursive:true,force:true});
}
