// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
const by=id=>document.getElementById('native-'+id);
const endpoint='/api/preservation/v1';
let token, timer, inventory='', current, actionError;
const fields=['policy','destination','mount','source'];
const values=()=>Object.fromEntries(fields.map(field=>[field,by(field).value.trim()]));
function trackDraft(){
  if(!current)return;
  const draft=values();
  const dirty=fields.some(field=>draft[field]!==current.settings[field]);
  if(by('storage-draft'))by('storage-draft').hidden=!dirty;
  document.dispatchEvent(new CustomEvent('asterielle:settings-draft',{detail:{name:'Capture storage',dirty}}));
}
const size=bytes=>new Intl.NumberFormat(undefined,{maximumFractionDigits:1}).format(bytes/1048576)+' MiB';
function selected(){
  return current?.sessions.find(row=>row.id===by('sync-session').value);
}
function details(){
  const row=selected();
  by('sync-details').textContent=row?[row.originals+' original FITS',row.expected!==null?row.expected+' frames declared by the stack filename':null,
    row.products+' products',row.preserved?'Previously preserved':null].filter(Boolean).join(' · '):'';
  by('sync').disabled=current?.busy||!row||!current.settings.destination;
}
function paint(value,load=false){
  current=value;
  if(load)for(const field of fields)by(field).value=value.settings[field];
  trackDraft();
  const cap=value.capacity;
  by('capacity').textContent=cap?.available?'Destination available · '+size(cap.available_bytes)+' free of '+size(cap.total_bytes):
    cap?'Destination unavailable. Check the selected filesystem.':'';
  const progress=Number.isFinite(value.bytes_total)?' · '+size(value.bytes_done)+' of '+size(value.bytes_total)+' · '+value.files+'/'+value.file_count+' files':'';
  by('sync-status').textContent=(actionError||value.message||'Choose a local capture destination and discover the sessions on your telescope.')+progress;
  const encoded=JSON.stringify(value.sessions);
  if(encoded!==inventory){
    const previous=by('sync-session').value;
    by('sync-session').replaceChildren(...value.sessions.map(row=>new Option(
      row.name+(row.kind==='unpaired'?' · unpaired originals':'')+(row.preserved?' · preserved':''),row.id)));
    if(value.sessions.some(row=>row.id===previous))by('sync-session').value=previous;
    inventory=encoded;
  }
  by('sync-selection').hidden=!value.sessions.length;
  by('pause').hidden=!value.busy;
  for(const button of by('storage-form').querySelectorAll('button'))button.disabled=value.busy;
  details();
}
async function api(body){
  const response=await fetch(endpoint,body?{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},
    body:JSON.stringify(body),signal:AbortSignal.timeout(10000)}:{cache:'no-store',signal:AbortSignal.timeout(6000)});
  const result=await response.json();
  if(!response.ok)throw Error(result.error||'Storage request failed.');
  return result;
}
function refresh(){
  clearTimeout(timer);
  if(document.hidden||!token)return;
  timer=setTimeout(async()=>{
    try{paint(await api());}catch{by('sync-status').textContent='Storage status unavailable. Try again when the observatory reconnects.';}
    refresh();
  },current?.busy?650:3500);
}
async function act(body){
  clearTimeout(timer);
  actionError=null;
  try{
    const result=await api(body);
    const draft=values();
    paint(result,body.action==='save'&&fields.every(field=>draft[field]===body[field]));
  }
  catch(error){actionError=error.message;by('sync-status').textContent=actionError;}
  refresh();
}
by('storage-form').onsubmit=event=>{
  event.preventDefault();
  void act({action:'save',...values()});
};
by('storage-form').addEventListener('input',trackDraft);
for(const action of ['check','discover','pause'])by(action).onclick=()=>act({action});
by('sync').onclick=()=>{if(selected())void act({action:'sync',id:selected().id});};
by('sync-session').onchange=details;
document.addEventListener('visibilitychange',refresh);
(async()=>{
  try{
    token=(await fetch('/api/settings/v1',{cache:'no-store'}).then(response=>response.json())).csrf_token;
    paint(await api(),true);
    refresh();
  }catch{by('sync-status').textContent='Private storage settings are unavailable. Sign in and reload.';}
})();
