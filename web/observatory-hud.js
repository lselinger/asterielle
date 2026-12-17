// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {installOperatingContext} from '/observatory-mode.js';
import {pinDetails} from '/observatory-preferences.js';
const node=(tag,cls,text)=>{
 const element=document.createElement(tag);
 if(cls)element.className=cls;
 if(text)element.textContent=text;
 return element;
};

export function installObservatoryHUD(header){
 const hud=node('details','observatory-hud');
 const summary=node('summary','hud-strip');
 const status=node('span','hud-connection');
 const connectionLabel=node('span','hud-connection-label','Checking status');
 status.append(connectionLabel);
 const currentActivity=node('span','hud-chip hud-activity-compact');
 const warning=node('span','hud-alert','Action required');
 const tray=node('div','hud-tray');
 const heading=node('strong','hud-title','Observatory status');
 const activity=node('p','hud-activity');
 activity.setAttribute('role','status');
 const issue=node('p','hud-warning');
 const action=node('a','hud-action','Open Remote Control');
 action.href='/?view=remote&standalone=1';
 const grid=node('dl','hud-grid');
 const history=node('ol','hud-history');
 const empty=node('p','hud-empty','No recent activity.');
 const short={}, detail={};
 for(const [key,label] of Object.entries({battery:'Battery',arm:'Arm',mount:'Mount',tracking:'Tracking',camera:'Camera'})){
  if(key!=='mount'){
   short[key]=node('span','hud-chip');
   short[key].dataset.key=key;
  }
  const cell=node('div','hud-cell');
  detail[key]=node('dd');
  cell.append(node('dt',null,label),detail[key]);grid.append(cell);
 }
 summary.append(status,...Object.values(short),currentActivity,warning,node('span','hud-expander','⌄'));
 warning.hidden=true;
 tray.append(heading,activity,issue,action,grid);
 hud.append(summary,tray);header.append(hud);
 const modeMenu=node('details','hud-mode-menu');
 const modeSummary=node('summary',null,'Observatory Mode');
 modeMenu.append(modeSummary);tray.prepend(modeMenu);
 const modeBadge=node('button','simulator-indicator','Holodeck active');
 modeBadge.type='button';
 modeBadge.setAttribute('aria-expanded','false');
 modeBadge.setAttribute('aria-label','Holodeck active · Observatory Mode');
 modeBadge.hidden=true;
 header.append(modeBadge);
 function openMode(event){
  event?.stopPropagation();
  hud.open=true;modeMenu.open=true;
  modeSummary.focus();
 }
 const {paint:paintMode}=installOperatingContext(modeMenu,{
  onMode(simulated){
   modeBadge.hidden=!simulated;
   header.toggleAttribute('data-simulator-active',simulated);
  },
  onError(){hud.open=modeMenu.open=true;}
 });
 tray.append(node('h3',null,'Recent activity'),history,empty);
 modeBadge.onclick=()=>{
  if(hud.open&&modeMenu.open)hud.open=false;
  else openMode();
 };
 const updateModeExpanded=()=>modeBadge.setAttribute('aria-expanded',String(hud.open&&modeMenu.open));
 hud.addEventListener('toggle',updateModeExpanded);
 modeMenu.addEventListener('toggle',updateModeExpanded);
 pinDetails(hud,tray,modeBadge);

 function paint(value){
  if(value?.operating_context){
   paintMode(value.operating_context);
   document.dispatchEvent(new CustomEvent('openseestar:source',{detail:{
    simulation:value.operating_context.mode==='simulator',name:value.operating_context.telescope_name,
    state:value.connection
   }}));
  }
  const values={
   battery:Number.isFinite(value?.battery)?Math.round(value.battery)+'%':null,
   arm:value?.arm,mount:value?.mount,
   tracking:typeof value?.tracking==='boolean'?(value.tracking?'On':'Off'):null,
   camera:value?.camera
  };
  const labels={battery:values.battery,arm:values.arm,tracking:values.tracking&&'Track '+values.tracking,
                camera:values.camera?.replace(' Live View','')};
  connectionLabel.textContent=value?.operating_context?.mode==='simulator'?'Holodeck':
   value?.operating_context?.mode==='live'?'Real observatory · '+value.connection:value?.connection||'Status unavailable';
  connectionLabel.title=connectionLabel.textContent;
  status.dataset.state=value?.connection==='Connected'?'ready':value?.connection==='Simulator'?'simulator':'neutral';
  for(const [key,reading] of Object.entries(values)){
   if(short[key]){
    short[key].hidden=!reading;
    short[key].textContent=labels[key]||'';
    short[key].title=key==='battery'?'Battery '+reading:reading||'';
   }
   detail[key].parentElement.hidden=!reading;
   detail[key].textContent=reading||'';
  }
  grid.hidden=!Object.values(values).some(Boolean);
  if(activity.textContent!==(value?.activity||''))activity.textContent=value?.activity||'';
  activity.hidden=!value?.activity;
  currentActivity.textContent=value?.activity||'';
  currentActivity.hidden=activity.hidden;
  issue.textContent=value?.warning||'';
  issue.hidden=warning.hidden=!value?.warning;
  action.hidden=!value?.warning_link;
  action.textContent=value?.warning_link==='observe'?'Open Observe':value?.warning_link==='equipment'?'Open Equipment':'Open Remote Control';
  action.href=value?.warning_link==='observe'?'/observe':value?.warning_link==='equipment'?'/?classic=1#equipment':'/?view=remote&standalone=1';
  const entries=value?.history||[];
  const signature=JSON.stringify(entries);
  if(history.dataset.signature!==signature){
   history.dataset.signature=signature;
   history.replaceChildren(...entries.map(entry=>{
    const li=node('li',entry.warning?'hud-history-warning':null);
    const stamp=node('time',null,new Date(entry.at).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit',second:'2-digit'}));
    stamp.dateTime=entry.at;
    li.append(stamp,node('span',null,entry.message));
    return li;
   }));
  }
  empty.hidden=entries.length>0;
 }

 let observedPhase = null;
 document.addEventListener('asterielle:observe-phase',event=>{
  const phase=event.detail;
  if (phase===observedPhase)return;
  observedPhase=phase;
  // Discard a previous activity immediately; the next poll supplies current state.
  paint(null);
  request?.abort();
  clearTimeout(timer);
  void poll();
 });
 let timer, request;
 document.addEventListener('asterielle:operating-context',event=>{
  paintMode(event.detail);
  request?.abort();
  request=null;
  clearTimeout(timer);
  void poll();
 });
 async function poll(){
  if(document.hidden||request)return;
  const current=new AbortController();
  request=current;
  try{
   const response=await fetch('/api/observatory/v1/hud',{cache:'no-store',
    signal:AbortSignal.any([current.signal,AbortSignal.timeout(3500)])});
   if(!response.ok)throw Error();
   const data=await response.json();
   if(!current.signal.aborted)paint(data);
  }catch{if(!current.signal.aborted)paint(null);}
  finally{
   if(request===current)request=null;
   if(!document.hidden)schedule();
  }
 }
 function schedule(){clearTimeout(timer);timer=setTimeout(poll,2500);}
 document.addEventListener('visibilitychange',()=>{
  clearTimeout(timer);
  if(document.hidden){request?.abort();request=null;return;}
  paint(null);poll();
 });
 poll();
 return {openMode};
}
