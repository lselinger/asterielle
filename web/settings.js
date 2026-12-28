// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {hasSiteZone} from '/observing-time.js';
import {validateSite,newId} from '/planner-model.js';

const $=id=>document.getElementById(id);
const message=text=>{$('setup-status').textContent=text;};
const review=$('setup-review-dialog');
const categories=[...document.querySelectorAll('.settings-categories a')];
const drafts=new Set();
let config,token,editing=null,browserSites=[],saving=false,proposal,siteBaseline,selectedSite='';

function markDraft(name,dirty){
  if(dirty)drafts.add(name);
  else drafts.delete(name);
  $('unsaved-status').hidden=!drafts.size;
  $('unsaved-status').textContent=drafts.size?'Unsaved changes · '+[...drafts].join(', '):'';
}
document.addEventListener('asterielle:settings-draft',event=>markDraft(event.detail.name,event.detail.dirty));
document.addEventListener('asterielle:settings-signed-out',()=>drafts.clear());
window.addEventListener('beforeunload',event=>{
  if(drafts.size||saving){event.preventDefault();event.returnValue='';}
});

function category(focus=false){
  const hash=location.hash.slice(1);
  const aliases={setup:'identity',sites:'site','network-access':'network'};
  const offered=aliases[hash]??hash;
  const target=document.getElementById(offered)?.closest('.settings-section')?.id||
    (new URLSearchParams(location.search).get('from')==='planner'?'site':'identity');
  for(const link of categories){
    const active=link.hash==='#'+target;
    $(link.hash.slice(1)).hidden=!active;
    if(active)link.setAttribute('aria-current','location');
    else link.removeAttribute('aria-current');
  }
  if(focus){
    const heading=$(target).querySelector('h2');
    heading.tabIndex=-1;
    heading.focus();
  }
}
category();
window.addEventListener('hashchange',()=>category(true));
$('settings-appearance').onclick=()=>{
  const appearance=document.querySelector('.identity-appearance:not([hidden])');
  if(appearance){
    appearance.open=true;
    appearance.querySelector('summary').focus();
    return;
  }
  $('theme-select')?.focus();
};

document.addEventListener('openseestar:network-saved',event=>{
  const updated=event.detail?.config;
  if(updated&&config&&updated.revision>=config.revision){
    // A network save can advance the revision. Keep our edit baseline if
    // unrelated changes also reached the store in another window.
    if(config.observatory_name===updated.observatory_name&&config.completed===updated.completed&&
       config.active_site_id===updated.active_site_id&&JSON.stringify(config.sites)===JSON.stringify(updated.sites)){
      config=updated;
    }
  }
});

const siteInputs=['setup-site-name','setup-latitude','setup-longitude','setup-elevation','setup-timezone','confirm-timezone'];
const siteSnapshot=()=>JSON.stringify(siteInputs.map(id=>id==='confirm-timezone'?$(id).checked:$(id).value));
function updateDrafts(){
  markDraft('Observatory identity',$('observatory-name').value.trim()!==config.observatory_name);
  markDraft('Observing sites',siteBaseline!==siteSnapshot()||selectedSite!==(config.active_site_id??''));
}
function fields(site){
  editing=site?.id??null;
  $('setup-site-name').value=site?.name??'';
  $('setup-latitude').value=site?.latitude??'';
  $('setup-longitude').value=site?.longitude??'';
  $('setup-elevation').value=site?.elevation_m??0;
  if(site)$('setup-timezone').value=site.timezone;
  $('confirm-timezone').checked=!!site&&config.sites.some(item=>item.id===site.id);
  siteBaseline=siteSnapshot();
}
function showSaved(){
  $('identity-saved').textContent='Saved name · '+config.observatory_name;
  $('identity-form').querySelector('button').textContent=config.completed?'Review identity':'Continue to observing site';
  const site=config.sites.find(item=>item.id===config.active_site_id);
  $('site-saved').textContent=site?'Saved default · '+site.name+' · '+site.timezone:'No default observing site saved.';
}
function options(){
  const picker=$('configured-site');
  picker.replaceChildren(new Option('Add a new site',''),...config.sites.map(site=>new Option(site.name+' · '+site.timezone,site.id)));
  picker.value=selectedSite;
}
function validSite(){
  if(!$('site-form').reportValidity())return false;
  if(!hasSiteZone($('setup-timezone').value.trim())){message('Enter a valid IANA timezone and confirm it.');$('setup-timezone').focus();return false;}
  return true;
}
function openReview(scope){
  if(saving)return;
  const firstSetup=!config.completed;
  const identity=scope==='identity'||firstSetup;
  const site=scope==='site'||firstSetup;
  if(identity&&!$('identity-form').checkValidity()){
    location.hash='#identity';
    category();
    $('identity-form').reportValidity();
    return;
  }
  if(site){
    if(firstSetup&&scope==='identity'){
      location.hash='#site';
      category();
      message('Choose or add an observing site to finish first-time setup.');
      return;
    }
    if(!validSite())return;
  }
  const candidate=structuredClone(config);
  const lines=[];
  if(identity){
    candidate.observatory_name=$('observatory-name').value.trim();
    if(!candidate.observatory_name){message('Enter an observatory name.');return;}
    lines.push('Observatory name · '+candidate.observatory_name);
  }
  if(site){
    const item={id:editing??newId(),name:$('setup-site-name').value.trim(),latitude:$('setup-latitude').valueAsNumber,
      longitude:$('setup-longitude').valueAsNumber,elevation_m:$('setup-elevation').valueAsNumber,timezone:$('setup-timezone').value.trim()};
    if(!item.name){message('Enter a site name.');return;}
    const index=candidate.sites.findIndex(saved=>saved.id===item.id);
    if(index<0)candidate.sites.push(item);
    else candidate.sites[index]=item;
    candidate.active_site_id=item.id;
    candidate.completed=true;
    lines.push('Default site · '+item.name+' · '+item.latitude+'°, '+item.longitude+'° · '+item.elevation_m+' m · '+item.timezone);
  }
  proposal={candidate,identity,site};
  $('setup-review').textContent=lines.join('\n');
  $('setup-review-error').textContent='';
  review.showModal();
}
$('setup-back').onclick=()=>review.close();
review.addEventListener('cancel',event=>{if(saving)event.preventDefault();});
$('setup-save').onclick=async()=>{
  if(saving||!proposal)return;
  const {candidate,identity,site}=proposal;
  saving=true;
  $('setup-back').disabled=$('setup-save').disabled=true;
  try{
    const response=await fetch('/api/settings/v1',{method:'POST',headers:{'Content-Type':'application/json',
      'X-OpenSeestar-CSRF':token},body:JSON.stringify(candidate),signal:AbortSignal.timeout(10000)});
    const result=await response.json();
    if(!response.ok)throw Error(result.error);
    config=result.config;
    if(identity)$('observatory-name').value=config.observatory_name;
    if(site){
      selectedSite=config.active_site_id??'';
      options();
      fields(config.sites.find(item=>item.id===selectedSite));
    }
    updateDrafts();
    showSaved();
    review.close();
    message('Local settings saved.');
  }catch(error){
    $('setup-review-error').textContent='Save was not confirmed. '+error.message+' Copy any draft values before reloading to check.';
  }finally{
    saving=false;
    $('setup-back').disabled=$('setup-save').disabled=false;
  }
};

async function start(){
  try{
    const response=await fetch('/api/settings/v1',{signal:AbortSignal.timeout(5000)});
    if(!response.ok)throw Error('Local settings unavailable. Reload to retry.');
    const data=await response.json();
    if(!data.config)throw Error('Settings recovery required. The original file is preserved. Repair a copy or launch with a separate data directory.');
    config=data.config;
    token=data.csrf_token;
    $('observatory-name').value=config.observatory_name;
    selectedSite=config.active_site_id??'';
    options();
    fields(config.sites.find(site=>site.id===selectedSite));
    if(!config.sites.length){
      const suggested=data.suggested_timezone??Intl.DateTimeFormat().resolvedOptions().timeZone;
      $('setup-timezone').value=suggested??'';
      $('timezone-suggestion').textContent=suggested?'Suggested timezone · '+suggested+'. Confirm or override it.':'Enter a valid IANA timezone.';
      siteBaseline=siteSnapshot();
    }
    try{
      const raw=localStorage.getItem('openseestar.planner');
      if(raw&&raw.length<=262144){
        const old=JSON.parse(raw);
        if(old.schema_version===1&&Array.isArray(old.sites)){
          browserSites=old.sites.filter(site=>{try{validateSite(site);return true;}catch{return false;}});
        }
      }
    }catch{/* Local site drafts do not require browser plans. */}
    browserSites.forEach(site=>$('browser-site').append(new Option(site.name+' · '+site.timezone,site.id)));
    $('copy-browser-site').disabled=!browserSites.length;
    $('configured-site').onchange=()=>{
      const next=$('configured-site').value;
      if(siteBaseline!==siteSnapshot()&&!window.confirm('Replace the unsaved fields with the selected site?')){
        $('configured-site').value=selectedSite;
        return;
      }
      selectedSite=next;
      fields(config.sites.find(site=>site.id===next));
      updateDrafts();
    };
    $('copy-browser-site').onclick=()=>{
      const previous=browserSites.find(site=>site.id===$('browser-site').value);
      if(!previous||siteBaseline!==siteSnapshot()&&!window.confirm('Replace the unsaved fields with this browser site?'))return;
      const baseline=siteBaseline;
      fields(previous);
      siteBaseline=baseline;
      editing=null;
      selectedSite=$('configured-site').value='';
      updateDrafts();
      message('Browser site copied into the form. Confirm elevation and timezone before saving.');
    };
    $('setup-timezone').addEventListener('input',()=>{$('confirm-timezone').checked=false;});
    for(const scope of ['identity','site']){
      const form=$(scope+'-form');
      form.addEventListener('input',updateDrafts);
      form.onsubmit=event=>{event.preventDefault();openReview(scope);};
      form.hidden=false;
    }
    showSaved();
    message(config.completed?'':'First-time setup · confirm an observatory name and a default observing site.');
  }catch(error){message(error.message);}
}
start();
