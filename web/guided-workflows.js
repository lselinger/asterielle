// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Instruction only: no API requests, control clicks, navigation or device authority. */
import {formatDuration} from '/planner-model.js';
const KEY='openseestar.guides.v1',SESSION='openseestar.guide-active.v1';
const node=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n;};
function finiteGoal(minutes) {
 if(!Number.isFinite(minutes))return false;
 const seconds=Math.round(minutes*60);
 return seconds>=1&&seconds<=43200&&minutes===seconds/60;
}
const targetValid=t=>t&&typeof t.id==='string'&&Number.isFinite(t.ra_hours)&&Number.isFinite(t.dec_degrees)&&['J2000','ICRS','FK5'].includes(t.frame);
const configKey=c=>c?JSON.stringify([c.target?.id,c.origin?.planId,c.origin?.entryId,c.minutes,c.exposure,c.source,c.camera,c.mode,c.count,c.durationApplied]):null;
const sameOrigin=(c,p)=>c?.origin?.planId===p.planId&&c?.origin?.entryId===p.entryId&&c.target?.id===p.targetId;
export const imagingGuide={id:'plan-imaging',name:'Plan an Imaging Session',description:'Choose a real catalogue target, plan its integration and review capture readiness. No imaging or telescope actions are performed.',steps:[
 {id:'discover',title:'Discover a target',hint:'Open Explore Sky. Search a familiar name, then choose an identity suggestion. Coordinates come from the catalogue, never the guide.',more:'Try M31 or Orion. Choose the exact identity in the suggestion list; related objects remain distinct.'},
 {id:'plan',title:'Create or select a plan',hint:'Open Plan. Create a named plan, or select an existing one. A plan stores intent; it is not a capture session.',more:'Your selected target stays in the guide while you choose a destination. Existing plans and notes are preserved.'},
 {id:'target',title:'Add the selected target',hint:'Return to Explore Sky and add the selected identity to your chosen plan. If it is already present once, the guide will reuse it.',more:'For duplicate occurrences, open the intended entry and choose Configure Capture. The guide will not guess which occurrence you mean.'},
 {id:'goal',title:'Choose the integration goal',hint:'Open the target inspector and find the integration field. Edit and save it, or keep its current valid goal. This is total exposure integration, not one exposure or the night’s elapsed window.',more:'Individual exposures use seconds. Integration adds their exposure times; downloads, settling and rejected frames add elapsed time. An over-capacity advisory never shortens your goal.'},
 {id:'handoff',title:'Configure Capture',hint:'Open the target inspector and choose Configure Capture for this exact plan entry. Its identity, coordinates and integration intent travel with it. Nothing will execute.',more:'The origin banner provides a return link. A missing or changed entry must be resolved in Plan, not guessed.'},
 {id:'configuration',title:'Check the capture configuration',hint:'Inspect target identity and coordinates, integration, capture source and individual exposure. Confirm you have checked these before reviewing readiness.',more:'Simulator produces labelled synthetic data. A real-device workspace can be disconnected or lack current camera limits; choosing it does not connect or authorize equipment.'},
 {id:'readiness',title:'Review readiness',hint:'Choose Review capture · no acquisition. The application checks current settings and limits. This is not alignment, GoTo, tracking or an exposure.',more:'If no current camera limits are available, select Simulator for this learning exercise or return to Equipment later. Do not use acquisition controls to complete this guide.'},
 {id:'return',title:'Return to the plan',hint:'Read the readiness result, then use Return to originating plan. A valid review is configuration evidence, not proof of real telescope readiness or imaging.',more:'A changed target, goal, exposure or source invalidates the guide’s previous configuration review. Return only after reviewing the new configuration.'},
 {id:'complete',title:'Configuration reviewed',hint:'Well done. Your planned target and capture configuration have been reviewed. No real imaging session was executed. Keep exploring, restart this guide, or exit.',more:'Movement, alignment, tracking, focusing and acquisition always remain separate guarded actions.'}
]};

// Pure transition logic, supplied with actual application snapshots/events.
// Presentation hints and Back never manufacture action evidence.
export function reconcileImaging(progress,state,action=null){
 const p=structuredClone(progress),plan=state.planner?.plan,c=state.capture;
 const selected=state.planner?.selectedTarget||c?.target;
 if(targetValid(selected)&&selected.id!==p.targetId){Object.assign(p,{targetId:selected.id,targetName:selected.name||selected.id,entryId:null,goal:null,configuration:null,review:null});if(p.step>0)p.step=1;}
 if(plan&&p.planId!==plan.id){Object.assign(p,{planId:plan.id,planConfirmed:null,entryId:null,goal:null,configuration:null,review:null});if(p.step>1)p.step=2;}
 const matches=plan?.items.filter(i=>i.target_id===p.targetId)||[];
 let entry=matches.find(i=>i.id===p.entryId);
 if(!entry&&matches.length===1){entry=matches[0];p.entryId=entry.id;}
 if(!entry&&p.entryId&&state.planner?.ready){p.entryId=null;p.goal=null;p.configuration=null;p.review=null;if(p.step>2)p.step=2;}
 if(entry&&p.goal!==null&&p.goal!==entry.duration_minutes){p.goal=null;p.configuration=null;p.review=null;if(p.step>3)p.step=3;}
 if((c?.target||c?.mode&&c.mode!=='deep_sky')&&p.configuration&&p.configuration!==configKey(c)){p.configuration=null;p.review=null;if(p.step>5)p.step=5;}
 if(c?.target&&sameOrigin(c,p)&&p.step===7&&!c.review.valid){p.review=null;p.step=6;}
 if((action==='plan-kept'||action?.action==='plan-selected')&&plan&&state.route?.task==='plan')p.planConfirmed=plan.id;
 if(action==='goal-kept'&&entry&&finiteGoal(entry.duration_minutes))p.goal=entry.duration_minutes;
 if(action?.action==='goal-saved'&&entry?.id===action.entryId&&finiteGoal(entry.duration_minutes))p.goal=entry.duration_minutes;
 if(c?.target&&state.route?.path==='/imaging'&&p.step>=5&&!sameOrigin(c,p)){p.configuration=null;p.review=null;p.step=4;}
 if(action==='configuration-checked'&&sameOrigin(c,p)&&c.minutes===p.goal&&c.mode==='deep_sky'&&c.durationApplied&&c.exposure>0&&c.limitsAvailable)p.configuration=configKey(c);
 // Back is an inspection cursor; hold it until another real application action.
 if(p.inspect&&action===null)return p;
 p.inspect=false;
 for(let n=0;n<8;n++){
  const before=p.step;
  if(p.step===0&&p.targetId)p.step=1;
  else if(p.step===1&&plan?.id===p.planId&&p.planConfirmed===plan.id)p.step=2;
  else if(p.step===2&&entry)p.step=3;
  else if(p.step===3&&entry&&p.goal===entry.duration_minutes)p.step=4;
  else if(p.step===4&&sameOrigin(c,p)&&c.minutes===p.goal)p.step=5;
  else if(p.step===5&&p.configuration===configKey(c)&&p.configuration)p.step=6;
  else if(p.step===6&&sameOrigin(c,p)&&p.configuration===configKey(c)&&c.review.valid){p.review={entryId:p.entryId,targetId:p.targetId,minutes:p.goal};p.step=7;}
  else if(p.step===7&&state.route?.path==='/planner'&&state.route?.task==='plan'&&entry&&p.review?.entryId===entry.id&&entry.duration_minutes===p.review.minutes)p.step=8;
  if(before===p.step)break;
 }
 return p;
}

function imagingTarget(p,state,hint,targets){
  const c=state.capture,onPlan=state.route?.path==='/planner'&&state.route?.task==='plan';
  const shown=id=>targets(id).some(e=>(!e.dataset.guideEntry||e.dataset.guideEntry===p.entryId)&&e.getClientRects().length);
  if(p.step===0){if(state.route?.path!=='/planner'||state.route?.task!=='explore')return 'nav.explore';return targets('target.suggestions').some(e=>!e.hidden&&e.children.length)?'target.suggestions':'target.search';}
  if(p.step===1){if(!onPlan)return 'nav.plan';if(shown('plan.manage')&&!shown('plan.select'))return 'plan.manage';return state.planner?.plans?.length?'plan.select':(targets('plan.name')[0]?.value?'plan.create':'plan.name');}
  if(p.step===2){if((state.planner?.plan?.items.filter(i=>i.target_id===p.targetId).length||0)>1&&!p.entryId)return onPlan?'plan.entries':'nav.plan';if(state.route?.path!=='/planner'||state.route?.task!=='explore')return 'nav.explore';return targets('target.add').some(e=>e.dataset.guideTarget===p.targetId)?'target.add':'target.search';}
  if(p.step===3)return onPlan?(shown('plan.goal')?'plan.goal':'plan.inspect'):sameOrigin(c,p)?'capture.goal':'nav.plan';
  if(p.step===4)return onPlan?(shown('plan.capture')?'plan.capture':'plan.inspect'):'nav.plan';
  if(p.step>=5&&p.step<=7&&state.route?.path!=='/imaging')return 'nav.plan';
  if(p.step>=5&&p.step<=7&&state.route?.task!=='capture')return 'capture.workspace';
  if(p.step===5&&c?.mode!=='deep_sky')return 'capture.mode';
  if(p.step===5&&c?.minutes!==p.goal)return 'capture.save-plan';
  if(p.step===5&&c?.durationApplied===false)return 'capture.use-goal';
  if(p.step===5&&!c?.limitsAvailable)return 'capture.source';
  if(p.step===5)return ['capture.target','capture.source','capture.exposure','capture.summary'][hint%4];
  if(p.step===6)return c?.reviewAvailable?'capture.review':'capture.source';
  if(p.step===7)return 'capture.return';return 'plan.heading';
 }


imagingGuide.reconcile=reconcileImaging;
imagingGuide.target=imagingTarget;
imagingGuide.steps[1].confirm={label:'Use selected plan',signal:'plan-kept',available:(p,s)=>s.route?.task==='plan'&&!!s.planner?.plan};
imagingGuide.steps[3].confirm={label:'Keep this integration goal',signal:'goal-kept',available:(p,s)=>{
 const entry=s.planner?.plan?.items.find(i=>i.id===p.entryId);return !!entry&&finiteGoal(entry.duration_minutes)&&(s.route?.task==='plan'||sameOrigin(s.capture,p)&&s.capture.minutes===entry.duration_minutes);
}};
imagingGuide.steps[5].confirm={label:'Configuration checked',signal:'configuration-checked',available:(p,s)=>sameOrigin(s.capture,p)&&s.capture.minutes===p.goal&&s.capture.mode==='deep_sky'&&s.capture.durationApplied&&s.capture.limitsAvailable&&s.capture.exposure>0};
imagingGuide.steps[8].confirm={label:'Exit completed guide',signal:'exit',available:()=>true};

const registry=new Map([[imagingGuide.id,imagingGuide]]);
export function registerWorkflow(workflow){
 if(!workflow||typeof workflow.name!=='string'||!workflow.name||typeof workflow.description!=='string'||typeof workflow.id!=='string'||!Array.isArray(workflow.steps)||!workflow.steps.length||typeof workflow.reconcile!=='function'||typeof workflow.target!=='function')throw Error('A guide needs named steps and a state reconciler.');
 if(!/^[a-z][a-z0-9-]{0,63}$/.test(workflow.id)||workflow.steps.length>40||new Set(workflow.steps.map(s=>s.id)).size!==workflow.steps.length||workflow.steps.some(s=>typeof s.id!=='string'||typeof s.title!=='string'||typeof s.hint!=='string'))throw Error('Guide steps need stable, unique names and explanations.');
 registry.set(workflow.id,workflow);
}
function blank(id){return {workflow:id,step:0,status:'active',targetId:null,targetName:null,planId:null,planConfirmed:null,entryId:null,goal:null,configuration:null,review:null,inspect:false};}
function read(){
 try{const raw=localStorage.getItem(KEY);if(raw?.length>12000)throw Error();const saved=JSON.parse(raw);if(!saved)return {version:1,suppress:false,progress:null};
  const p=saved.progress;if(saved.version!==1||typeof saved.suppress!=='boolean'||p&&(!registry.has(p.workflow)||!Number.isInteger(p.step)||p.step<0||p.step>=registry.get(p.workflow).steps.length||!['active','paused','exited'].includes(p.status)))throw Error();
  if(p&&['targetId','targetName','planId','entryId','configuration'].some(k=>p[k]!==null&&(typeof p[k]!=='string'||p[k].length>1000)))throw Error();
  if(p&&p.workflow===imagingGuide.id){if(p.goal!==null&&!finiteGoal(p.goal))throw Error();if(p.review&&(p.review.entryId!==p.entryId||p.review.targetId!==p.targetId||p.review.minutes!==p.goal))throw Error();if(p.step>=7&&!p.review)p.step=6;if(p.step>=6&&!p.configuration)p.step=5;}
  return saved;
 }catch{return {version:1,suppress:false,progress:null,storageProblem:true};}
}
let installed=false;
export function installGuides({host,invitation=()=>false}={}){
 if(installed||!host)return;installed=true;
 const css=document.createElement('link');css.rel='stylesheet';css.href='/guided-workflows.css';document.head.append(css);
 const state={route:{path:location.pathname,task:document.body.dataset.task}},saved=read();let progress=saved.progress,hint=0,target=null,frame=0,scrollStep='',adjustPending=false,previousFocus=null;
 const temporaryFocus=new Set();
 let activeSession=false;try{activeSession=sessionStorage.getItem(SESSION)==='true';}catch{}
 const reloaded=performance.getEntriesByType('navigation')[0]?.type==='reload';
 if(progress?.status==='active'&&(!activeSession||reloaded))progress.status='paused';
 const details=node('details',undefined,'guide-menu'),launcher=node('summary','Guides');launcher.dataset.guideId='help.guides';details.dataset.transientMenu='';details.append(launcher);
 const menu=node('div',undefined,'guide-menu-body');details.append(menu);host.insertBefore(details,host.querySelector(':scope>.source-context'));
 const card=node('section',undefined,'guide-card');card.hidden=true;card.setAttribute('role','region');card.setAttribute('aria-label','Guided workflow');card.setAttribute('aria-labelledby','guide-title');card.setAttribute('aria-describedby','guide-copy');
 const head=node('div',undefined,'guide-heading'),eyebrow=node('p','GUIDED WORKFLOW','guide-eyebrow'),title=node('h2');title.id='guide-title';title.tabIndex=-1;
 const counter=node('p',undefined,'guide-progress'),direction=node('span','','guide-direction'),bar=node('progress');direction.setAttribute('aria-hidden','true');bar.setAttribute('aria-label','Workflow progress');
 const copy=node('p');copy.id='guide-copy';const extra=node('p',undefined,'guide-extra'),status=node('p',undefined,'guide-status');status.setAttribute('role','status');status.setAttribute('aria-live','polite');
 const announcement=node('p',undefined,'guide-announcement');announcement.setAttribute('aria-live','polite');announcement.setAttribute('aria-atomic','true');
 const context=node('p',undefined,'guide-context'),actions=node('div',undefined,'guide-actions'),ack=node('button'),focus=node('button','Focus control'),back=node('button','Back'),next=node('button','Next Hint'),pause=node('button','Pause'),restart=node('button','Restart'),exit=node('button','Exit');
 for(const b of [ack,focus,back,next,pause,restart,exit])b.type='button';
 actions.append(ack,focus,back,next,pause,restart,exit);head.append(eyebrow,counter,direction);card.append(head,title,bar,copy,extra,context,status,actions,announcement);document.body.append(card);
 const halo=node('div',undefined,'guide-spotlight');halo.hidden=true;halo.setAttribute('aria-hidden','true');document.body.append(halo);
 function persist(){
  try{if(!saved.storageProblem)localStorage.setItem(KEY,JSON.stringify({version:1,suppress:saved.suppress,progress}));sessionStorage.setItem(SESSION,String(progress?.status==='active'));}
  catch{saved.storageProblem=true;status.textContent='Progress cannot be saved in this browser; this guide can still run here.';}
 }
 function ask(){document.dispatchEvent(new Event('openseestar:workflow-query'));}
 function change(statusValue){if(progress)progress.status=statusValue;persist();paint();}
 function begin(id){previousFocus=document.activeElement;progress=blank(id);hint=0;details.open=false;persist();ask();paint();title.focus({preventScroll:true});}
 function resume(){if(!progress)return;progress.status='active';hint=0;details.open=false;persist();ask();paint();title.focus({preventScroll:true});}
 function update(action=null){state.route={path:location.pathname,task:document.body.dataset.task};if(!progress||progress.status!=='active')return;const workflow=registry.get(progress.workflow),before=progress.step;
  progress=(workflow.reconcile||reconcileImaging)(progress,state,action);if(progress.step!==before){hint=0;scrollStep='';}persist();paint();}
 function targets(id){return [...document.querySelectorAll('[data-guide-id]')].filter(e=>e.dataset.guideId===id);}
 function candidate(id){const nodes=targets(id);return nodes.find(e=>e.getClientRects().length)||nodes[0]||null;}
 function semantic(){return registry.get(progress.workflow).target(progress,state,hint,targets);}
 function chosen(){const id=semantic(),nodes=targets(id);const found=nodes.find(e=>(!e.dataset.guideEntry||e.dataset.guideEntry===progress.entryId)&&(!e.dataset.guideTarget||e.dataset.guideTarget===progress.targetId)&&e.getClientRects().length)||nodes.find(e=>(!e.dataset.guideEntry||e.dataset.guideEntry===progress.entryId)&&(!e.dataset.guideTarget||e.dataset.guideTarget===progress.targetId))||candidate(id);return id.startsWith('nav.')&&!found?.getClientRects().length?candidate('nav.menu')||found:found;}
 function reveal(){
  target=chosen();if(!target)return;
  // Presentation disclosure only, never click a control or follow a link.
  for(let p=target.parentElement;p;p=p.parentElement)if(p.tagName==='DETAILS')p.open=true;
  if(!target.getClientRects().length)return;
  target.scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});adjustPending=true;
 }
 function place(){
  frame=0;if(card.hidden)return;
  const layer=target?.closest('dialog[open]')||document.body;if(card.parentElement!==layer){layer.append(card,halo);}
  const r=target?.isConnected&&target.getClientRects().length?target.getBoundingClientRect():null;
  const gap=12,w=card.offsetWidth,h=card.offsetHeight,vw=document.documentElement.clientWidth,vh=innerHeight;
  let x=vw-w-gap,y=vh-h-gap,side='none';
  if(r&&vw>700){if(r.right+w+gap*2<vw){x=r.right+gap;y=r.top;side='left';}else if(r.bottom+h+gap*2<vh){x=r.left;y=r.bottom+gap;side='top';}else if(r.top-h-gap>0){x=r.left;y=r.top-h-gap;side='bottom';}}
  if(r&&vw<=700){side='top';if(r.top>vh*.55&&r.top>h+gap*2){y=gap;side='bottom';}}
  card.style.left=Math.max(8,Math.min(x,vw-w-8))+'px';card.style.top=Math.max(8,Math.min(y,vh-h-8))+'px';card.dataset.pointer=side;direction.textContent=({left:'←',top:'↑',bottom:'↓'})[side]||'';
  halo.hidden=!r||r.bottom<0||r.top>vh;
  if(adjustPending&&r&&vw<=700){
   adjustPending=false;const top=parseFloat(card.style.top),bottom=top+h;
   if(r.bottom>top-12&&r.top<bottom+12&&side==='top'){
    let scroller=target.parentElement;while(scroller&&!(scroller.scrollHeight>scroller.clientHeight&&/(auto|scroll)/.test(getComputedStyle(scroller).overflowY)))scroller=scroller.parentElement;
    (scroller||document.scrollingElement).scrollBy({top:r.bottom-top+12,behavior:'instant'});schedule();
   }
  }
  if(r){Object.assign(halo.style,{left:r.left-4+'px',top:r.top-4+'px',width:r.width+8+'px',height:r.height+8+'px'});}
 }
 function schedule(){if(!frame)frame=requestAnimationFrame(place);}
 function menuPaint(){
  menu.replaceChildren();if(saved.storageProblem)menu.append(node('p','Guide storage is unavailable. Existing data is preserved; progress is temporary in this page.'));for(const workflow of registry.values()){menu.append(node('strong',workflow.name),node('p',workflow.description));const beginButton=node('button',progress?.workflow===workflow.id?'Restart guide':'Start guide');beginButton.type='button';beginButton.setAttribute('aria-label','Start '+workflow.name);beginButton.onclick=()=>begin(workflow.id);menu.append(beginButton);}
  if(progress){menu.append(node('p',`Saved progress: ${progress.step+1} / ${registry.get(progress.workflow).steps.length} · ${progress.status}`));}
  if(progress){const again=node('button','Resume guide');again.type='button';again.onclick=resume;menu.append(again);const leave=node('button','Exit guide');leave.type='button';leave.onclick=()=>{change('exited');details.open=false;launcher.focus();};menu.append(leave);}
  const suppress=node('input');suppress.type='checkbox';suppress.checked=saved.suppress;const label=node('label');label.append(suppress,document.createTextNode(' Don’t show guide invitations'));suppress.onchange=()=>{saved.suppress=suppress.checked;persist();invite.hidden=true;};menu.append(label);
  launcher.textContent=progress&&progress.status!=='active'?'Guides · Resume':'Guides';
 }
 const invite=node('div',undefined,'guide-invitation');invite.hidden=true;const invitationText=node('span','New here? Follow the planning guide. '),startInvite=node('button','Show me'),dismiss=node('button','Not now');startInvite.type=dismiss.type='button';startInvite.onclick=()=>{invite.hidden=true;begin(imagingGuide.id);};dismiss.onclick=()=>{saved.suppress=true;invite.hidden=true;persist();};invite.append(invitationText,startInvite,dismiss);host.after(invite);
 function paint(){
  menuPaint();card.hidden=progress?.status!=='active';halo.hidden=card.hidden;
  if(card.hidden){target?.classList.remove('guide-target');for(const e of temporaryFocus)e.removeAttribute('tabindex');temporaryFocus.clear();return;}
  const workflow=registry.get(progress.workflow),step=workflow.steps[progress.step];
  if(card.dataset.step!==step.id)announcement.textContent=`Step ${progress.step+1} of ${workflow.steps.length}: ${step.title}`;card.dataset.step=step.id;title.textContent=step.title;counter.textContent=`${progress.step+1} / ${workflow.steps.length}`;bar.max=workflow.steps.length;bar.value=progress.step+1;copy.textContent=step.hint;extra.textContent=hint?step.more:'';
  context.textContent=[progress.targetName,progress.goal!==null?formatDuration(progress.goal*60)+' integration goal':''].filter(Boolean).join(' · ');
  const entry=state.planner?.plan?.items.find(i=>i.id===progress.entryId);
  const confirm=step.confirm;ack.hidden=!confirm;ack.textContent=confirm?.label||'';ack.disabled=!!confirm&&!confirm.available(progress,state);
  back.disabled=progress.step===0;target?.classList.remove('guide-target');target=chosen();
  const marker=progress.step+':'+semantic();if(marker!==scrollStep){scrollStep=marker;reveal();}
  target?.classList.add('guide-target');
  status.textContent=target?.dataset.guideId==='nav.menu'?'Open application navigation, then choose the destination named in this hint.':!target?'This control is not on this page yet. Use the highlighted navigation destination, or return to Plan. Nothing has been completed.':!target.getClientRects().length?'The control is hidden. Open application navigation or the relevant workspace; the guide will wait.':target.disabled?'This control is disabled. Resolve the application’s displayed reason; the guide will not skip it.':progress.step===6&&!state.capture?.reviewAvailable?'Current camera limits are unavailable. Choose Simulator for a safe configuration rehearsal, or inspect Equipment separately.':'Follow the highlighted control. No action is performed by the guide.';
  if(progress.step===3&&state.planner?.windowMinutes===null)status.textContent='The observing window is not configured or resolved. Integration remains intent; no visibility or time-fit claim is made.';
  if(progress.step===3&&Number.isFinite(state.planner?.windowMinutes)&&entry?.duration_minutes>state.planner.windowMinutes)status.textContent='Advisory: integration exceeds the elapsed window. Your goal remains unchanged; overhead and obstruction clearance need separate review.';
  if(progress.step===5&&ack.disabled)status.textContent='This configuration needs current camera limits and a valid exposure. Inspect the highlighted source selector; Simulator is available for a no-hardware rehearsal.';
  if(progress.step===5&&state.capture?.mode!=='deep_sky')status.textContent='This guide reviews an astronomical plan. Select Deep Sky; terrestrial settings are a separate workflow.';
  else if(progress.step===5&&state.capture?.minutes!==progress.goal)status.textContent='Capture goal differs from the saved plan. Save planned time explicitly, or restore its goal. The guide never changes it.';
  else if(progress.step===5&&state.capture?.durationApplied===false)status.textContent='Manual exposure count is overriding the integration goal. Enable Calculate exposure count from this duration to follow this guide.';
  if(progress.step===6&&state.capture?.review.available&&!state.capture.review.valid)status.textContent='The application rejected this configuration. Correct its readiness errors; this step is not complete.';
  if(progress.step===8)status.textContent='Planning and configuration review only. No real imaging session was executed.';
  schedule();
 }
 ack.onclick=()=>{if(ack.disabled)return;const signal=registry.get(progress.workflow).steps[progress.step].confirm.signal;if(signal==='exit'){change('exited');launcher.focus();}else update(signal);};
 focus.onclick=()=>{reveal();if(target&&!target.disabled&&target.getClientRects().length){if(!target.matches('a,button,input,select,textarea,summary')&&!target.hasAttribute('tabindex')){temporaryFocus.add(target);target.tabIndex=-1;}target.focus({preventScroll:true});}schedule();};
 back.onclick=()=>{if(progress.step>0){progress.step--;progress.inspect=true;hint=0;scrollStep='';persist();paint();}};
 next.onclick=()=>{hint++;paint();};pause.onclick=()=>{change('paused');launcher.focus();};restart.onclick=()=>begin(progress.workflow);exit.onclick=()=>{change('exited');(previousFocus?.isConnected?previousFocus:launcher).focus();};
 document.addEventListener('openseestar:workflow-state',e=>{if(!['planner','capture'].includes(e.detail?.kind))return;state[e.detail.kind]=e.detail;update();});
 document.addEventListener('openseestar:workflow-action',e=>update(e.detail));
 document.addEventListener('click',e=>{if(progress&&e.target.closest('[data-guide-id]')){progress.inspect=false;update('user-interaction');}const link=e.target.closest('[data-guide-id="plan.capture"]');if(!progress||!link)return;const entry=state.planner?.plan?.items.find(i=>i.id===link.dataset.guideEntry);if(entry){progress.entryId=entry.id;progress.targetId=entry.target_id;progress.planId=state.planner.plan.id;persist();}});
 window.addEventListener('hashchange',()=>{scrollStep='';ask();update();});
 document.addEventListener('input',e=>{if(e.target.dataset.guideId==='plan.name')paint();});
 document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!card.hidden&&card.contains(document.activeElement)){e.preventDefault();change('paused');launcher.focus();}});
 window.addEventListener('resize',schedule);document.addEventListener('scroll',schedule,{passive:true,capture:true});
 const resizeObserver=new ResizeObserver(schedule);resizeObserver.observe(card);
 // Observe target availability/layout only, never infer workflow success from DOM mutations.
 const observer=new MutationObserver(records=>{if(records.some(r=>!card.contains(r.target)&&!details.contains(r.target)&&r.target!==halo)){const next=progress?.status==='active'?chosen():null;if(next!==target){if(target&&!target.isConnected)scrollStep='';paint();}else schedule();}});
 observer.observe(document.body,{childList:true,subtree:true,attributes:true,attributeFilter:['hidden','disabled','open','data-guide-id']});
 window.addEventListener('pagehide',()=>{observer.disconnect();resizeObserver.disconnect();},{once:true});
 details.addEventListener('toggle',()=>{if(details.open){ask();menuPaint();}});
 persist();paint();ask();
 if(!saved.suppress&&!progress){const welcome=()=>{invite.hidden=!invitation();};document.addEventListener('openseestar:settings',welcome);setTimeout(welcome,1200);}
}
