// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {sessionFetch} from '/browser-session.js';

export function installOperatingContext(host,{onMode=()=>{},onError=()=>{}}={}) {
 const panel=document.createElement('section');
 panel.className='operating-context';
 panel.setAttribute('aria-label','Observatory mode and site');
 const mode=document.createElement('button'), note=document.createElement('p');
 mode.type='button';mode.hidden=true;note.setAttribute('role','status');
 const simulator=document.createElement('div'), model=document.createElement('select'), location=document.createElement('select');
 const site=document.createElement('select');
 function field(caption, input){const label=document.createElement('label');label.append(caption,input);return label;}
 const siteField=field('Observing site',site);
 siteField.hidden=simulator.hidden=true;
 simulator.append(field('Simulated telescope',model),field('Simulated site',location));
 panel.append(mode,note,siteField,simulator);host.append(panel);
 let context=null,pending=false;
 function options(input,values,value,empty){
  const signature=JSON.stringify(values);
  if(input.dataset.signature!==signature){
   input.replaceChildren(...(empty?[new Option(empty,'')]:[]),...values.map(([id,label])=>new Option(label,id)));
   input.dataset.signature=signature;
  }
  input.value=value||'';
 }
 function paint(value){
  if(!value)return;
  context=value;
  const synthetic=value.mode==='simulator';
  mode.hidden=false;
  mode.textContent=synthetic?'Exit Simulator':'Enter Simulator';
  onMode(synthetic,pending);
  mode.disabled=pending;
  simulator.hidden=!synthetic;
  siteField.hidden=synthetic;
  options(site,value.sites.map(({id,name})=>[id,name]),value.active_site_id,'Choose a site');
  options(model,Object.entries(value.simulator_models),value.simulator_model);
  options(location,Object.entries(value.simulator_sites),value.simulator_site);
  site.disabled=pending;
  model.disabled=location.disabled=pending;
 }
 async function request(action,fields){
  if(pending||!context)return;
  pending=true;note.textContent='';paint(context);
  try{
   const response=await sessionFetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});
   if(!response.ok)throw Error('Observatory settings are unavailable.');
   const settings=await response.json();
   const path=action==='site'?'/api/settings/v1':'/api/observe/v1';
   const body=action==='site'?{...settings.config,active_site_id:fields.id||null}:{action,...fields};
   const reply=await sessionFetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':settings.csrf_token},
    body:JSON.stringify(body),signal:AbortSignal.timeout(8000)});
   const data=await reply.json();
   if(!reply.ok)throw Error(data.error||'The observatory settings did not change.');
   if(data.operating_context)paint(data.operating_context);
   if(data.config){
    window.OpenSeestarConfig=data.config;
    document.dispatchEvent(new CustomEvent('openseestar:settings',{detail:data.config}));
   }
   document.dispatchEvent(new CustomEvent('asterielle:operating-context',{detail:data.operating_context||null}));
   if(action==='operating_mode'&&locationPath()!=='/observe')document.location.assign('/observe');
  }catch(error){note.textContent=error.message;onError();}
  finally{pending=false;paint(context);}
 }
 const locationPath=()=>document.location.pathname;
 const changeMode=mode=>request('operating_mode',{mode});
 mode.onclick=()=>changeMode(context.mode==='simulator'?'live':'simulator');
 model.onchange=location.onchange=()=>request('simulator_profile',{simulator_model:model.value,simulator_site:location.value});
 site.onchange=()=>request('site',{id:site.value});
 return {paint,changeMode};
}
