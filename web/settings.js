// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {validateSite,newId} from '/planner-model.js';
import {preferredMode} from '/observatory-preferences.js';
const $=id=>document.getElementById(id);
let config,token,step=0,editing=null,browserSites=[],dirty=false,saving=false;
// Network saves share the revisioned store; retain unsaved form fields in the DOM.
document.addEventListener('openseestar:network-saved',event=>{if(event.detail?.config&&(!config||event.detail.config.revision>=config.revision))config=event.detail.config;});
function markDirty(){dirty=true;$('unsaved-status').hidden=false;}
window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
document.addEventListener('click',event=>{
  const link=event.target.closest('a[href]');
  if(!dirty||!link||event.defaultPrevented||event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey||link.target==='_blank'||link.hasAttribute('download'))return;
  const url=new URL(link.href,location.href);
  if(url.hash&&url.pathname===location.pathname&&url.search===location.search)return;
  if(!window.confirm(saving?'A settings save is still pending. Leave and reload later to check its outcome?':'Leave Settings without saving your changes? Saved configuration will stay unchanged.'))event.preventDefault();
  else{dirty=false;$('unsaved-status').hidden=true;}
});
const message=text=>{$('setup-status').textContent=text;};
function fields(site) {
  editing=site?.id??null;$('setup-site-name').value=site?.name??'';
  $('setup-latitude').value=site?.latitude??'';$('setup-longitude').value=site?.longitude??'';$('setup-elevation').value=site?.elevation_m??0;
  if(site)$('setup-timezone').value=site.timezone;
  $('confirm-timezone').checked=!!site&&config.sites.some(s=>s.id===site.id);
}
function show(next){step=next;document.querySelectorAll('[data-step]').forEach(n=>{n.hidden=Number(n.dataset.step)!==step;});$('setup-back').hidden=step===0;$('setup-next').hidden=step===2;$('setup-save').hidden=step!==2;document.querySelector(`[data-step="${step}"] legend`).setAttribute('tabindex','-1');document.querySelector(`[data-step="${step}"] legend`).focus();if(step===2)$('setup-review').textContent=`${$('observatory-name').value}\n${$('setup-site-name').value}: ${$('setup-latitude').value}° N, ${$('setup-longitude').value}° E, ${$('setup-elevation').value} m\nTimezone: ${$('setup-timezone').value}\n${editing?'Update selected site':'Add a new configured site'}; other sites retained.\nExplicit hardware connections only.\nCurrent local URL: ${location.origin} · no rebind/restart.`;}
function validStage(index){for(const input of document.querySelectorAll(`[data-step="${index}"] input`)){if(!input.checkValidity()){show(index);input.reportValidity();return false;}}try{new Intl.DateTimeFormat('en',{timeZone:$('setup-timezone').value});}catch{if(index===1){message('Confirm a valid IANA timezone.');return false;}}return true;}
async function start(){
  try{
    const response=await fetch('/api/settings/v1',{signal:AbortSignal.timeout(5000)});if(!response.ok)throw new Error('Local settings unavailable');const data=await response.json();
    if(!data.config)throw new Error('Settings recovery required. Original file is preserved. Repair a copy or launch with a separate --data-dir; this wizard will not reset it.');
    if(!config||data.config.revision>=config.revision)config=data.config;token=data.csrf_token;$('observatory-name').value=config.observatory_name;
    $('settings-experience').value=config.experience_level;$('save-experience').disabled=false;
    $('save-experience').addEventListener('click',async()=>{
      $('save-experience').disabled=true;
      try{const response=await fetch('/api/settings/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify({...config,experience_level:$('settings-experience').value}),signal:AbortSignal.timeout(10000)}),result=await response.json();if(!response.ok)throw new Error();config=result.config;window.OpenSeestarConfig=config;document.body.dataset.experience=config.experience_level;document.dispatchEvent(new CustomEvent('openseestar:settings',{detail:config}));$('experience-status').textContent='Presentation saved. Individual details can still be opened at any level.';}
      catch{$('experience-status').textContent='Save was not confirmed. Reload before retrying; existing settings are preserved.';}
      finally{$('save-experience').disabled=false;}
    });
    const option=(id,text)=>{const n=document.createElement('option');n.value=id;n.textContent=text;return n;};
    $('configured-site').replaceChildren(option('','Add a new site'),...config.sites.map(s=>option(s.id,s.name+' · '+s.timezone)));
    $('configured-site').value=config.active_site_id??'';fields(config.sites.find(s=>s.id===config.active_site_id));
    if(!config.sites.length){const browserZone=Intl.DateTimeFormat().resolvedOptions().timeZone;const suggested=data.suggested_timezone??browserZone;$('setup-timezone').value=suggested??'';$('timezone-suggestion').textContent=suggested?`Suggested ${data.suggested_timezone?'system':'browser'} timezone: ${suggested}. This is not a location determination; confirm or override.`:'No reliable timezone suggestion. Enter an IANA name and confirm.';}
    try{const raw=localStorage.getItem('openseestar.planner');if(raw&&raw.length<=262144){const old=JSON.parse(raw);if(old.schema_version===1&&Array.isArray(old.sites))browserSites=old.sites.filter(s=>{try{validateSite(s);return true;}catch{return false;}});}}catch{}
    browserSites.forEach(s=>$('browser-site').append(option(s.id,s.name+' · '+s.timezone)));
    $('copy-browser-site').disabled=!browserSites.length;
    $('configured-site').addEventListener('change',()=>fields(config.sites.find(s=>s.id===$('configured-site').value)));
    $('copy-browser-site').addEventListener('click',()=>{const old=browserSites.find(s=>s.id===$('browser-site').value);if(old){fields({...old,id:newId()});editing=null;$('configured-site').value='';message('Site copied into form; original browser data remains unchanged. Confirm elevation and timezone before saving.');}});
    $('setup-timezone').addEventListener('input',()=>{$('confirm-timezone').checked=false;});
    $('setup-back').addEventListener('click',()=>show(step-1));$('setup-next').addEventListener('click',()=>{if(validStage(step))show(step+1);});
    $('setup-form').addEventListener('input',markDirty);$('setup-form').addEventListener('change',markDirty);
    $('copy-browser-site').addEventListener('click',markDirty);
    $('setup-form').addEventListener('submit',async event=>{
      event.preventDefault();if(step!==2){if(validStage(step))show(step+1);return;}if(!validStage(0)||!validStage(1))return;
      const candidate=structuredClone(config),site={id:editing??newId(),name:$('setup-site-name').value.trim(),latitude:$('setup-latitude').valueAsNumber,longitude:$('setup-longitude').valueAsNumber,elevation_m:$('setup-elevation').valueAsNumber,timezone:$('setup-timezone').value.trim()};
      const index=candidate.sites.findIndex(s=>s.id===site.id);if(index<0)candidate.sites.push(site);else candidate.sites[index]=site;
      candidate.active_site_id=site.id;candidate.observatory_name=$('observatory-name').value.trim();candidate.completed=true;
      saving=true;$('setup-save').disabled=true;
      try{const saved=await fetch('/api/settings/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify(candidate),signal:AbortSignal.timeout(10000)});const result=await saved.json();if(!saved.ok)throw new Error(result.error);config=result.config;saving=false;dirty=false;$('unsaved-status').hidden=true;location.assign('/planner');}
      catch(error){saving=false;message('Settings save was not confirmed: '+error.message+'. Reload before retrying; preserved data/backups have not been reset.');$('setup-save').disabled=false;}
    });
    $('setup-form').hidden=false;message(config.completed?'Edit observatory settings and sites. Changes require explicit review/save.':'First-run setup · existing browser plans/sites are preserved.');show(new URLSearchParams(location.search).get('from')==='planner'?1:0);
  }catch(error){message(error.message);}
}
start();
