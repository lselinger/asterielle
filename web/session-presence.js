// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {sessionFetch} from '/browser-session.js';
import {newBrowserId} from '/browser-id.js';
// Planning/settings are part of an explicitly connected live session. This only registers
// visible application presence; the existing backend remains the sole reader.
import {preferredMode} from '/observatory-preferences.js';
export function installPlannerPresence(config,token,{cachedSnapshot=null,connectedWorkbench=null}={}){
 if(!(['/planner','/settings','/imaging','/observe','/pocket','/workbench'].includes(location.pathname)||location.pathname==='/'&&document.body.dataset.production==='true')||!token)return;
 const viewId=newBrowserId();let profileId=null,pending=false,stopped=false;
 const visible=()=>!document.hidden&&(location.pathname==='/imaging'?document.getElementById('imaging-source')?.value==='hardware'&&document.body.dataset.task!=='images':location.pathname==='/pocket'||connectedWorkbench?.()||preferredMode(config?.welcome_mode||'live')==='live');
 async function register(visible){
  if(!profileId)return;
  await sessionFetch('/api/telescopes/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify({action:'session_view',id:profileId,view_id:viewId,visible}),signal:AbortSignal.timeout(5000),keepalive:!visible});
 }
 async function heartbeat(){
  if(pending||stopped)return;pending=true;
  try{
   if(!visible()){await register(false);return;}
   let data;if(cachedSnapshot)data=cachedSnapshot();else{const response=await sessionFetch('/api/telescopes/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!response.ok)return;data=await response.json();}
   const profile=data?.devices?.find(p=>p.source==='alpaca'&&p.observatory?.active&&(p.observatory.owned_interfaces.length||p.observatory.observation_session));
   if(profileId&&profileId!==profile?.id){await register(false);profileId=null;}
   if(!profile)return;profileId=profile.id;await register(visible());
  }catch{/* Presence expires; it never grants or restores ownership. */}finally{pending=false;}
 }
 let interval=setInterval(heartbeat,8000);heartbeat();
 document.addEventListener('visibilitychange',()=>heartbeat());
 document.addEventListener('openseestar:imaging-mode',()=>heartbeat());
 window.addEventListener('pagehide',()=>{stopped=true;clearInterval(interval);register(false).catch(()=>{});});
 window.addEventListener('pageshow',event=>{if(event.persisted&&stopped){stopped=false;interval=setInterval(heartbeat,8000);heartbeat();}});
}
