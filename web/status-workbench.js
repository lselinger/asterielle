// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Equipment's two instruments share the production freeform geometry model.
   This adapter moves existing DOM; it owns no telemetry, weather or device reader. */
import {defaults,place,resizeRect,nudge,validPosition,migrate} from '/workbench/layout.js';
const KEY='openseestar.equipment-status-layout.v1';
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text)n.textContent=text;return n;};
let installed;
export function statusWorkbench(active){
 if(!installed){
  const health=document.querySelector('.eq-health'),weather=document.querySelector('.eq-environment'),home=document.querySelector('[data-workspace="equipment"]');
  if(!health||!weather||!home)return;installed=install(home,health,weather);
 }
 installed.activate(active);
}
function install(home,health,weather){
 const anchor=el('span');anchor.hidden=true;health.before(anchor);
 const workspace=el('section','status-workspace'),heading=el('header','view-heading');heading.append(el('h2',null,'Observatory Status'),el('p',null,'Equipment health and observing weather, arranged your way.'));workspace.append(heading);document.getElementById('contact-equipment').after(workspace);
 const scroll=el('div','status-workbench'),canvas=el('div','status-canvas');scroll.append(canvas);workspace.append(scroll);
 const hint=el('p','status-layout-hint','Drag titles or resize edges. Arrow keys move; Shift + arrows resize. Escape cancels. Mobile keeps your desktop arrangement.');
 const reset=el('button',null,'Reset status layout');reset.type='button';hint.append(reset);scroll.before(hint);
 const announcement=el('p','sr-only');announcement.setAttribute('role','status');scroll.append(announcement);
 let state=initial(),blocked=false,gesture=null;
 try{const raw=localStorage.getItem(KEY);if(raw)state=migrate(JSON.parse(raw));}catch{blocked=true;announcement.textContent='Saved status layout could not be read; preserved until you explicitly reset it.';}
 function initial(){const s=defaults();for(const id of s.order)s.status[id]='removed';s.status.telescope=s.status.weather='shown';s.widgets.telescope={x:0,y:0,width:396,height:360};s.widgets.weather={x:408,y:0,width:504,height:384};return s;}
 const cards={};
 for(const [id,title,content]of [['telescope','Equipment Health',health],['weather','Weather',weather]]){
  const card=el('section','status-instrument');card.dataset.statusTool=id;card.setAttribute('aria-label',title);
  const header=el('header','status-instrument-heading'),move=el('button','status-move',title);move.type='button';move.dataset.statusMove='';move.title='Drag or use arrow keys to move; Shift + arrows resize';header.append(move);
  const body=el('div','status-instrument-body');card.append(header,body);
  if(id==='telescope'){const empty=el('p','status-health-empty','Equipment health awaits current device readings. Connection controls and detailed equipment information remain below.');body.append(empty);}
  for(const edge of ['n','s','e','w','ne','nw','se','sw']){const handle=el('button','status-resize '+edge);handle.type='button';handle.dataset.statusResize=edge;handle.setAttribute('aria-label',`Resize ${title} ${edge}`);card.append(handle);}
  canvas.append(card);cards[id]={card,body,content};
 }
 function paint(){
  const mobile=matchMedia('(max-width:700px)').matches;
  for(const [id,{card}]of Object.entries(cards)){
   const r=state.widgets[id];for(const key of ['x','y','width','height'])card.style.setProperty('--'+key,r[key]+'px');
  }
  canvas.style.height=mobile?'auto':Math.max(...Object.values(cards).map(({card})=>{const r=state.widgets[card.dataset.statusTool];return r.y+r.height;}))+12+'px';
  canvas.style.minWidth=mobile?'0':Math.max(...Object.keys(cards).map(id=>state.widgets[id].x+state.widgets[id].width))+'px';
 }
 function save(){if(blocked)return;try{localStorage.setItem(KEY,JSON.stringify(state));}catch{announcement.textContent='Layout could not be saved. Existing preferences are preserved.';}}
 reset.onclick=()=>{state=initial();blocked=false;save();paint();};
 canvas.addEventListener('keydown',e=>{
  const control=e.target.closest('[data-status-move],[data-status-resize]');if(!control||!e.key.startsWith('Arrow')||matchMedia('(max-width:700px)').matches)return;
  e.preventDefault();const id=control.closest('[data-status-tool]').dataset.statusTool;nudge(state,id,e.key,e.shiftKey||control.hasAttribute('data-status-resize'));paint();save();
 });
 canvas.addEventListener('pointerdown',e=>{
  const handle=e.target.closest('[data-status-move],[data-status-resize]');if(!handle||e.button!==0||matchMedia('(max-width:700px)').matches)return;
  e.preventDefault();handle.focus();handle.setPointerCapture(e.pointerId);const id=handle.closest('[data-status-tool]').dataset.statusTool;
  gesture={handle,id,pointer:e.pointerId,x:e.clientX,y:e.clientY,before:{...state.widgets[id]},edge:handle.dataset.statusResize,proposal:null};
 });
 canvas.addEventListener('pointermove',e=>{
  const g=gesture;if(!g||e.pointerId!==g.pointer)return;const dx=e.clientX-g.x,dy=e.clientY-g.y;
  g.proposal=g.edge?resizeRect(g.id,g.before,g.edge,dx,dy):{...g.before,x:Math.max(0,g.before.x+dx),y:Math.max(0,g.before.y+dy)};
  const card=cards[g.id].card;card.classList.toggle('status-conflict',!validPosition(state,g.id,g.proposal));
  for(const key of ['x','y','width','height'])card.style.setProperty('--'+key,g.proposal[key]+'px');
 });
 function finish(cancel=false){const g=gesture;if(!g)return;gesture=null;if(!cancel&&g.proposal)place(state,g.id,g.proposal,{resize:!!g.edge,edge:g.edge||'se'});cards[g.id].card.classList.remove('status-conflict');try{g.handle.releasePointerCapture(g.pointer);}catch{}paint();if(!cancel)save();announcement.textContent=cancel?'Layout change cancelled.':'Instrument placed; other instruments remain unchanged.';}
 canvas.addEventListener('pointerup',()=>finish());canvas.addEventListener('pointercancel',()=>finish(true));canvas.addEventListener('keydown',e=>{if(e.key==='Escape')finish(true);});
 new ResizeObserver(paint).observe(scroll);window.addEventListener('resize',paint);
 return {activate(active){
  workspace.hidden=scroll.hidden=hint.hidden=!active;
  if(active){for(const {body,content}of Object.values(cards))if(content.parentElement!==body)body.append(content);}
  else if(health.parentElement===cards.telescope.body)anchor.after(health);
  const empty=canvas.querySelector('.status-health-empty');if(empty)empty.hidden=!health.hidden;
  paint();
 }};
}
