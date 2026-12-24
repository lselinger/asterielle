// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
function readAge(value){
  const stamp=Date.parse(value?.read_at||'');
  return Math.max(value?.age_seconds||0,Number.isFinite(stamp)?(Date.now()-stamp)/1000:0,0);
}
function fresh(value){return value?.state==='available'&&readAge(value)<30;}
export function heaterText(value){
  if(!value)return 'Heater state unavailable · Check heater';
  const age=Math.round(readAge(value));
  const label=value.enabled?'ON':'OFF';
  return fresh(value)? 'Heater '+label+' · device read '+age+' s ago':
    'Heater state stale · last read '+label+' · Check heater';
}
export function installHeaterControl(host,send){
  const status=document.createElement('output');status.setAttribute('role','status');
  const read=document.createElement('button');read.type='button';read.textContent='Check heater';
  const toggle=document.createElement('button');toggle.type='button';toggle.hidden=true;
  read.onclick=()=>send(null);
  host.classList.add('observe-actions');
  host.append(status,read,toggle);
  return (value,ready,visible=true)=>{
    host.hidden=!visible;status.textContent=heaterText(value);read.disabled=!ready;
    toggle.hidden=!fresh(value);
    toggle.textContent=value?.enabled?'Turn heater off':'Turn heater on';
    toggle.disabled=!ready;
    toggle.onclick=()=>send(!value.enabled);
  };
}
