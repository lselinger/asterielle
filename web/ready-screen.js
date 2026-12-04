// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// A consumer summary of evidence; no network, authority or hardware operations.
const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text)e.textContent=text;if(cls)e.className=cls;return e;};
export function readyFacts(profile,elapsed=0){
 const r=profile?.observatory?.readiness;
 if(!r)return {ready:false,mount:'Not connected',camera:'Not connected',updates:'Not started',age:null};
 const fresh=part=>part.responding&&part.age_seconds!==null&&part.age_seconds+elapsed<30;
 const mount=fresh(r.mount),camera=fresh(r.camera);
 return {ready:mount&&camera&&!profile.observatory.safety_stop,
  mount:mount?'Mount responding':r.mount.status==='connection_required'?'Mount connection required':r.mount.owned||r.mount.connection_verified?'Connected · waiting for readings':r.mount.status==='stale'?'Mount readings are stale':'Mount unavailable',
  camera:camera?'Camera idle':r.camera.status==='connection_required'?'Camera connection required':r.camera.owned||r.camera.connection_verified?'Connected · waiting for readings':r.camera.status==='stale'?'Camera readings are stale':'Camera unavailable',
  updates:r.telemetry_health==='updating'?r.partial_readings?'Automatic updates on · some readings unavailable':'Automatic updates on':r.telemetry_health==='needs_attention'?'Some readings unavailable · connection tracked separately':'Updates paused',
  age:Math.max(r.mount.age_seconds??Infinity,r.camera.age_seconds??Infinity)+elapsed,
  partial:camera&&!mount?'Your camera is responding, but the mount needs attention.':mount&&!camera?r.camera.status==='connection_required'?'Your mount is responding. Connect the camera for sensor readings.':'Your mount is responding. Camera readings are unavailable.':'Your connection needs attention.'};
}
export function renderReady(root,profile,elapsed=0){
 const facts=readyFacts(profile,elapsed),s=profile?.observatory;
 const owned=new Set(s?.owned_interfaces);
 const mountOwned=owned.has('telescope:0'),telephotoOwned=owned.has('camera:0'),wideOwned=owned.has('camera:1');
 const localInterfaces=[];
 if(mountOwned)localInterfaces.push('mount');
 if(telephotoOwned)localInterfaces.push('telephoto camera');
 if(wideOwned)localInterfaces.push('wide-angle camera');
 const hasOwned=localInterfaces.length>0;
 let connection='Not connected here';
 if(mountOwned&&telephotoOwned)connection=wideOwned?'Mount and both cameras verified here':'Mount and camera verified here';
 else if(hasOwned){
  const names=localInterfaces.join(' and ');
  connection=names[0].toUpperCase()+names.slice(1)+' verified here';
 }else if(s?.observation_session&&facts.ready)connection='Responding · read-only observation';
 const ageText=Number.isFinite(facts.age)?`${profile?.alpaca?.provenance==='synthetic_fixture'?'Synthetic peer':'Telescope readings'} · ${Math.floor(facts.age)}s since equipment update`:'No current equipment readings yet.';
 const signature=JSON.stringify([facts.ready,facts.mount,facts.camera,facts.updates,facts.partial,profile?.model_name,profile?.alpaca?.provenance,connection]);
 if(root.dataset.readySignature===signature){root.querySelector('.ready-age').textContent=ageText;return facts;}
 root.dataset.readySignature=signature;
 root.replaceChildren();
 root.append(node('p',profile?.alpaca?.provenance==='synthetic_fixture'?'SYNTHETIC TEST PEER':'YOUR OBSERVATORY','eyebrow'));
 root.append(node(root.id==='welcome-ready-summary'?'h1':'h2',facts.ready?'Your sky is ready.':profile?hasOwned?'You’re connected. Let’s check your equipment.':'Let’s get you connected.':'Welcome to your observatory.'));
 root.append(node('p',profile?.model_name||'Your telescope is ready to be discovered.','ready-identity'));
 const list=node('dl',null,'ready-facts');
 for(const [label,value] of [['Connection',connection],['Mount',facts.mount],['Camera',facts.camera],['Updates',facts.updates]]){
  const row=node('div');row.append(node('dt',label),node('dd',value));list.append(row);
 }
 root.append(list);
 root.append(node('p',ageText,'small muted ready-age'));
 if(!facts.ready&&hasOwned)root.append(node('p',facts.partial,'small'));
 root.append(node('p','Ready to explore the sky and plan. Alignment, physical preparation and imaging readiness have not been verified.','small muted'));
 const links=node('div',null,'ready-actions');
 const explore=node('a','Explore the sky','button primary-button');explore.href='/planner#catalogue-title';
 const plan=node('a','Plan tonight','quiet-link');plan.href='/planner';links.append(explore,plan);root.append(links);
 return facts;
}
