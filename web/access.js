// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// A fragment never reaches HTTP logs. Remove it before fetching or navigating.
let phoneToken=/^#phone=([A-Za-z0-9_-]{43})$/.exec(location.hash)?.[1]||null;
if(location.hash.startsWith('#phone='))history.replaceState(null,'',location.pathname);
// Only known local pages/hash views can be resumed; never a token-bearing query or command.
const requestedReturn=new URLSearchParams(location.search).get('return');
const returnTo=phoneToken?'/pocket':typeof requestedReturn==='string'&&/^\/(?:planner|imaging|observe|telescope-setup|settings|pocket|picture-frame|pulse)?(?:#[a-z][a-z0-9-]{0,63})?$/.test(requestedReturn)?requestedReturn:'/';
let httpAccess=false;
const accessButton=document.querySelector('#access-form button'),httpAck=document.getElementById('access-http-ack');
httpAck.addEventListener('change',()=>{accessButton.disabled=httpAccess&&!httpAck.checked;});
const confirmation=document.getElementById('phone-confirm');
const accept=document.getElementById('phone-accept');
const status=document.getElementById('access-status');
fetch('/api/access/v1',{signal:AbortSignal.timeout(5000)}).then(async r=>{
 if(!r.ok)throw new Error();
 const state=await r.json();
 if(!state.authentication||state.signed_in&&!phoneToken){location.replace(returnTo);return;}
 document.getElementById('access-remember-option').hidden=!state.remember_browser;
 document.getElementById('phone-remember-option').hidden=!state.remember_browser;
 httpAccess=!state.encrypted;
 document.getElementById('access-http-warning').hidden=!httpAccess;
 accessButton.disabled=httpAccess&&!httpAck.checked;
 if(!phoneToken&&returnTo==='/pocket'){
  // An external launch can omit the Strict cookie on its first navigation.
  const signedIn=await fetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)}).catch(()=>null);
  if(signedIn?.ok){location.replace('/pocket');return;}
 }
 if(phoneToken&&state.encrypted)confirmation.hidden=false;
 else if(phoneToken){phoneToken=null;status.textContent='Phone pairing requires HTTPS.';}
}).catch(()=>{status.textContent='Connection security could not be checked. Reload before signing in.';});
document.getElementById('phone-decline').onclick=()=>{
 phoneToken=null;confirmation.hidden=true;document.getElementById('access-code').focus();
};
accept.onclick=async()=>{
 if(!phoneToken)return;
 const token=phoneToken;phoneToken=null;confirmation.hidden=true;accessButton.disabled=true;
 status.textContent='Pairing this phone…';
 try{
  const r=await fetch('/api/access/v1',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({mobile_token:token,remember_browser:document.getElementById('phone-remember').checked}),cache:'no-store',signal:AbortSignal.timeout(5000)});
  if(!r.ok)throw new Error();
  location.replace('/pocket#install');
 }catch{
  status.textContent='Pairing expired, was cancelled, or was already used. Generate a new QR, or sign in with the normal access code.';
  accessButton.disabled=false;
 }
};
document.getElementById('access-form').addEventListener('submit',async event=>{
 event.preventDefault();if(httpAccess&&!httpAck.checked)return;const button=event.target.querySelector('button'),input=document.getElementById('access-code'),status=document.getElementById('access-status');button.disabled=true;
 try{const response=await fetch('/api/access/v1',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code:input.value,remember_browser:document.getElementById('access-remember').checked}),signal:AbortSignal.timeout(5000)});input.value='';if(!response.ok)throw new Error(response.status===429?'Too many attempts. Wait a minute, then try again.':response.status===409?(await response.json()).error:'Check the code on your observatory computer and try again.');location.assign(returnTo);}
 catch(error){status.textContent=error.message;}
 finally{button.disabled=httpAccess&&!httpAck.checked;}
});
