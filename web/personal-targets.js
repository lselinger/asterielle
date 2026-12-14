// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Explicit catalogue enrichment only. No telescope endpoints or automatic internet calls.
const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
export function installPersonalTargets({host,onSaved}){
 const box=node('details');box.className='identity-review personal-target-tools';const summary=node('summary','Missing a target? Add it manually');box.append(summary);
 const intro=node('p','Save a personal target for offline use using independently verified J2000 coordinates. Online resolution is unavailable. Moving objects such as Mars need a time-dependent position.');intro.className='small muted';box.append(intro);
 const status=node('p');status.setAttribute('role','status');
 const form=node('form'),fields={};
 const field=(name,label,type,value='')=>{const wrap=node('label',label),input=node('input');input.name=name;input.type=type;input.value=value;input.required=true;wrap.append(input);form.append(wrap);fields[name]=input;return input;};
 field('name','Target name or designation','text').maxLength=100;
 const ra=field('ra_hours','Right ascension · decimal hours (J2000)','number');ra.min='0';ra.max='23.999999999';ra.step='any';
 const dec=field('dec_degrees','Declination · decimal degrees (J2000)','number');dec.min='-90';dec.max='90';dec.step='any';
 field('source_note','Coordinate source / your notes','text').maxLength=500;
 const save=node('button','Save manual target');save.type='submit';form.append(save);
 let busy=false,parent=null;
 const framing=node('p');framing.hidden=true;form.prepend(framing);
 const clear=node('button','Create an independent target');clear.type='button';clear.hidden=true;
 clear.onclick=()=>{parent=null;framing.hidden=true;clear.hidden=true;save.textContent='Save manual target';form.reset();fields.name.focus();};
 form.append(clear);
 box.startManual=()=>clear.onclick();
 box.frameTarget=target=>{
  parent=target;box.open=true;
  framing.hidden=false;framing.textContent='New framing for '+target.name+'. This creates a separate target at the saved centre.';
  save.textContent='Save framing as target';clear.hidden=false;
  fields.name.value=(target.name.slice(0,88)+' framing').trim();
  ra.value=target.ra_hours;dec.value=target.dec_degrees;
  fields.source_note.value='User-adjusted framing for '+target.name;
  fields.name.focus();
 };
 async function request(value){
  const settings=await fetch('/api/settings/v1',{signal:AbortSignal.timeout(5000)});if(!settings.ok)throw Error('Sign in or restore the backend connection first.');const {csrf_token}=await settings.json();
  const r=await fetch('/api/catalogue/v1/personal',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf_token},body:JSON.stringify(value),signal:AbortSignal.timeout(35000)});
  const data=await r.json();if(!r.ok)throw Error(data.error||'Target action unavailable');return data;
 }
 async function task(action){if(busy)return;busy=true;save.disabled=true;try{await action();}catch(e){status.textContent=e.name==='TimeoutError'?'Request timed out. Check the local catalogue before saving again; no automatic retry was sent.':e.message;}finally{busy=false;save.disabled=false;}}
 async function saved(data){await onSaved(data.target);status.textContent=data.target.name+' saved in this installation’s personal collection. Available offline; no telescope command sent.';}
 form.onsubmit=e=>{e.preventDefault();task(async()=>{status.textContent='Saving manual J2000 position…';const data=await request({action:parent?'add_framing':'add_manual',...(parent?{parent_id:parent.id}:{}),target:{name:fields.name.value.trim(),ra_hours:ra.valueAsNumber,dec_degrees:dec.valueAsNumber,frame:'J2000',type:'unknown',source_note:fields.source_note.value.trim()}});await saved(data);});};
 box.append(node('h3','Manual target · works offline'),form,status);host.append(box);return box;
}
