// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// One shared backend coordinator. No telescope sockets, timers or automatic steps.
export function surveyControl({api,profile,state,accept}){
 const host=document.getElementById('survey-controls');if(!host)return {paint(){}};
 const node=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
 const heading=node('h3','Supervised indoor survey'),status=node('p'),detail=node('p'),progress=node('progress'),positions=node('ol');
 status.setAttribute('role','status');detail.className='small';progress.max=3;progress.value=0;progress.setAttribute('aria-label','Preserved survey positions');
 const label=node('label'),supervised=node('input');supervised.type='checkbox';label.className='check-label';
 const authorizationText=document.createTextNode('');label.append(supervised,authorizationText);
 const actions=node('div'),start=node('button','Start survey · three photographs'),next=node('button','Move to next position'),confirm=node('button','Expected position, stationary, no warning · capture'),stop=node('button','Stop survey');
 for(const b of [start,next,confirm,stop]){b.type='button';b.onkeydown=e=>{if(e.repeat&&['Enter',' '].includes(e.key))e.preventDefault();};actions.append(b);}
 host.replaceChildren(heading,status,detail,progress,label,actions,positions);
 let pending=false,message='',uncertain=false;
 async function send(action,extra={}){
  if(action!=='survey_stop'&&(pending||uncertain))return;
  const p=profile();if(!p)return;pending=true;message='';paint();
  try{accept(await api('/api/telescopes/v1',{action,id:p.id,...extra}));uncertain=false;}
  catch(e){if([400,403,409].includes(e.status))message=e.message;else{uncertain=true;message='Response lost. Read current backend status; no operation was repeated.';}}
  finally{pending=false;paint();}
 }
 start.onclick=()=>{if(supervised.checked)send('survey_start',state()?.mode==='horizontal_test'?{authorized:true,clearance_confirmed:true,no_other_controller:true,confirmation:'OWNER AUTHORIZED 10 DEGREE HORIZONTAL TEST'}:{supervised:true,no_other_controller:true});};
 next.onclick=()=>send('survey_next');confirm.onclick=()=>send('survey_confirm',{stationary_expected_no_warning:true});stop.onclick=()=>send('survey_stop');
 supervised.onchange=paint;
 function paint(){
  const s=state(),p=profile();const matching=!s?.profile_id||s.profile_id===p?.id,enabled=s?.enabled&&matching;
  const horizontal=s?.mode==='horizontal_test';
  heading.textContent=horizontal?'Owner-authorized 10° horizontal test':'Supervised indoor survey';
  start.textContent=horizontal?'Start authorized 10° horizontal test':'Start survey · three photographs';
  authorizationText.textContent=horizontal?' The owner authorizes this single indoor test and confirms full movement/cable clearance, stable Alt/Az setup and no other controller. Verification uses device readbacks; physical observation is not claimed.':' I’m watching the telescope; it is open, clear, stationary, in Alt/Az, with no warning or other controller.';
  confirm.textContent=horizontal?'Expected rotation, stationary, no warning':'Expected position, stationary, no warning · capture';
  stop.textContent=horizontal?'Stop horizontal test':'Stop survey';
  const active=s&&!['idle','complete','stopped','blocked'].includes(s.phase),busy=s?.busy;
  const names={idle:'No survey started.',checking:'Checking current device state…',moving:'One bounded axis pulse in progress…',stopping_axis:'Sending the planned zero-rate axis stop…',capturing:'Capturing one position through the existing camera pipeline…',awaiting_physical:'Verify the expected position is stationary and shows no warning.',ready_next:'Photograph saved. Ready for the next approved position.',complete:'Three real positions preserved.',stopped:'Survey stopped. Saved originals retained.',uncertain:'Outcome uncertain. No next movement or exposure will run.',interrupted:'Previous survey interrupted. No command was replayed.',blocked:'Survey blocked before further work.'};
  if(s?.phase==='complete')names.complete=s.source==='synthetic_fixture'?'Three SYNTHETIC fixture positions preserved.':s.source==='native_alpaca'?'Three real hardware positions preserved.':'Three positions preserved; source unverified.';
  if(horizontal){names.idle='One owner-authorized attempt, currently not started.';names.awaiting_physical='Verify the expected rotation is stationary with no warning.';names.complete=s.source==='synthetic_fixture'?'SYNTHETIC horizontal test verified.':'Horizontal test verified by reported mount coordinates; no physical observation claimed.';names.stopped='Horizontal test stopped. No further movement or photograph follows.';}
  status.textContent=message||(!enabled?'Survey execution is disabled in this backend.':names[s.phase]||s.phase);
  detail.textContent=s?.error||(horizontal?'One primary-axis request at 0.25°/s for at most 40 s, then one independent zero-rate stop. Nominal +10° in reported mount azimuth, not a geographic bearing. Both cameras must be disconnected; no photographs, tracking, GoTo or automatic Park. Stop ends the pulse early; a missing stop acknowledgement remains uncertain.':'Fixed sequence: baseline image, one primary-axis pulse, then one secondary-axis pulse. Each pulse: 0.25°/s for 1 s, then zero rate. Camera 1: 0.05 s, unchanged settings. Stop halts scheduling and requests the active axis stop; it does not abort a camera or Park.');
  const finished=s?.phase==='complete'||s?.phase==='stopped'&&(horizontal||s?.positions?.length>0)||horizontal&&s?.id&&!active;
  progress.max=horizontal?1:3;progress.hidden=!s?.id;
  if(horizontal&&busy)progress.removeAttribute('value');else progress.value=horizontal?(s?.phase==='complete'?1:0):s?.positions?.length||0;
  progress.setAttribute('aria-label',horizontal?'Horizontal test verification':'Preserved survey positions');label.hidden=!enabled||active||finished;
  start.hidden=!enabled||active||finished;start.disabled=pending||uncertain||!supervised.checked||busy||!p;
  next.hidden=horizontal||s?.phase!=='ready_next';next.disabled=pending||uncertain||busy;
  confirm.hidden=s?.phase!=='awaiting_physical';confirm.disabled=pending||uncertain||busy;
  stop.hidden=!active;stop.disabled=!matching;
  const signature=JSON.stringify(horizontal?s?.last_movement:s?.positions||[]);
  if(positions.dataset.signature!==signature){positions.dataset.signature=signature;
   if(horizontal){const r=s?.last_movement,rows=[];
    if(r?.before)rows.push(node('li',`Before · reported mount Alt ${r.before.altitude.toFixed(3)}°, Az ${r.before.azimuth.toFixed(3)}°`));
    if(r?.after)rows.push(node('li',`After · reported mount Alt ${r.after.altitude.toFixed(3)}°, Az ${r.after.azimuth.toFixed(3)}° · change Alt ${r.delta_altitude_degrees.toFixed(3)}°, Az ${r.delta_azimuth_degrees.toFixed(3)}°`));
    if(r)rows.push(node('li',`${r.source==='synthetic_fixture'?'SYNTHETIC fixture':r.source==='native_alpaca'?'Native Alpaca readbacks':'Source unverified'} · start ${r.start_accepted?'acknowledged':'unverified'} · zero-rate stop ${r.stop_accepted?'acknowledged':'unverified'} · geographic orientation unqualified`));
    positions.replaceChildren(...rows);
   }else positions.replaceChildren(...(s?.positions||[]).map((x,i)=>node('li',`Position ${i+1} · original saved · reported mount Alt ${x.bracket.after.altitude.toFixed(3)}°, Az ${x.bracket.after.azimuth.toFixed(3)}° · geographic orientation/FOV unqualified`)));
  }
 }
 return {paint};
}
