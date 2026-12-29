// Exercise the script with an in-memory DOM, with no external service calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('bridge/index.html', 'utf8');
const els = Object.fromEntries([...html.matchAll(/id="(\w+)"/g)].map(([,id]) =>
  [id,{classList:{toggle(){}},replaceChildren(){},add(){}}]));
const s = {repo:'user/esp',csrf:'sample',active:false,ready:false,paired:false,
  settings:{esphome_slug:'local_esphome',build_port:16055,workflow_file:'esphome-remote.yml',direct_build_enabled:true,
    cache_enabled:true,cache_mode:'all',ccache_size_mb:512,runner_start_timeout_minutes:10,
    build_timeout_minutes:25,log_interval_seconds:12,poll_interval_seconds:5,compile_process_limit:0},
  links:0,message:'Bereit',lan:true,receiver:'Bitte koppeln',countdown:0,banner:'Testcode'};
const paths = [];
async function fetch(url,opt) {
  paths.push(url);
  if(url === './devices') return {ok:true,json:async()=>({devices:['probe.yaml']})};
  if(url === './build') {
    assert.equal(JSON.parse(opt.body).configuration,'probe.yaml');
    Object.assign(s,{active:true,ready:true,cache:'Toolchains, Compiler',countdown:1800,run:100,banner:''});
  }
  if(url !== './status') {
    assert.equal(opt.method,'POST');
    assert.equal(opt.headers['X-Bridge-CSRF'],s.csrf);
  }

  if(url === './stop') Object.assign(s,{active:false,ready:false,banner:'',countdown:0});
  return {ok:true, json:async()=>s};
}
const ctx = {fetch,Option:function(){}, setInterval(){}, confirm:()=>true, document:{getElementById:id=>els[id]}};
const script = html.match(/<script>([\s\S]*)<\/script>/)[1];
vm.runInNewContext(script,ctx);
const flush = () => new Promise(resolve=>setImmediate(resolve));
(async () => {
  await flush();
  assert.equal(els.start,undefined);
  assert.equal(els.workflowLink.href,'https://github.com/user/esp/actions/workflows/esphome-remote.yml');
  assert.equal(els.releasesLink.href,'https://github.com/user/esp/releases');
  assert.equal(!!els.setup.open,false);
  assert.equal(els.receiver.textContent,'Bitte koppeln');
  assert.equal(els.slug.textContent,'local_esphome');
  assert.match(els.endpoint.textContent,/HA-IP.*16055/);
  assert.equal(els.banner.textContent,'Testcode');
  assert.deepEqual(paths,['./status']);
  s.paired=true;
  s.receiver='Bereit für Installieren';
  els.device.value='probe.yaml';
  els.build.onclick();
  await flush();
  assert.equal(els.time.textContent,'30 min 00 s');
  assert.equal(els.receiver.textContent,'Bereit für Installieren');
  assert.equal(els.run.href,'https://github.com/user/esp/actions/runs/100');
  els.stop.onclick();
  await flush();
  assert.equal(els.box.hidden,true);
  assert.equal(els.banner.textContent,'');
  assert.deepEqual(paths,['./status','./build','./stop','./devices']);
  s.lan=false;
  Object.assign(s.settings,{build_port:16543,workflow_file:'custom.yaml',
    build_timeout_minutes:40,runner_start_timeout_minutes:6,log_interval_seconds:15,
    poll_interval_seconds:3,cache_mode:'objects',ccache_size_mb:256,compile_process_limit:2});
  els.check.onclick();
  await flush();
  assert.equal(els.direct.hidden,false);
  els.device.value='probe.yaml';
  els.device.onchange();
  assert.equal(els.build.disabled,false);
  els.build.onclick();
  await flush();
  assert.equal(els.endpoint.textContent,'127.0.0.1:16543');
  assert.equal(els.workflowLink.href,'https://github.com/user/esp/actions/workflows/custom.yaml');
  assert.equal(els.startLimit.textContent,'6 min');
  assert.equal(els.buildLimit.textContent,'40 min');
  assert.equal(els.processes.textContent,2);
  assert.match(els.mode.textContent,/Nur Objekte.*256 MB/);
  assert.equal(els.logInterval.textContent,'Alle 15 s');
  assert.equal(els.pollInterval.textContent,'Alle 3 s');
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
  assert.equal(els.releasesLink.hidden,true);
  els.toStatus.onclick();
  await poll();
  assert.equal(els.setup.open,false);
  assert.deepEqual(paths,['./status','./status']);
  s.paired=true;
  s.settings.direct_build_enabled=false;
  s.settings.cache_enabled=false;
  await poll();
  assert.equal(els.direct.hidden,true);
  assert.equal(els.mode.textContent,'Aus');
  assert.equal(paths.at(-1),'./status');
  console.log('UI and setup guide OK');
})().catch(err=>{console.error(err); process.exitCode = 1});
