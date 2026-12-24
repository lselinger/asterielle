// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {newId} from '/planner-model.js';
import {active,modes,resumable,reviewElapsedLabel,reviewWindowLabel} from '/pocket-magic.js';

const el = id => document.getElementById('magic-'+id);
const savedKey = 'asterielle.night-programme.v1';
const endpoint = '/api/magic/v1';
let run, permissions = [], pending = false, connected = false, request;
let pollController, smartReassessment = false;
const mode = () => el('kind').value;
const saved = () => {
  try { return JSON.parse(localStorage.getItem(savedKey)); } catch { return null; }
};
const show = (node, text) => { node.hidden = !text; node.textContent = text || ''; };
const items = (node, values) => node.replaceChildren(...values.map(value => {
  const line = document.createElement('li'); line.textContent = value; return line;
}));
const visitLabel = row => row.name+(row.panel ? ' · panel '+row.panel : '');
const seconds = value => Number.isFinite(value) ? Math.floor(value/60)+' m '+Math.floor(value%60)+' s' : 'Unavailable';
const integrationLabel = (value, label) => Number.isFinite(value) ? seconds(value)+' '+label : label+' unavailable';

function visitResult(row) {
  // Older interrupted and conflicting visits could retain the default zero
  // when no finalized receipt counts were copied into the result.
  const legacyZero = row.accepted===0 && row.rejected==null &&
    ['interrupted','unverified physical evidence'].includes(row.outcome);
  const rejected = row.rejected!=null ? row.rejected+' rejected' :
    row.outcome==='skipped' ? '' : 'Rejected frames unavailable';
  return [row.name,row.outcome,row.accepted!=null && !legacyZero ? row.accepted+' accepted' : 'Accepted frames unavailable',
    rejected,
    Number.isFinite(row.nominal_image_seconds) ? seconds(row.nominal_image_seconds)+' nominal image integration' : '',
    row.source==='Recorded Sky' ? seconds(row.replay_seconds)+' replayed · 0 project credit' :
      integrationLabel(row.accepted_seconds,row.source==='Live Observatory'?'verified physical integration':'simulated integration'),
    row.withdrawn_seconds>0 ? seconds(row.withdrawn_seconds)+' credit withdrawn' : '',row.reason].filter(Boolean).join(' · ');
}

async function api(path, {signal = AbortSignal.timeout(30000), ...options} = {}) {
  const response = await fetch(path,{...options,cache:'no-store',signal});
  if (response.status === 401) throw Error('Sign in to the observatory.');
  const data = await response.json();
  if (!response.ok) throw Error(data.error||'The observatory could not confirm this request.');
  return data;
}
async function disposeControl(body) {
  if (pending) return;
  pending = true;
  // A command supersedes any snapshot taken before it.
  pollController?.abort();
  pollController = undefined;
  review();
  el('feedback').textContent = 'Checking with the observatory…';
  try {
    const {csrf_token} = await api('/api/settings/v1');
    const result = await api(endpoint,{
      method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf_token},
      body:JSON.stringify(body),
    });
    request = undefined;
    if (body.action==='start') el('consent').checked = false;
    paint(result);
    el('feedback').textContent = 'Request accepted.';
  } catch (error) {
    el('feedback').textContent = error.message;
  } finally {
    pending = false;
    review();
    void refresh();
  }
}
function review(){
  const record = saved();
  const recorded = mode() === 'recorded';
  const attended = mode() === 'attended', physical = mode() === 'physical';
  el('scope').textContent = recorded
    ? 'Replay individual original FITS exposures. Replay progress stays separate from photographic objectives.'
    : attended ? 'Monitor the reviewed programme. You start and supervise physical activity in Observe.'
    : physical ? 'Execute the reviewed programme on the selected S30 Pro with programme-level supervision and intervention.'
    : 'Execute the reviewed programme on the virtual telescope. Integration from this run is simulated.';
  el('programme').hidden = recorded;
  el('replay').hidden = !recorded;
  el('physical').hidden = !physical;
  el('focus').closest('label').hidden = attended;
  el('adapt').closest('label').hidden = attended;
  el('adapt').disabled = !smartReassessment;
  el('adapt-note').hidden = recorded || attended || smartReassessment;
  el('defaults').hidden = attended;
  const visits = record?.programme?.nights?.flatMap(night=>night.visits)||[];
  const timezone = record?.programme?.timezone || 'UTC';
  el('saved').textContent = visits.length
    ? visits.length+' reviewed '+(visits.length === 1 ? 'visit' : 'visits')+' · '+(record.programme.site?.name || record.programme.site || 'reviewed site')+' · '+timezone
    : 'In Mission Control, open Night Choreographer, review a proposed programme and choose Save reviewed programme.';
  items(el('visits'),visits.map(row=>[reviewWindowLabel({...row,start:row.start_utc,end:row.end_utc},timezone),
    !attended && (row.seconds||10)+' s '+(row.filter==='lp'?'LP':'IR/CUT')].filter(Boolean).join(' · ')));
  const inProgress = Boolean(run && (active.has(run.state)||resumable.has(run.state)));
  el('start').hidden = inProgress;
  el('start-held').hidden = !inProgress;
  const locked = pending || !connected || inProgress;
  el('authorize').disabled = locked || (recorded ? !el('dataset').value : !visits.length) || !el('consent').checked ||
    (physical && (!el('profile').value || !el('outdoors').checked));
  el('kind').disabled = pending;
  for (const button of el('controls').querySelectorAll('button')) button.disabled = pending;
  for (const button of el('weather').querySelectorAll('button')) button.disabled = pending || !el('weather-site').value;
}
function previewState(observe) {
  const box = el('preview'), image = box.querySelector('img');
  const revision = observe.stack_revision;
  const imageURL = observe.id && revision ? '/api/observe/v1/preview?'+new URLSearchParams({session:observe.id,revision}) : '';
  if (imageURL && image.getAttribute('src')!==imageURL) {
    if (observe.id!==image.dataset.session) box.hidden = true;
    image.dataset.session = observe.id;
    image.src = imageURL;
  } else if (!imageURL && (!run || run.state==='waiting' || run.state==='connecting')) {
    image.removeAttribute('src');
    box.hidden = true;
  }
  box.querySelector('figcaption').textContent = run ? modes[run.kind] : '';
  const stats = observe.stats;
  const readout = el('exposure');
  readout.hidden = !stats;
  if (stats) {
    const integration = observe.source==='alpaca'
      ? [['Nominal image integration',seconds(stats.nominal_integration_seconds)],
         ['Device-timed image integration',seconds(stats.integration_seconds)]]
      : [['Accepted integration',seconds(stats.integration_seconds)]];
    readout.replaceChildren(...[['Accepted exposures',stats.accepted],['Rejected exposures',stats.rejected],
      ...integration].flatMap(([label,value])=>{
      const term=document.createElement('dt'), detail=document.createElement('dd');
      term.textContent=label; detail.textContent=value ?? 'Unavailable'; return [term,detail];
    }));
  }
}
function weather(){
  const select=el('weather-site'), previous=select.value;
  select.replaceChildren(...permissions.map(site=>new Option(site.name,site.id)));
  if (permissions.some(site=>site.id===previous)) select.value=previous;
  const site=permissions.find(site=>site.id===select.value);
  show(el('weather-status'),site ? (site.enabled ? 'Automatic refresh allowed' : 'Automatic refresh off') : 'No configured observing site.');
}
function paint(data){
  run=data.run;
  connected=true;
  smartReassessment=data.smart_reassessment===true;
  const {observe = {}, fault}=data;
  permissions=data.weather_permissions||[];
  show(el('mode'),run && modes[run.kind]);
  el('status').textContent=fault||run?.reason||'No programme running.';
  if (run?.credit_warning) el('status').textContent+=' '+run.credit_warning;
  if (run && observe.status && data.observing_busy) el('status').textContent+=' '+observe.status;
  const attended = run?.kind==='attended';
  const position = run?.attended_review;
  const activeRun = run && (active.has(run.state)||resumable.has(run.state));
  const current = attended ? position?.current : run?.current?.visit;
  const next = attended ? position?.next : activeRun && run.programme?.visits?.[run.cursor+(current ? 1 : 0)];
  show(el('target'),current && (attended ? 'Review window now · '+reviewWindowLabel(current,position.timezone) : visitLabel(current)));
  show(el('next'),next && (attended ? 'Next review window · ' : 'Next · ')+reviewWindowLabel(next,run.timezone));
  show(el('elapsed'),reviewElapsedLabel(position?.elapsed));
  const visits=run?.programme?.visits||[];
  let progress='';
  if (['holodeck','physical'].includes(run?.kind)) {
    const total=run.records.some(row=>row.accepted_seconds===null)
      ? null : run.records.reduce((sum,row)=>sum+(row.accepted_seconds??0),0);
    progress=run.records.length+' visit outcomes · '+String(Math.max(0,visits.length-run.cursor))+' scheduled remaining · '+
      integrationLabel(total,run.kind==='physical'?'verified physical integration':'finalized simulated integration');
  }
  show(el('progress'),progress);
  el('controls').hidden=!run || ['completed','held','stopped'].includes(run.state);
  for (const button of el('controls').querySelectorAll('button')) {
    button.hidden=button.dataset.command==='resume' ? !resumable.has(run?.state) || (run.kind==='physical' && run.state==='interrupted')
      : button.dataset.command==='pause' && !['waiting','connecting','running','reassessing'].includes(run?.state);
  }
  const reviewTarget = attended && (current||next)?.target;
  el('attended').hidden=!reviewTarget;
  el('attended').href=reviewTarget ? '/observe?'+new URLSearchParams({target:reviewTarget}) : '/observe';
  el('results').hidden=!run?.records?.length;
  if (run?.records) items(el('results').querySelector('ol'),run.records.map(visitResult));
  previewState(observe);
  weather();
  review();
}
async function refresh() {
  if (pending || pollController) return;
  const current = new AbortController();
  pollController = current;
  try {
    const result = await api(endpoint,{signal:AbortSignal.any([current.signal,AbortSignal.timeout(30000)])});
    if (pollController===current) paint(result);
  } catch (error) {
    if (pollController!==current) return;
    connected=false;
    el('status').textContent=error.message+' Reconnecting…';
    review();
  } finally {
    if (pollController===current) pollController = undefined;
  }
}
el('preview').querySelector('img').addEventListener('load',()=>{el('preview').hidden=false;});
el('start').addEventListener('submit',event=>{
  event.preventDefault();
  const record=saved();
  const source=mode()==='recorded' ? {dataset:el('dataset').value,speed:Number(el('speed').value)} :
    {request:record?.input?.request,programme:record?.programme,assessed_at:record?.assessed_at};
  if(mode()==='physical')Object.assign(source,{profile:el('profile').value,outdoors:el('outdoors').checked});
  const dispatch=['holodeck','physical'].includes(mode());
  const body={action:'start',kind:mode(),source,acknowledge:el('consent').checked,
    adapt:dispatch && smartReassessment && el('adapt').checked,autofocus:dispatch && el('focus').checked};
  const description=JSON.stringify(body);
  if (description!==request?.description) request={description,id:newId().replaceAll('-','')};
  void disposeControl({...body,id:request.id});
});
for (const button of el('controls').querySelectorAll('button')) {
  button.addEventListener('click',()=>{if(run)void disposeControl({action:button.dataset.command,run:run.id});});
}
for (const button of el('weather').querySelectorAll('button')) {
  button.addEventListener('click',()=>void disposeControl({action:'weather',site:el('weather-site').value,enabled:button.dataset.forecast==='enable'}));
}
el('kind').addEventListener('change',()=>{el('consent').checked=false;el('outdoors').checked=false;review();});
for(const id of ['profile','outdoors'])el(id).addEventListener('change',review);
el('dataset').addEventListener('change',review);
el('consent').addEventListener('change',review);
el('weather-site').addEventListener('change',weather);
window.addEventListener('storage',review);
review();
void api('/api/observe/v1').then(data=>{
  for (const row of data.recorded_datasets||[]) if(row.available!==false && row.replayable!==false) {
    el('dataset').add(new Option(row.name||row.id,row.id));
  }
  review();
},()=>{});
void api('/api/telescopes/v1').then(inventory=>{
  for(const row of inventory.devices||[])if(row.source==='alpaca' && row.model_key==='s30-pro')
    el('profile').add(new Option(row.name,row.id));
  if([...el('profile').options].some(option=>option.value===inventory.selected_id))
    el('profile').value=inventory.selected_id;
  review();
},()=>{});
void refresh();
setInterval(refresh,1500);
