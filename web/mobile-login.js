// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Ephemeral in-memory link only. No saved credentials, providers or device calls.
export async function installPhoneLogin({host}) {
 if(document.getElementById('connect-phone'))return;
 let state;try{const r=await fetch('/api/access/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!r.ok)return;state=await r.json();}catch{return;}
 if(!state.authentication||document.getElementById('connect-phone'))return;
 const node=(tag,text)=>{const e=document.createElement(tag);if(text)e.textContent=text;return e;};
 const css=node('link');css.rel='stylesheet';css.href='/mobile-login.css';document.head.append(css);
 const button=node('button','Connect Phone');button.id='connect-phone';button.type='button';host.append(button);
 const dialog=node('dialog');dialog.className='phone-login';dialog.setAttribute('aria-labelledby','phone-login-title');
 const title=node('h2','Connect your phone');title.id='phone-login-title';
 const intro=node('p','Scan this private, single-use QR and confirm pairing on your phone. It grants ordinary Asterielle access, including existing telescope controls. Share only with someone you trust.');
 const prerequisites=node('p','Your phone must reach this same HTTPS address over LAN/VPN and trust its certificate. QR login cannot install certificate trust or verify phone reachability. No separate app needed.');
 const origin=node('p',location.origin);origin.className='phone-origin';
 const qr=node('div');qr.className='phone-qr';qr.setAttribute('aria-label','Private phone login QR code');
 const status=node('p');status.id='phone-login-status';status.setAttribute('role','status');
 const copy=node('button','Copy Link'),renew=node('button','Generate new QR'),close=node('button','Close');for(const e of [copy,renew,close])e.type='button';
 const fallback=node('input');fallback.type='text';fallback.readOnly=true;fallback.hidden=true;fallback.setAttribute('aria-label','Temporary login link; keep private');
 const actions=node('div');actions.className='button-row';actions.append(copy,renew,close);
 const pocket=node('a','Open Pocket Observatory with normal sign-in');pocket.href='/pocket';
 dialog.append(title,intro,origin,qr,status,actions,fallback,pocket,prerequisites,node('p','The phone gets its own eight-hour session. Closing this dialog cancels any unused QR.'));
 document.body.append(dialog);let link='',timer=null,generation=0,expires=0;
 function clear(){link='';fallback.value='';fallback.hidden=true;qr.replaceChildren();copy.disabled=true;clearInterval(timer);timer=null;}
 function tick(){const seconds=Math.max(0,Math.ceil((expires-performance.now())/1000));if(!seconds){clear();status.textContent='QR expired. Generate a new one; no access was granted by this display.';return;}status.textContent=`Single use · expires in ${seconds} seconds. Generating a new QR invalidates the previous one.`;}
 function render(rows){if(!Array.isArray(rows)||rows.length<21||rows.length>177||rows.some(r=>typeof r!=='string'||r.length!==rows.length||!/^[01]+$/.test(r)))throw Error('QR response was invalid. Generate again.');
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg'),size=rows.length+8;svg.setAttribute('viewBox',`0 0 ${size} ${size}`);svg.setAttribute('role','img');svg.setAttribute('aria-label','Scan to sign in to this observatory; private single-use credential');
  const back=document.createElementNS(ns,'rect');back.setAttribute('width',size);back.setAttribute('height',size);back.setAttribute('fill','#fff');svg.append(back);
  const path=document.createElementNS(ns,'path');path.setAttribute('fill','#000');let d='';rows.forEach((row,y)=>[...row].forEach((bit,x)=>{if(bit==='1')d+=`M${x+4} ${y+4}h1v1h-1z`;}));path.setAttribute('d',d);svg.append(path);qr.append(svg);
 }
 async function request(action){
   const ready=await fetch('/api/onboarding/v1/readiness',{cache:'no-store',signal:AbortSignal.timeout(10000)});if(!ready.ok)throw Error('Sign in again before connecting your phone.');const {csrf_token}=await ready.json();
   return fetch('/api/access/v1/mobile',{method:'POST',cache:'no-store',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf_token},body:JSON.stringify({action}),signal:AbortSignal.timeout(10000)});
 }
 let issuing=Promise.resolve();
 async function generate(){const token=++generation;clear();status.textContent='Creating a private phone link…';renew.disabled=true;
  try{if(!state.encrypted)throw Error('Open Asterielle using its authenticated HTTPS LAN/VPN address first.');
   const response=await request('issue');
   const data=await response.json();if(token!==generation||!dialog.open)return;if(!response.ok)throw Error(data.error||'Phone link unavailable. Sign in again or try later.');
   const url=new URL(data.link);if(url.origin!==location.origin||url.protocol!=='https:'||url.pathname!=='/access'||url.search||!/^#phone=[A-Za-z0-9_-]{43}$/.test(url.hash)||data.expires_in_seconds!==120)throw Error('Unexpected phone link; no QR displayed.');
   render(data.qr);link=data.link;copy.disabled=false;expires=performance.now()+data.expires_in_seconds*1000;tick();timer=setInterval(tick,1000);
  }catch(error){if(token===generation&&dialog.open){clear();status.textContent=error.message;}}
  finally{if(token===generation)renew.disabled=false;}
 }
 button.onclick=()=>{dialog.showModal();issuing=generate();close.focus();};renew.onclick=()=>{issuing=generate();};close.onclick=()=>dialog.close();
 dialog.addEventListener('close',async()=>{
  generation++;clear();button.disabled=true;
  try{
   await issuing;
   if(state.encrypted && !(await request('cancel')).ok)throw Error();
  }catch{button.title='Cancellation could not be confirmed. Unused links expire after two minutes.';}
  finally{button.disabled=false;button.focus();}
 });
 copy.onclick=async()=>{if(!link)return;try{await navigator.clipboard.writeText(link);status.textContent='Private link copied. It expires soon and works once.';}catch{fallback.value=link;fallback.hidden=false;fallback.focus();fallback.select();status.textContent='Copy the selected private link; it expires soon.';}};
}
