// Test the shipped dashboard script and real element IDs without browser dependencies.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const html = fs.readFileSync('bridge/index.html', 'utf8');
const script = fs.readFileSync('bridge/ui.js', 'utf8');
assert.match(html,/src="\.\/ui\.js"/);
assert.match(html,/href="\.\/ui\.css"/);
assert.doesNotMatch(script,/innerHTML|insertAdjacentHTML/);

class Element {
  constructor(tag) {
    this.tag=tag; this.children=[]; this.value=''; this.style={}; this.attrs={};
  }
  setAttribute(name,value) { this.attrs[name]=String(value); }
  removeAttribute(name) { delete this.attrs[name]; delete this[name]; }
  append(...nodes) {
    for (const n of nodes) {
      if (n instanceof Element) {
        if (n.parent) n.parent.children=n.parent.children.filter(c=>c!==n);
        n.parent=this;
      }
      this.children.push(n);
    }
  }
  replaceChildren(...nodes) { this.children=[]; this.append(...nodes); }
  set textContent(value) { this.replaceChildren(String(value)); }
  get textContent() { return this.children.map(n=>n instanceof Element?n.textContent:n).join(''); }
  add(opt) { this.append(opt); }
  showModal() { this.open=true; }
  close() { this.open=false; }
  focus() { this.focused=true; }
}
class Option extends Element {
  constructor(label,value) { super('option'); this.textContent=label; this.value=value; }
}
const els={};
for (const [,tag,id] of html.matchAll(/<(\w+)\b[^>]*?\bid="(\w+)"/g)) {
  assert.ok(!els[id],id);
  els[id]=new Element(tag);
}
const phaseNames=html.match(/<ol id="phases">(.*?)<\/ol>/)[1];
for (const [,text] of phaseNames.matchAll(/<li>(.*?)<\/li>/g)) {
  const li=new Element('li');
  li.textContent=text;
  els.phases.append(li);
}
assert.equal(els.phases.children.length,5);

const s = {repo:'user/esp',csrf:'sample',active:false,ready:false,paired:false,
  settings:{esphome_slug:'local_esphome',build_port:16055,workflow_file:'esphome-remote.yml',direct_build_enabled:true,
    cache_enabled:true,cache_mode:'all',ccache_size_mb:512,runner_start_timeout_minutes:10,
    build_timeout_minutes:25,log_interval_seconds:12,poll_interval_seconds:5,compile_process_limit:0},
  message:'Ready',lan:true,receiver:'Pair the receiver',countdown:0,banner:'Test code',
  revision:0,recent:[],current:null,cache:'Enabled',result:''};
const job={name:'probe.yaml',repo:s.repo,run:100,short:'abcd112233',started:1760000000,
           status:'running',cache:'Toolchains, Compiler',phase:'compile',duration:93};
const MB=1024**2;
let cache={tools:256*MB,objects:128*MB,total:384*MB,repo_bytes:512*MB,limit_gb:1,delete_all_id:'all-files',
           checked:1760000000,branch:'main',files:[{tools:256*MB,objects:128*MB,
           name:job.name,short:job.short,entries:3,delete_id:'one-file',last:'2026-03-10T12:00:00Z'}]};
const paths=[];
const deletions=[];
const rowDelete=()=>els.cacheRows.children[0].children[1].children[0].children[6].children[0];
let poll, checkMessage='Access confirmed';
const reply=data=>({ok:true,json:async()=>JSON.parse(JSON.stringify(data))});
async function fetch(url,opt) {
  paths.push(url);
  if (url==='./status') return reply(s);
  if (url==='./devices') return reply({devices:[job.name]});
  if (url==='./history') return reply({items:s.recent,revision:s.revision});
  if (url==='./cache'||url==='./cache?refresh=1') return reply(cache);
  assert.equal(opt.method,'POST');
  assert.equal(opt.headers['X-Bridge-CSRF'],s.csrf);
  if (url==='./cache/clear') {
    assert.equal(opt.headers['Content-Type'],'application/json');
    deletions.push(JSON.parse(opt.body));
    if (deletions.length===1) return {ok:false,json:async()=>({error:'Selection expired'})};
    cache={...cache,tools:0,objects:0,total:0,files:[],delete_all_id:undefined};
    return reply({deleted:3});
  }
  if (url==='./build') {
    assert.equal(JSON.parse(opt.body).configuration,job.name);
    Object.assign(s,{active:true,current:job,ready:true,countdown:1800,banner:'',message:'Compiling on GitHub…'});
  }
  if (url==='./stop') {
    s.recent.unshift({...job,status:'cancelled'});
    s.revision++;
    Object.assign(s,{active:false,current:null,ready:false,countdown:0});
  }
  if (url==='./check') s.message=checkMessage;
  return reply(s);
}
const document={
  createElement:tag=>new Element(tag),
  getElementById(id) { assert.ok(els[id],id); return els[id]; }
};
const start=()=>vm.runInNewContext(script,{fetch,Option,document,confirm:()=>true,
  setInterval(fn,ms){assert.equal(ms,2000);poll=fn;}});
const flush=()=>new Promise(resolve=>setImmediate(resolve));
const guide=html.split('id="setup"')[1].split('</ol>')[0];
function setupLink(label) {
  const link=Array.from(guide.matchAll(/<a\b([^>]*)>([^<]*)<\/a>/g))
    .find(([,attrs,text])=>text.trim()===label);
  assert.ok(link,label);
  assert.match(link[1],/rel="[^"]*\bnoreferrer\b/);
  return new URL(link[1].match(/href="([^"]+)"/)[1].replaceAll('&amp;','&'));
}

(async () => {
  start();
  await flush();
  assert.equal(els.home.hidden,false);
  assert.equal(els.tabHome.attrs['aria-selected'],'true');
  assert.equal(els.history.hidden,true);
  assert.equal(els.workflowLink.href,'https://github.com/user/esp/actions/workflows/esphome-remote.yml');
  assert.equal(els.releasesLink.href,'https://github.com/user/esp/releases');
  assert.equal(els.setup.open,false);
  assert.equal(els.receiver.textContent,'Pair the receiver');
  assert.equal(els.slug.textContent,'local_esphome');
  assert.match(els.endpoint.textContent,/Home Assistant IP.*16055/);
  assert.equal(els.banner.textContent,'Test code');
  assert.equal(els.newBuild.hidden,true);
  assert.equal(els.ratio.textContent,'50%');
  assert.equal(els.storage.textContent,'512 MB of 1 GB');
  assert.equal(els.other.textContent,'128 MB');
  assert.equal(els.free.textContent,'512 MB');
  assert.equal(els.cacheCard.parent,els.cacheHome);
  assert.deepEqual(paths,['./status','./cache']);

  s.paired=true;
  s.receiver='Ready for installation';
  await poll();
  assert.equal(els.newBuild.hidden,false);
  els.newBuild.onclick();
  await flush();
  assert.equal(els.direct.open,true);
  assert.equal(els.device.children[1].value,job.name);
  els.device.value=job.name;
  els.device.onchange();
  assert.equal(els.build.disabled,false);
  els.build.onclick();
  await flush();
  assert.deepEqual(paths.slice(-3),['./status','./devices','./build']);
  assert.equal(els.direct.open,false);
  assert.equal(els.time.textContent,'30 min 00 s');
  assert.equal(els.elapsed.textContent,'01:33');
  assert.equal(els.run.href,'https://github.com/user/esp/actions/runs/100');
  assert.equal(els.cache.textContent,'Toolchains, Compiler');
  assert.equal(els.phases.children[3].attrs['aria-current'],'step');
  assert.equal(els.progress.attrs['aria-valuenow'],'3');
  assert.equal(els.fill.style.width,'60%');
  assert.ok(els.clearAll.disabled&&rowDelete().disabled);
  assert.match(els.stageCount.textContent,/4 of 5/);
  assert.equal(els.newBuild.hidden,true);
  els.stop.onclick();
  await flush();
  assert.equal(els.box.hidden,true);
  assert.equal(els.banner.textContent,'');
  assert.equal(els.phases.children[3].className,'stopped');
  assert.match(els.recent.textContent,/Canceled/);
  assert.match(els.recent.textContent,/\d{1,2}\/\d{1,2}\/\d{2}, \d{1,2}:\d{2}\s[AP]M/);
  assert.equal(els.stop.hidden,true);

  els.moreHistory.onclick();
  await flush();
  assert.equal(els.home.hidden,true);
  assert.equal(els.history.hidden,false);
  s.recent.unshift({...job,name:'<b>Kitchen</b>.yaml',run:101,phase:'return',status:'success'});
  s.revision++;
  await poll();
  await flush();
  assert.match(els.historyRows.textContent,/<b>Kitchen<\/b>/);
  assert.equal(els.fill.style.width,'100%');
  assert.ok(els.phases.children.every(li=>li.className==='done'));
  els.search.value='kitchen';
  els.search.oninput();
  assert.doesNotMatch(els.historyRows.textContent,/probe.yaml/);
  els.filter.value='cancelled';
  els.filter.onchange();
  assert.match(els.historyRows.textContent,/No matching/);
  els.search.value='#100';
  els.search.oninput();
  assert.match(els.historyRows.textContent,/probe.yaml/);
  els.tabHistory.onkeydown({key:'ArrowRight',preventDefault(){}});
  await flush();
  assert.ok(els.tabCache.focused);
  assert.equal(els.cacheView.hidden,false);
  assert.equal(els.cacheCard.parent,els.cacheDetail);
  assert.match(els.cacheRows.textContent,/probe.yaml/);
  assert.equal(els.totalCache.textContent,'384 MB');
  cache.limit_gb=null;
  await els.reloadCache.onclick();
  assert.equal(paths.at(-1),'./cache?refresh=1');
  assert.equal(els.freeLine.hidden,true);
  assert.equal(els.ratioLabel.textContent,'file');
  const fresh=cache;
  cache={error:'Outage'};
  await els.reloadCache.onclick();
  assert.match(els.cacheError.textContent,/Outage.*Showing/);
  assert.equal(els.totalCache.textContent,'384 MB');
  assert.ok(els.clearAll.disabled&&rowDelete().disabled);
  cache=fresh;
  await els.reloadCache.onclick();
  assert.ok(!els.clearAll.disabled&&!rowDelete().disabled);
  rowDelete().onclick();
  assert.ok(els.clearDialog.open);
  assert.match(els.clearSelection.textContent,/probe.yaml.*abcd112233/);
  assert.match(els.clearInfo.textContent,/user\/esp.*main.*3 entries.*384 MB/);
  els.cancelClear.onclick();
  assert.ok(!els.clearDialog.open);
  assert.equal(deletions.length,0);
  els.clearAll.onclick();
  s.busy=true;
  await poll();
  assert.ok(!els.clearDialog.open&&els.clearAll.disabled&&rowDelete().disabled);
  s.busy=false;
  await poll();
  rowDelete().onclick();
  await els.confirmClear.onclick();
  assert.deepEqual(deletions,[{scope:'yaml',delete_id:'one-file'}]);
  assert.match(els.cacheFeedback.textContent,/expired/);
  assert.equal(els.cacheFeedback.className,'alert');
  els.clearAll.onclick();
  assert.match(els.clearSelection.textContent,/All YAML files on this bridge/);
  const submitted=els.confirmClear.onclick();
  assert.equal(els.clearAll.disabled,true);
  await els.confirmClear.onclick();
  await submitted;
  assert.equal(deletions.length,2);
  assert.deepEqual(deletions[1],{scope:'all',delete_id:'all-files'});
  assert.deepEqual(paths.slice(-2),['./cache/clear','./cache?refresh=1']);
  assert.match(els.cacheFeedback.textContent,/3 entries.*deleted/);
  assert.equal(els.totalCache.textContent,'0 B');
  assert.equal(els.clearAll.disabled,true);
  assert.match(els.cacheRows.textContent,/No GitHub cache entries/);

  s.lan=false;
  Object.assign(s.settings,{build_port:16543,workflow_file:'custom.yaml',
    build_timeout_minutes:40,runner_start_timeout_minutes:6,log_interval_seconds:15,
    poll_interval_seconds:3,cache_mode:'objects',ccache_size_mb:256,compile_process_limit:2});
  els.tabSettings.onclick();
  const slowPoll=poll();
  await els.check.onclick();
  await slowPoll;
  assert.equal(els.checkResult.textContent,'Access confirmed');
  assert.equal(els.endpoint.textContent,'127.0.0.1:16543');
  assert.equal(els.workflowLink.href,'https://github.com/user/esp/actions/workflows/custom.yaml');
  assert.equal(els.startLimit.textContent,'6 min');
  assert.equal(els.buildLimit.textContent,'40 min');
  assert.equal(els.processes.textContent,'2');
  assert.match(els.mode.textContent,/Objects only.*256 MB/);
  assert.equal(els.logInterval.textContent,'Every 15 s');
  assert.equal(els.pollInterval.textContent,'Every 3 s');
  assert.ok(els.error.hidden);

  // The guide opens just once on a fresh install and works without GitHub.
  s.repo='';
  s.paired=false;
  s.recent=[];
  paths.length=0;
  start();
  await flush();
  assert.equal(els.setup.open,true);
  assert.equal(els.setup.parent,els.setupHome);
  const create=setupLink('Create build repository');
  assert.equal(create.origin+create.pathname,'https://github.com/new');
  assert.deepEqual(Object.fromEntries(create.searchParams),{
    template_owner:'nilsauf',template_name:'esphome_ci_builder_template',
    name:'esphome-build',visibility:'private'
  });
  assert.match(guide,/latest ESPHome CI Builder add-on/);
  assert.match(guide,/nilsauf\/esphome_ci_builder_template/);
  assert.match(guide,/Private/);
  assert.match(guide,/builder\.lock/);
  assert.match(guide,/until you merge/);
  assert.doesNotMatch(html,/esphome-build-repo\.zip|GitHub Desktop|git init/);
  assert.equal(els.workflowLink.hidden,true);
  assert.equal(els.workflowLink.href,undefined);
  assert.equal(els.selfTest.hidden,true);
  assert.equal(els.releasesLink.hidden,true);
  assert.equal(els.totalCache.textContent,'–');
  els.toStatus.onclick({preventDefault(){}});
  await poll();
  assert.equal(els.setup.open,false);
  assert.equal(els.setup.parent,els.setupSettings);
  assert.equal(els.settings.hidden,false);
  const token=setupLink('Create GitHub token');
  assert.equal(token.origin+token.pathname,'https://github.com/settings/personal-access-tokens/new');
  assert.deepEqual(Object.fromEntries(token.searchParams),{
    name:'ESPHome CI Builder',actions:'write',contents:'write'
  });
  assert.match(guide,/Only select repositories/);
  assert.match(guide,/expiration date/);
  assert.match(guide,/token only in Home Assistant/);
  assert.deepEqual(paths,['./status','./status']);
  // Restart with the saved repository and a custom workflow, before pairing.
  s.csrf='new-session';
  s.repo='team/firmware';
  s.settings.workflow_file='team-build.yaml';
  s.settings.direct_build_enabled=false;
  s.settings.cache_enabled=false;
  await poll();
  assert.equal(els.newBuild.hidden,true);
  assert.equal(els.mode.textContent,'Off');
  assert.equal(paths.at(-1),'./status');
  checkMessage='Enable the workflow in GitHub Actions.';
  await els.check.onclick();
  assert.equal(els.checkResult.textContent,checkMessage);
  checkMessage='The default branch is stable.';
  await els.check.onclick();
  assert.equal(els.checkResult.textContent,checkMessage);
  assert.equal(els.setup.open,false);
  assert.equal(els.workflowLink.hidden,false);
  assert.equal(els.selfTest.hidden,false);
  assert.equal(els.workflowLink.href,'https://github.com/team/firmware/actions/workflows/team-build.yaml');
  assert.equal(els.workflowLink.onclick,undefined);
  assert.deepEqual(paths,['./status','./status','./status','./check','./check']);
  const connection=html.split('id="check"')[1].split('</article>')[0];
  assert.match(connection,/id="workflowLink"/);
  for (const instruction of ['Run workflow','default branch','release_id','channel','bridge_public',
                             'empty','45','GITHUB_TOKEN','runner minutes']) {
    assert.ok(connection.includes(instruction),instruction);
  }
  const probe=setupLink('examples/probe.yaml');
  assert.match(probe.href,/^https:\/\/github\.com\/nilsauf\/esphome_ci_builder\/blob\/v\d+\.\d+\.\d+\/examples\/probe\.yaml$/);
  for (const step of ['Pair with a build server','fingerprints','Install → Manual download',
                      'Never flash the probe','cache','second manual download']) {
    assert.ok(guide.includes(step),step);
  }
  s.paired=true;
  await poll();
  assert.equal(els.newBuild.hidden,true);
  console.log('Dashboard tabs, phase markers, history, cache deletion, settings and setup guide OK');
})().catch(err=>{console.error(err); process.exitCode=1;});
