'use strict';
const el = id => document.getElementById(id);
function put(id, value) {
  const node=el(id);
  if (node.textContent!==String(value)) node.textContent=value;
}
const phases = ['runner', 'project', 'prepare', 'compile', 'return'];
const results = {success:'Erfolgreich',failed:'Fehlgeschlagen',cancelled:'Abgebrochen',interrupted:'Unterbrochen'};
const panels = {home:'tabHome', history:'tabHistory', cacheView:'tabCache', settings:'tabSettings'};
const duration = n => [Math.floor(n/60), n%60].map(t=>String(t).padStart(2,'0')).join(':');
const elapsed = job => (job.status==='interrupted'?'≥ ':'')+duration(job.duration);
const dateFormat = new Intl.DateTimeFormat('de-DE',{dateStyle:'short',timeStyle:'short'});
const dateTime = value => {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? '–' : dateFormat.format(d);
};
const number = (n,decimals=1) => n.toLocaleString('de-DE',{maximumFractionDigits:decimals});
const GB = 1024**3;
function bytes(n) {
  if (!Number.isFinite(n)) return '–';
  if (!n) return '0 B';
  const unit=Math.min(3,Math.max(0,Math.floor(Math.log(n)/Math.log(1024))));
  return number(n/1024**unit,2)+' '+['B','KB','MB','GB'][unit];
}
function note(id, text) {
  put(id,text||'');
  el(id).hidden=!text;
}
function make(tag, label, cls) {
  const node=document.createElement(tag);
  if (label!=null) node.textContent=label;
  if (cls) node.className=cls;
  return node;
}
function runUrl(job) {
  return job && job.run && job.repo ? 'https://github.com/'+job.repo+'/actions/runs/'+job.run : '';
}
function setLink(id, url) {
  const node=el(id);
  node.hidden=!url;
  if (url) node.href=url;
  else node.removeAttribute('href');
}
function table(container, headers, rows, empty) {
  const host=el(container);
  if (!rows.length) {
    host.replaceChildren(make('p',empty,'empty'));
    return;
  }
  const grid=make('table'),head=make('thead'),titles=make('tr'),body=make('tbody');
  for (const header of headers) titles.append(make('th',header));
  head.append(titles);
  for (const values of rows) {
    const row=make('tr');
    values.forEach((v,i)=>{
      const cell=make('td');
      cell.setAttribute('data-label',headers[i]);
      cell.append(v);
      row.append(cell);
    });
    body.append(row);
  }
  grid.append(head,body);
  host.replaceChildren(grid);
}
function jobRows(id, jobs) {
  const rows=jobs.map(j=>{
    const ref=runUrl(j),link=ref?make('a','#'+j.run+' ↗'):'–';
    if (ref) {
      link.href=ref; link.target='_blank'; link.rel='noopener noreferrer';
      link.title=j.repo+' · GitHub Actions';
    }
    const label=make('span',j.name);
    if (id==='historyRows') label.append(make('small',j.repo+' · '+j.short));
    return [label,make('span',results[j.status], 'badge '+j.status),elapsed(j),
            j.cache,make('time',dateTime(j.started*1000)),link];
  });
  table(id,['Gerät','Status','Dauer','Cache','Gestartet','GitHub-Lauf'],rows,
        id==='recent'?'Noch keine Builds abgeschlossen.':'Keine passenden Builds gefunden.');
}

let page='home',state=null,historyData=[],historyRevision=null,historyBusy=false;
let cacheBusy=false,lastCache=null,nextCache=0,pending='',requestId=0;
function switchPage(id) {
  page=id;
  for (const [panel,tab] of Object.entries(panels)) {
    const selected=panel===id;
    el(panel).hidden=!selected;
    el(tab).setAttribute('aria-selected',String(selected));
    el(tab).tabIndex=selected?0:-1;
  }
  if (page==='home'||page==='cacheView') {
    el(page==='home'?'cacheHome':'cacheDetail').append(el('cacheCard'));
    el('cacheCard').hidden=false;
    loadCache();
  }
  if (page==='history') loadHistory();
  if (page==='settings') el('setupSettings').append(el('setup'));
  else if (page==='home'&&state&&!state.repo) el('setupHome').append(el('setup'));
}
for (const [id,tab] of Object.entries(panels)) {
  el(tab).onclick=()=>switchPage(id);
  el(tab).onkeydown=e=>{
    const names=Object.keys(panels),n=names.indexOf(id);
    const idx={ArrowRight:(n+1)%names.length,ArrowLeft:(n+names.length-1)%names.length,Home:0,End:names.length-1}[e.key];
    if (idx===undefined) return;
    e.preventDefault();
    switchPage(names[idx]);
    el(panels[page]).focus();
  };
}
el('moreHistory').onclick=()=>switchPage('history');
el('moreCache').onclick=()=>switchPage('cacheView');
el('configure').onclick=()=>{switchPage('settings');el('setup').open=true;};
el('toStatus').onclick=e=>{
  e.preventDefault();switchPage('settings');el('setup').open=false;el('check').focus();
};

async function read(path, options) {
  const res=await fetch('./'+path,{cache:'no-store',...options});
  if (!res.ok) throw Error(res.status);
  return res.json();
}
function filterHistory() {
  const needle=el('search').value.trim().toLowerCase(),wanted=el('filter').value;
  jobRows('historyRows',historyData.filter(j=>
    (!wanted||j.status===wanted) && (j.name+' #'+(j.run||'')+' '+j.short).toLowerCase().includes(needle)));
}
async function loadHistory() {
  if (historyBusy) return;
  historyBusy=el('reloadHistory').disabled=true;
  try {
    const data=await read('history');
    historyRevision=data.revision;
    historyData=data.items;
    filterHistory();
    note('historyError','');
  } catch {
    note('historyError','Verlauf konnte nicht geladen werden. Erneut aktualisieren.');
    historyRevision=state?.revision;
  } finally {historyBusy=el('reloadHistory').disabled=false;}
}
el('search').oninput=el('filter').onchange=filterHistory;
el('reloadHistory').onclick=loadHistory;

let clearButtons=[],clearRequest=null,clearing=false;
function cacheControls() {
  const busy=state.active||state.busy;
  el('cacheLock').hidden=!busy||clearing;
  el('reloadCache').disabled=cacheBusy||clearing||!state.repo;
  el('clearAll').disabled=true;
  for (const button of clearButtons) button.disabled=!!(busy||cacheBusy||clearing);
  if (busy&&el('clearDialog').open) el('clearDialog').close();
}
function clearAction(button,data,file=null) {
  const id=file?file.delete_id:data.delete_all_id;
  const label=file?(file.name||'Unbekannte YAML')+' · '+file.short:'Alle YAMLs dieser Brücke';
  button.disabled=true;
  button.setAttribute('aria-label','Cache löschen – '+label);
  if (!id||data.error||!data.files.length) return;
  clearButtons.push(button);
  button.onclick=()=>{
    if (button.disabled||!clearButtons.includes(button)) return;
    const count=file?file.entries:data.files.reduce((n,f)=>n+f.entries,0);
    const size=file?file.tools+file.objects:data.total;
    clearRequest={scope:file?'yaml':'all',delete_id:id};
    put('clearTitle',file?'Cache dieser YAML löschen?':'Gesamten Cache dieser Brücke löschen?');
    put('clearSelection',file?label:label+' ('+data.files.length+')');
    put('clearInfo',state.repo+' · '+data.branch+' · '+count+(count===1?' Eintrag':' Einträge')+' · '+bytes(size));
    put('confirmClear',file?'Cache löschen':'Gesamten Cache löschen');
    el('clearDialog').showModal();
  };
}
el('cancelClear').onclick=()=>el('clearDialog').close();
el('clearDialog').onclose=()=>{clearRequest=null;};
el('confirmClear').onclick=async()=>{
  if (!clearRequest||!el('clearDialog').open||state.active||state.busy||clearing) return;
  const request=clearRequest;
  clearRequest=null;
  el('clearDialog').close();
  clearing=true;
  cacheControls();
  el('cacheFeedback').className='notice';
  note('cacheFeedback','Cache wird auf GitHub gelöscht …');
  el('cacheFeedback').scrollIntoView?.({block:'nearest'});
  try {
    const res=await fetch('./cache/clear',{method:'POST',cache:'no-store',
      headers:{'X-Bridge-CSRF':state.csrf,'Content-Type':'application/json'},body:JSON.stringify(request)});
    const result=await res.json();
    if (!res.ok||!Number.isInteger(result.deleted)) {
      el('cacheFeedback').className='alert';
      note('cacheFeedback',result.error||'Löschung nicht bestätigt. Bitte Cache prüfen.');
    } else {
      const count=result.deleted;
      note('cacheFeedback','Cache geleert. '+count+(count===1?' Eintrag':' Einträge')+' auf GitHub gelöscht.');
    }
  } catch {
    el('cacheFeedback').className='alert';
    note('cacheFeedback','Löschung nicht bestätigt. Bitte Verbindung und Cache prüfen.');
  } finally {
    clearing=false;
    await loadCache(true);
  }
};

function drawCache(data) {
  clearButtons=[];
  el('clearAll').disabled=true;
  el('clearAll').onclick=null;
  note('cacheError',data.error && data.error+(data.files?' Letzter bekannter Stand.':''));
  if (!data.files) {
    const message=state.repo?'Keine Cache-Daten':'Repository einrichten';
    put('storage',message);
    el('cacheRows').replaceChildren(make('p',message,'empty'));
    for (const id of ['ratio','tools','objects','totalTools','totalObjects','totalCache','asOf']) put(id,'–');
    put('ratioLabel','');
    put('filesCount','');
    put('cacheScope','Verschlüsselte GitHub-Caches dieser Brücke.');
    el('freeLine').hidden=el('otherLine').hidden=true;
    el('ring').style.background='var(--empty)';
    el('ring').setAttribute('aria-label',message);
    return;
  }
  const {tools,objects,total,repo_bytes:used,limit_gb:limit,files}=data;
  const repoKnown=Number.isFinite(used)&&used>=total;
  const canShowFree=repoKnown&&limit>0;
  const other=repoKnown?used-total:0, free=canShowFree?Math.max(0,limit*GB-used):null;
  const denominator=(total+other+free)||1;
  let start=0;
  const stops=[];
  for(const [key,value] of Object.entries({tools,objects,other,free})) {
    put(key,bytes(value));
    if (value>0) {
      const end=start+100*value/denominator;
      stops.push('var(--'+(key==='free'?'empty':key)+') '+start+'% '+end+'%');
      start=end;
    }
  }
  el('freeLine').hidden=!canShowFree;
  el('otherLine').hidden=other===0;
  el('ring').style.background=stops.length>1?'conic-gradient('+stops.join(',')+')':(stops[0]||'var(--empty)').split(' ')[0];
  const percent=canShowFree?number(used*100/(limit*GB),0)+' %':'';
  put('ratio',percent||String(files.length));
  put('ratioLabel',canShowFree?'belegt':'YAMLs');
  const storage=canShowFree?bytes(used)+' von '+number(limit)+' GB':bytes(total)+' in der Brücke';
  put('storage',storage);
  el('ring').setAttribute('aria-label',storage);
  put('totalTools',bytes(tools));put('totalObjects',bytes(objects));put('totalCache',bytes(total));
  put('asOf',dateTime(data.checked*1000));
  put('cacheScope','Standardbranch '+data.branch+' · '+(state.settings.cache_enabled?'Cache aktiv':'Cache deaktiviert'));
  put('filesCount',files.length+' YAML'+(files.length===1?'':'s'));
  clearAction(el('clearAll'),data);
  table('cacheRows',['Gerät','Toolchains','Objekte','Gesamt','Einträge','Letzter Zugriff','Aktion'],files.map(f=>{
    const file=make('span',f.name||'Unbekannte YAML');
    file.append(make('small',f.short));
    const button=make('button','Löschen','danger');
    clearAction(button,data,f);
    return [file,bytes(f.tools),bytes(f.objects),bytes(f.tools+f.objects),String(f.entries),dateTime(f.last),button];
  }),'Für diese Brücke liegen auf GitHub keine Cache-Einträge vor.');
}
async function loadCache(force=false) {
  if (!state||cacheBusy||clearing||el('clearDialog').open||(!force&&Date.now()<nextCache)) return;
  if (!state.repo) {
    drawCache({});
    nextCache=Infinity;
    return;
  }
  const session=state.csrf;
  cacheBusy=true;
  cacheControls();
  try {
    const data=await read('cache'+(force?'?refresh=1':''));
    if (session!==state.csrf) return;
    if (data.files) lastCache=data;
    drawCache({...lastCache,...data});
  } catch {
    if (session===state.csrf) drawCache({...lastCache,error:'Cache-Abfrage fehlgeschlagen.'});
  } finally {
    nextCache=session===state.csrf?Date.now()+60000:0;
    cacheBusy=false;
    cacheControls();
  }
}
el('reloadCache').onclick=()=>loadCache(true);
el('reloadHome').onclick=()=>{update();loadCache(true);};

function showBuild(s) {
  const j=s.current, last=s.recent[0];
  const shown=j||(!s.active&&last?last:null);
  put('jobTitle',shown?.name||(s.active?'Start angefordert':'Buildserver'));
  put('receiver',s.receiver);
  put('status',j||s.active||!last?s.message:'Letzter Build · '+results[last.status]);
  setLink('run',runUrl(shown));
  put('cache',shown?.cache||s.cache);
  put('time',s.ready?Math.floor(s.countdown/60)+' min '+String(s.countdown%60).padStart(2,'0')+' s':'–');
  el('clockLine').hidden=!shown;
  put('elapsed',shown?elapsed(shown):'');
  el('stop').hidden=!s.active;
  const i=shown?phases.indexOf(shown.phase):-1;
  const complete=shown?.status==='success';
  const count=complete?phases.length:Math.max(i,0);
  put('stageCount',shown?'Phase '+(i+1)+' von '+phases.length:'');
  el('fill').style.width=100*count/phases.length+'%';
  el('progress').setAttribute('aria-valuenow',String(count));
  Array.from(el('phases').children).forEach((li,k)=>{
    li.className=k<count?'done':k===i?(j?'now':'stopped'):'';
    if (j&&k===i) li.setAttribute('aria-current','step');
    else li.removeAttribute('aria-current');
  });
}
function showSettings(s) {
  const cfg = s.settings;
  const port = cfg.build_port;
  el('endpoint').textContent = s.lan ? 'HA-IP oder 127.0.0.1 · Port '+port : '127.0.0.1:'+port;
  el('workflow').textContent = cfg.workflow_file;
  el('startLimit').textContent = cfg.runner_start_timeout_minutes+' min';
  el('buildLimit').textContent = cfg.build_timeout_minutes+' min';
  el('processes').textContent = cfg.compile_process_limit || 'Automatisch';
  const sizes = cfg.ccache_size_mb+' MB je ccache';
  const modes = {all:'Toolchains und Objekte · '+sizes, tools:'Nur Toolchains', objects:'Nur Objekte · '+sizes};
  el('mode').textContent = cfg.cache_enabled ? modes[cfg.cache_mode] : 'Aus';
  el('logInterval').textContent = 'Alle '+cfg.log_interval_seconds+' s';
  el('pollInterval').textContent = 'Alle '+cfg.poll_interval_seconds+' s';
  el('slug').textContent = cfg.esphome_slug;
  el('directMode').textContent = cfg.direct_build_enabled ? 'Aktiv' : 'Aus';
}
function render(s) {
  const first=!state,restarted=first||state.csrf!==s.csrf||state.repo!==s.repo;
  const changed=restarted||state.revision!==s.revision||state.recent[0]?.started!==s.recent[0]?.started;
  const cleaned=state?.cache_revision!==s.cache_revision;
  state=s;
  if ((restarted||cleaned)&&el('clearDialog').open) el('clearDialog').close();
  if (restarted&&!first) {
    lastCache=null;
    note('cacheFeedback','');
    historyRevision=null;
    drawCache({});
    put('checkResult','');
  }
  showSettings(s);
  showBuild(s);
  put('repoName',s.repo||'Nicht eingerichtet');put('serverState',s.receiver);
  put('port',s.settings.build_port);put('lan',s.lan?'Ja':'Nein');put('pairing',s.paired?'Gespeichert':'Offen');
  put('paired',s.paired?'Gekoppelt':'Nicht gekoppelt');
  el('paired').className='badge'+(s.paired?' success':'');
  put('repo',s.repo?s.repo+' ↗':'Bitte konfigurieren');
  if (s.repo) el('repo').href='https://github.com/'+s.repo;
  else el('repo').removeAttribute('href');
  setLink('workflowLink',s.repo&&'https://github.com/'+s.repo+'/actions/workflows/'+encodeURIComponent(s.settings.workflow_file));
  setLink('releasesLink',s.repo&&'https://github.com/'+s.repo+'/releases');
  if (restarted&&!s.repo) {
    if (page==='home') el('setupHome').append(el('setup'));
    el('setup').open=true;
  } else if (restarted&&s.repo) {
    el('setupSettings').append(el('setup'));
    el('setup').open=false;
  }
  el('configure').hidden=!!s.repo&&s.paired;
  el('check').disabled=s.active;
  cacheControls();
  el('reset').hidden=s.active||s.busy||clearing||!s.paired;
  el('newBuild').hidden=!s.settings.direct_build_enabled||!s.repo||!s.paired||s.active||s.busy||clearing;
  if (el('newBuild').hidden&&el('direct').open) el('direct').close();
  note('automation',s.warning);
  note('outcome',s.result);
  note('historyWarning',s.history_warning);
  el('box').hidden=!s.banner;
  if(el('banner').textContent!==s.banner) put('banner',s.banner);
  if (changed) jobRows('recent',s.recent);
  if (page==='history'&&historyRevision!==s.revision) loadHistory();
  if (changed||cleaned) nextCache=0;
  if (page==='cacheView'||page==='home') loadCache();
}

async function devices() {
  el('build').disabled=el('refresh').disabled=true;
  const select=el('device');
  select.replaceChildren(new Option('Geräte laden …',''));
  try {
    const data=await read('devices');
    const names=data.devices||[];
    select.replaceChildren(new Option(names.length?'Gerät auswählen':'Keine Geräte gefunden',''));
    for (const name of names) select.add(new Option(name,name));
    put('hint',data.error||'Startet eine Kompilierung im lokalen Device Builder ohne Flashen.');
  } catch {put('hint','Geräteliste nicht erreichbar.');}
  finally {el('refresh').disabled=false;}
}
el('newBuild').onclick=()=>{el('direct').showModal();devices();};
el('close').onclick=()=>el('direct').close();
el('refresh').onclick=devices;
el('device').onchange=()=>{el('build').disabled=!el('device').value;};
el('check').onclick=()=>update('check');
el('build').onclick=()=>{if(el('device').value) update('build');};
el('stop').onclick=()=>{if(confirm('Build und alle bereits eingegangenen Aufträge abbrechen?')) update('stop');};
el('reset').onclick=()=>{if(confirm('Kopplung und lokalen Cache-Schlüssel löschen? Entferne den Server anschließend auch in ESPHome.')) update('reset');};

async function update(cmd='status') {
  // A slow status poll must neither swallow a click nor overwrite its result.
  if ((pending&&(pending!=='status'||cmd==='status'))||(!state&&cmd!=='status')) return;
  const id=++requestId;
  pending=cmd;
  try {
    const opts=cmd==='status'?{}:{method:'POST',headers:{'X-Bridge-CSRF':state.csrf}};
    if (cmd==='build') {
      opts.headers['Content-Type']='application/json';
      opts.body=JSON.stringify({configuration:el('device').value});
    }
    const s=await read(cmd,opts);
    if (id!==requestId) return;
    if (cmd==='check'||cmd==='reset') put('checkResult',s.message);
    if (cmd==='reset') {lastCache=null;nextCache=0;drawCache({});}
    if (cmd==='build') el('direct').close();
    render(s);
    note('error','');
  } catch {
    if (id!==requestId) return;
    if (cmd==='build') put('hint','Start nicht bestätigt. Bitte im Device Builder prüfen.');
    else note('error','Aktion oder Statusabfrage fehlgeschlagen. Verbindung zum Add-on prüfen.');
    put('banner','');
    el('box').hidden=true;
  } finally {if (id===requestId) pending='';}
}
switchPage('home');
update();
setInterval(()=>update(),2000);
