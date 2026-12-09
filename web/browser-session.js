// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Refresh a rotated token only after an explicit pre-dispatch rejection. */
let expired=false, csrf=null, csrfRequest=null;
export const sessionExpired=()=>expired;
const csrfHeader='X-OpenSeestar-CSRF';
async function authenticatedFetch(url,options){
 const response=await fetch(url,options);
 if(response.status!==401)return response;
 if(!expired){
  expired=true;document.dispatchEvent(new Event('openseestar:access-required'));
  // Preserve only page/hash navigation: no query parameters, tokens or actions.
  const page=['/','/planner','/imaging','/telescope-setup','/settings','/observe','/pocket'].includes(location.pathname)?location.pathname:'/';
  const hash=/^#[a-z][a-z0-9-]{0,63}$/.test(location.hash)?location.hash:'';
  location.replace('/access?return='+encodeURIComponent(page+hash));
 }
 throw new Error('Browser sign-in is no longer accepted. Sign in again; no operation was replayed.');
}

async function refreshCsrf(previous){
 if(csrf&&csrf!==previous)return;
 csrfRequest??=(async()=>{
  const settings=await authenticatedFetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});
  if(!settings.ok)throw new Error('Could not refresh the observatory connection.');
  const token=(await settings.json()).csrf_token;
  if(typeof token!=='string'||!/^[a-zA-Z0-9_-]{43}$/.test(token)||token===previous)
   throw new Error('Could not refresh the observatory connection.');
  csrf=token;
 })().finally(()=>{csrfRequest=null;});
 await csrfRequest;
}

export async function sessionFetch(url,options){
 if(expired)throw new Error('Sign in again before continuing. No operation was replayed.');
 if(typeof url!=='string'||!url.startsWith('/api/')||options?.method!=='POST')
  return authenticatedFetch(url,options);
 const headers=new Headers(options.headers);
 if(!headers.has(csrfHeader))return authenticatedFetch(url,options);
 if(csrf)headers.set(csrfHeader,csrf);
 const previous=headers.get(csrfHeader);
 const response=await authenticatedFetch(url,{...options,headers});
 if(response.status!==403)return response;
 const rejection=await response.clone().json().catch(()=>null);
 if(rejection?.code!=='csrf_refresh_required')return response;
 await refreshCsrf(previous);
 let body;
 try{body=JSON.parse(options.body);}catch{/* Do not replay an unknown request. */}
 const action=body?.action;
 const background=url==='/api/telescopes/v1'&&action==='session_view'||
  url==='/api/preview/v1/live'&&['status','frame','attach'].includes(action);
 // The server declined this request before dispatch. Connect only acquires
 // verified interfaces. Movement and other controls still require a new action.
 const connect=url==='/api/observe/v1'&&action==='connect'&&body.source==='alpaca';
 if(!background&&!connect)throw new Error('The observatory connection was refreshed. Repeat the action when ready.');
 headers.set(csrfHeader,csrf);
 return authenticatedFetch(url,{...options,headers});
}
