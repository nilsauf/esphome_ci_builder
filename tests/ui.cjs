// Exercise the script with an in-memory DOM, with no external service calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('bridge/index.html', 'utf8');
const els = Object.fromEntries([...html.matchAll(/id="(\w+)"/g)].map(([,id]) =>
  [id,{classList:{toggle(){}},replaceChildren(){},add(){}}]));
const s = {repo:'user/esp',csrf:'sample',active:false,ready:false,paired:false,
  stopping:false,links:0,message:'Bereit',lan:true,receiver:'Bitte koppeln',countdown:0,banner:'Testcode'};
const paths = [];
async function fetch(url,opt) {
  paths.push(url);
  if(url === './devices') return {ok:true,json:async()=>({devices:['probe.yaml']})};
  if(url === './build') {
    assert.equal(JSON.parse(opt.body).configuration,'probe.yaml');
    Object.assign(s,{active:true,ready:true,cache:'Toolchains, Compiler'});
  }
  if(url !== './status') {
    assert.equal(opt.method,'POST');
    assert.equal(opt.headers['X-Bridge-CSRF'],s.csrf);
  }
  if(url === './start') Object.assign(s,{active:true, ready:true, countdown:1500,run:100,
    banner:'',message:'GitHub-Compiler bereit'});
  if(url === './stop') Object.assign(s,{active:false,ready:false,banner:'',countdown:0});
  return {ok:true, json:async()=>s};
}
const ctx = {fetch,Option:function(){}, setInterval(){}, confirm:()=>true, document:{getElementById:id=>els[id]}};
const script = html.match(/<script>([\s\S]*)<\/script>/)[1];
vm.runInNewContext(script,ctx);
const flush = () => new Promise(resolve=>setImmediate(resolve));
(async () => {
  await flush();
  assert.equal(els.start.disabled,false);
  assert.equal(els.workflowLink.href,'https://github.com/user/esp/actions/workflows/esphome-remote.yml');
  assert.equal(els.secretsLink.href,'https://github.com/user/esp/settings/secrets/actions');
  assert.equal(!!els.setup.open,false);
  assert.equal(els.receiver.textContent,'Bitte koppeln');
  assert.match(els.endpoint.textContent,/HA-IP.*16055/);
  assert.equal(els.banner.textContent,'Testcode');
  assert.deepEqual(paths,['./status']);
  s.paired=true;
  s.receiver='Bereit für Installieren';
  els.start.onclick();
  await flush();
  assert.equal(els.time.textContent,'25 min 00 s');
  assert.equal(els.receiver.textContent,'Bereit für Installieren');
  assert.equal(els.run.href,'https://github.com/user/esp/actions/runs/100');
  els.stop.onclick();
  await flush();
  assert.equal(els.box.hidden,true);
  assert.equal(els.banner.textContent,'');
  assert.deepEqual(paths,['./status','./start','./stop','./devices']);
  s.lan=false;
  els.check.onclick();
  await flush();
  assert.equal(els.direct.hidden,false);
  els.device.value='probe.yaml';
  els.device.onchange();
  assert.equal(els.build.disabled,false);
  els.build.onclick();
  await flush();
  assert.equal(els.endpoint.textContent,'127.0.0.1:16055');
  assert.deepEqual(paths.slice(-2),['./check','./build']);
  assert.equal(els.cache.textContent,'Toolchains, Compiler');
  // A new installation must expose the guide and must not keep
  // re-opening it every 2 seconds after the user has collapsed it.
  s.repo = '';
  s.paired = s.active = s.ready = false;
  paths.length = 0;
  let poll;
  vm.runInNewContext(script,{
    ...ctx, setInterval(fn){poll=fn}
  });
  await flush();
  assert.equal(els.setup.open,true);
  assert.equal(els.workflowLink.hidden,true);
  assert.equal(els.secretsLink.hidden,true);
  els.toStatus.onclick();
  await poll();
  assert.equal(els.setup.open,false);
  assert.deepEqual(paths,['./status','./status']);
  console.log('UI and setup guide OK');
})().catch(err=>{console.error(err); process.exitCode = 1});
