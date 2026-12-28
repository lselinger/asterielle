// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {visitGoalSeconds} from '/planner-model.js';
// Versioned view preference only. No endpoint, ownership, credential or online state.
export const cameraLabel=number=>number===0?'Telephoto':number===1?'Wide Angle':'Camera';
export const MODE_KEY='openseestar.observatory';
export function preferredMode(fallback='live'){try{const v=JSON.parse(localStorage.getItem(MODE_KEY));return v?.schema_version===1&&Object.keys(v).length===2&&['live','simulator'].includes(v.mode)?v.mode:fallback;}catch{return fallback;}}
export function rememberMode(mode){if(!['live','simulator'].includes(mode))return;document.dispatchEvent(new CustomEvent('openseestar:source',{detail:{simulation:mode==='simulator'}}));try{localStorage.setItem(MODE_KEY,JSON.stringify({schema_version:1,mode}));}catch{/* A blocked store must never prevent connecting or imply saved authority. */}}

// Read-only workflow presentation bus. Providers publish validated application state,
// never inferred DOM contents, device authority, secrets or execution commands.
export function guideState(kind,provider){
 let previous='';const publish=(force=false)=>{let data;try{data={kind,...provider()};}catch{return;}const key=JSON.stringify(data);if(force||key!==previous){previous=key;document.dispatchEvent(new CustomEvent('openseestar:workflow-state',{detail:data}));}};
 document.addEventListener('openseestar:workflow-query',()=>publish(true));return publish;
}
export function guidePlan(plan){return plan?{id:plan.id,name:plan.name,items:plan.items.map(i=>({id:i.id,target_id:i.target_id,duration_minutes:visitGoalSeconds(i)/60}))}:null;}
// One destination vocabulary; Workbench instruments remain a separate rail.
export const DESTINATIONS=[['observatory','Workbench','/','workbench'],['observe','Observe','/observe','home'],['explore','Explore Sky','/planner#explore','targets'],['framing','Picture Perfect','/framing','targets'],['projects','Projects','/framing?view=projects','gallery'],['plan','Mission Control','/planner#plan','plan'],['wish','WISH','/planner?tool=wish#plan','targets'],['magic','MAGIC','/magic','plan'],['equipment','Equipment','/?classic=1#equipment','telescope'],['terrestrial','Terrestrial','/?view=terrestrial&standalone=1','camera'],['storage','Storage','/?tool=equipment#observatory-storage','storage'],['capture','Capture Planning','/imaging#capture','camera'],['control','Remote Control','/?view=remote&standalone=1','alignment'],['images','Sessions & Images','/imaging#images','gallery'],['setup','Setup & Alignment','/?classic=1#setup','alignment'],['pulse','Pulse','/?tool=pulse','pulse'],['settings','Settings','/settings','settings'],['diagnostics','Diagnostics','/?classic=1#diagnostics','connection']];
export function uncertainConnection(profile){
 const fields=profile?.device_telemetry?.fields;
 return ['telescope:0/connected','camera:0/connected'].some(key=>fields?.[key]?.state==='connection_unknown');
}
export function telescopeStatus(profile,view){
 if(!profile)return 'No telescope selected';
 if(profile.source==='simulated')return 'Simulated telescope';
 if(profile.source!=='alpaca')return 'Telescope identity unavailable';
 const active=view?.profile_id===profile.id?view:null;
 const session=profile.observatory;
 if(['uncertain','action_required'].includes(active?.phase)||session?.safety_stop||(session?.control_state||session?.state)==='attention')return 'Action required';
 if(active?.phase==='reconnecting')return 'Reconnecting';
 if(active?.preview_stowing||active?.phase==='stowing')return 'Stowing';
 if(uncertainConnection(profile))return 'Connection uncertain';
 if(active?.camera_link==='verified'&&active?.mount_link==='verified')return 'Connected';
 if(session?.job?.state==='running'&&!['session_poll','session_observe_poll','session_refresh','session_read_state'].includes(session.job.action)||['starting','stopping','capturing'].includes(active?.phase))return 'Busy';
 if(active?.attached||session?.state==='connected')return 'Connected';
 if(session?.state==='partial')return 'Partial connection';
 if(session?.state==='stale'||session?.owned_interfaces?.length)return 'Check connection';
 return profile.alpaca?.service_reachable?'Available to connect':'Disconnected';
}
export function sourceSummary({simulation=preferredMode()==='simulator',name=null,state=null}={}){
 return simulation?'Holodeck · simulated acquisition':name?`Real device · ${name} · ${state||'state unavailable'}`:'Real-device capture source · no telescope selected';
}
export function installSourceContext(host){
 const text=document.createElement('p');text.className='small source-context';text.setAttribute('role','status');text.textContent=sourceSummary();host.append(text);
 // One cached inventory read per destination load; this endpoint does not poll or connect hardware.
 if(!['/imaging','/'].includes(location.pathname)&&preferredMode()==='live')fetch('/api/telescopes/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)}).then(r=>r.ok?r.json():null).then(data=>{if(!data)return;const p=data.devices?.find(p=>p.id===data.selected_id&&p.source==='alpaca');text.textContent=sourceSummary({name:p?.name,state:telescopeStatus(p,data.live_view)});}).catch(()=>{if(preferredMode()==='live')text.textContent='Real-device capture source · backend identity unavailable';});
 const update=()=>{text.textContent=sourceSummary();};document.addEventListener('openseestar:source',e=>{text.textContent=sourceSummary(e.detail);});window.addEventListener('storage',update);return text;
}

// Only transient chrome opts into dismissal. Instrument disclosures keep their state.
export function installTransientMenus(root=document){
 const menus=()=>[...root.querySelectorAll('details[data-transient-menu][open]')];
 function dismissOutside(event){
  for(const menu of menus()){
   if(!menu.contains(event.target)&&!menu.querySelector('.popover-pin[aria-pressed=true]'))menu.open=false;
  }
 }
 root.addEventListener('pointerdown',dismissOutside,true);
 root.addEventListener('click',event=>{
  for(const menu of menus()){
   const choice=event.target.closest('a[href],button[data-action],#connect-phone');
   if(!menu.contains(event.target)&&menu.querySelector('.popover-pin[aria-pressed=true]'))continue;
   if(!menu.contains(event.target)||choice&&menu.contains(choice))menu.open=false;
  }
 });
 root.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||event.defaultPrevented)return;
  const open=menus();
  const menu=open.find(item=>item.contains(document.activeElement))||open.at(-1);
  if(menu&&!menu.querySelector('.popover-pin[aria-pressed=true]')){menu.open=false;menu.querySelector('summary')?.focus();event.preventDefault();}
 });
}

// A pin holds an open control panel in place until its trigger, Escape, or the pin is used.
const popoverDocuments=new WeakMap();

export function pinPopover(trigger,panel,{isOpen,setOpen,additionalTrigger,insert=button=>panel.prepend(button)}){
 const pin=panel.ownerDocument.createElement('button');
 pin.type='button';pin.className='popover-pin';
 const ns='http://www.w3.org/2000/svg';
 const glyph=panel.ownerDocument.createElementNS(ns,'svg');
 glyph.setAttribute('viewBox','0 0 24 24');
 glyph.setAttribute('aria-hidden','true');
 const path=panel.ownerDocument.createElementNS(ns,'path');
 path.setAttribute('d','M8 4h8l-1 2v5l3 3v2H6v-2l3-3V6zm4 12v5');
 glyph.append(path);
 pin.append(glyph);
 function pressed(value){
  pin.setAttribute('aria-pressed',String(value));
  pin.setAttribute('aria-label',value?'Unpin controls':'Pin controls');
  pin.title=value?'Unpin controls':'Pin controls';
  path.setAttribute('transform',value?'':'rotate(42 12 12)');
 }
 pressed(false);
 pin.onclick=()=>pressed(pin.getAttribute('aria-pressed')!=='true');
 insert(pin);
 const entry={trigger,additionalTrigger,panel,isOpen,pin,close(){setOpen(false);pressed(false);}};
 function attach(document){
  let entries=popoverDocuments.get(document);
  if(!entries){
   entries=new Set();popoverDocuments.set(document,entries);
   const visible=()=>[...entries].filter(item=>item.panel.isConnected&&item.panel.ownerDocument===document&&item.isOpen());
   function dismissOutside(event){
    for(const item of visible()){
     if(!item.trigger.contains(event.target)&&!item.additionalTrigger?.contains(event.target)&&!item.panel.contains(event.target)&&
        item.pin.getAttribute('aria-pressed')!=='true'){
      item.close();
     }
    }
   }
   document.addEventListener('pointerdown',dismissOutside,true);
   document.addEventListener('click',dismissOutside);
   document.addEventListener('keydown',event=>{
    if(event.key!=='Escape'||event.defaultPrevented)return;
    const open=visible();
    const item=open.find(item=>item.panel.contains(document.activeElement))||open.at(-1);
    if(item){item.close();item.trigger.focus();event.preventDefault();}
   });
  }
  entries.add(entry);
 }
 attach(panel.ownerDocument);
 return {attach,reset(){pressed(false);}};
}

export function pinDetails(details,body,additionalTrigger){
 const trigger=details.querySelector('summary');
 details.removeAttribute('data-transient-menu');
 const pin=pinPopover(trigger,body,{additionalTrigger,isOpen:()=>details.open,setOpen:value=>{details.open=value;}});
 details.addEventListener('toggle',()=>{if(!details.open)pin.reset();});
}

export function rememberDisclosure(details, name, initial=false) {
 const key='asterielle.disclosure.v1.'+name;
 details.open=initial;
 try {
  const saved=localStorage.getItem(key);
  if(saved==='open'||saved==='closed')details.open=saved==='open';
 } catch {}
 details.addEventListener('toggle',()=>{
  try{localStorage.setItem(key,details.open?'open':'closed');}catch{}
 });
}

const workspaceOrigins={
 workbench:['Workbench','/'],explore:['Explore Sky','/planner#explore'],
 plan:['Mission Control','/planner#plan'],projects:['Projects','/framing?view=projects'],
 framing:['Picture Perfect','/framing'],images:['Sessions & Images','/imaging#images'],
};

export function returnDestination(params) {
 const origin=params.get('from');
 const [label,fallback]=Object.hasOwn(workspaceOrigins,origin)?workspaceOrigins[origin]:workspaceOrigins.workbench;
 const url=new URL(fallback,location.origin);
 const plan=params.get('returnPlan');
 const visit=params.get('returnVisit');
 const field=params.get('returnField');
 const project=params.get('returnProject');
 const projectVersion=params.get('projectVersion');
 const id=value=>/^[a-f\d-]{32,36}$/i.test(value??'');
 if(origin==='plan'&&id(plan))url.searchParams.set('plan',plan);
 if(origin==='plan'&&id(visit))url.searchParams.set('visit',visit);
 if(origin==='framing'&&/^FIELD:[a-f\d]{32}$/i.test(field??''))url.searchParams.set('field',field);
 if(['projects','framing'].includes(origin)&&/^[a-f\d]{32}$/.test(project??'')){
  url.searchParams.set('project',project);
  if(/^[1-9][0-9]{0,15}$/.test(projectVersion??''))url.searchParams.set('projectVersion',projectVersion);
 }
 return {label,href:url.pathname+url.search+url.hash};
}

export function projectContinueReason(project, mode, remaining) {
 if(project.archived)return 'Restore this project to plan another visit.';
 if(!remaining)return 'The current goals are met. Edit objectives to plan more time.';
 if(!mode)return 'Observatory mode is unavailable. Check it before continuing.';
 if(project.mode!==mode)return project.mode==='simulator'?
  'Switch to Holodeck in Observatory Mode to continue.':
  'Switch to Real observatory in Observatory Mode to continue.';
 return '';
}
