// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Explicit filter actions only; page load and painting never contact the telescope. */
const node=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
export function nativeFilterControl({api,context,accept,host:providedHost,operational=false,prepare=null,beginHandoff=null,technicalHost=null}){
 const host=providedHost||document.getElementById('remote-panel');if(!host)return {paint(){}};
 const panel=node('section');panel.className='remote-native native-filter';panel.setAttribute('aria-label','Telephoto filter control');
 const title=node('h3','Telephoto filter'),status=node('p'),source=node('p'),reason=node('p'),consent=node('label'),check=node('input');
 status.setAttribute('role','status');source.className=reason.className='small';check.type='checkbox';
 consent.className='check-label';consent.append(check,document.createTextNode(' I’m supervising this filter change; no other controller or imaging operation is active.'));
 const actions=node('div');actions.className='remote-actions';const read=node('button','Read filter · no changes');
 const choices=[['IR/CUT',1],['LP',2]].map(([name,position])=>({name,position,button:node('button','Select '+name)}));
 actions.append(read,...choices.map(c=>c.button));
 const details=node('details');details.append(node('summary','Technical diagnostics'));const receipt=node('pre');details.append(receipt,node('p','Native protocol mapping: position 1 IR/CUT, position 2 LP. Position selection/readback was verified on S30 Pro firmware 9.75; optical response is not calibrated. Changes require tracking off and cameras disconnected or locally owned and idle. Fresh checks run on the server. No automatic filter recommendations, retry or rollback. This does not change existing images.'));
 if(operational)details.append(source,consent);
 panel.append(title,status,...(operational?[]:[source,consent]),actions,reason,details);if(host.dataset.manualControl==='true')host.querySelector('.remote-controls').after(panel);else host.querySelector('.remote-controls').before(panel);
 if(technicalHost){details.querySelector('summary').textContent='Filter';technicalHost.append(details);}
 let pending=false,selecting=false,unknown=false,message='',checkedProfile=null;
 async function send(action,extra={}){
  const {profile}=context();if(!profile||pending)return;
  pending=true;message='';paint();
  try{if(prepare)await prepare(profile.id);accept(await api('/api/telescopes/v1',{action,id:profile.id,...extra}));unknown=false;return true;}
  catch(e){if([400,403,409].includes(e.status))message=e.message;else{unknown=true;message='Response unavailable. Read backend state before continuing; no filter command was retried.';}}
  finally{pending=false;paint();}
 }
 for(const button of [read,...choices.map(c=>c.button)]){button.type='button';button.onkeydown=e=>{if(e.repeat&&['Enter',' '].includes(e.key))e.preventDefault();};}
 read.onclick=async()=>{
  if(unknown){pending=true;paint();try{accept(await api('/api/telescopes/v1'));unknown=false;message='Backend state refreshed. Read filter explicitly to verify its current position.';}catch{message='Backend state still unavailable; no filter command repeated.';}finally{pending=false;paint();}}
  else send('native_filter_read');
 };
 for(const c of choices)c.button.onclick=()=>{
  if(!c.button.disabled&&(operational||window.confirm(`Move the physical filter to ${c.name}? Confirm tracking is off, cameras are disconnected or owned here and idle, and no other controller is active. One command; no automatic retry.`)))
   selectFilter(c);
 };
 async function selectFilter(choice){
  if(!operational){await send('native_filter_select',{position:choice.position,supervised:true,no_other_controller:true,confirmation:'SET FILTER '+choice.name});return;}
  selecting=true;paint();
  const key=context().profile?.id;
  const finish=beginHandoff?.();
  let verified=false;
  try{
   if(!await send('native_filter_read'))return;
   const reading=await waitForFilter(key);
   if(!reading?.fresh||!reading.wheel_idle||reading.unsafe||reading.phase!=='observed'){
    message='Could not verify an idle filter. No filter change sent.';return;
   }
   if(reading.position===choice.position){verified=true;return;}
   if(!await send('native_filter_select',{position:choice.position,supervised:true,no_other_controller:true,confirmation:'SET FILTER '+choice.name}))return;
   const result=await waitForFilter(key);
   verified=result?.phase==='complete'&&result.fresh&&result.wheel_idle&&!result.unsafe&&result.position===choice.position;
   if(!verified)message='Could not verify the filter change. Check Technical diagnostics.';
  }finally{selecting=false;finish?.(verified);paint();}
 }
 async function waitForFilter(key){
  for(let i=0;i<80;i++){
   const p=context().profile;
   if(p?.id!==key)return null;
   if(p.native_filter&&!p.native_filter.busy)return p.native_filter;
   await new Promise(resolve=>setTimeout(resolve,400));
  }
  return null;
 }
 check.onchange=()=>paint();
 function paint(){
  const c=context(),s=c.profile?.native_filter;panel.hidden=c.simulation||!s||c.profile?.model_key!=='s30-pro';if(panel.hidden)return;
  if(checkedProfile!==c.profile.id){checkedProfile=c.profile.id;check.checked=false;}
  const busy=pending||selecting||s.busy||c.operation?.state==='running'&&!(operational&&c.operation.action==='scenery_live');
  const fresh=s.fresh&&s.age_seconds!==null&&Date.now()-Date.parse(s.observed_at)<30000;
  const name=s.position===1?'IR/CUT':s.position===2?'LP':s.position===0?'Dark position':'Unknown';
  if(operational)read.hidden=!s.unsafe&&!unknown;
  status.textContent=operational&&fresh&&!busy&&!s.unsafe?`Current filter: ${name}`:operational&&!fresh&&!s.unsafe&&!s.busy?'':s.busy?'Checking / changing filter…':s.phase==='uncertain'?'Filter outcome uncertain · read current state; no retry':s.phase==='blocked'?'Filter check refused · no selection command sent':s.observed_at?`${fresh?'Reported':'Last reported'} filter: ${name} · ${s.wheel_idle?'wheel idle reported':'wheel idle not verified'}${fresh?'':' · stale / unavailable'}`:'Filter position unknown · read it explicitly.';
  source.textContent=`${s.source==='synthetic_fixture'?'SYNTHETIC PEER':'Native Seestar protocol'}${s.observed_at?' · '+s.observed_at:''} · position readback; optical response unqualified`;
  read.disabled=busy||!s.enabled||!c.fresh;
  for(const x of choices)x.button.disabled=busy||unknown||!s.enabled||!c.fresh||s.unsafe||(!operational&&(!fresh||!s.wheel_idle||!check.checked))||(fresh&&s.position===x.position);
  reason.textContent=message||s.error||(!s.enabled?'Supervised device controls are disabled in this backend.':!c.fresh?'Current backend state unavailable.':operational?'Selection checks the current filter first and pauses Live View while the filter changes.':!fresh?'Read the current filter before selecting.':!s.wheel_idle?'The wheel is not verified idle.':!check.checked?'Confirm supervision before selecting IR/CUT or LP.':'Tracking must be off; cameras must be disconnected or owned here and idle. Server checks run again before any change.');
  const evidence=s.command_receipt||s.result;
  receipt.hidden=!evidence||!Object.keys(evidence).length;
  receipt.textContent=receipt.hidden?'':JSON.stringify(evidence,null,2);
  if(operational&&!s.enabled)details.hidden=true;
 }
 return {paint};
}
