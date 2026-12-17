// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {installIdentity} from './identity.js';
import {installObservatoryHUD} from '/observatory-hud.js';
import {demoWeather,weatherModel} from './weather-data.js';
import {weatherWidget} from './weather-widget.js';
import {KEY as BASE_KEY,TOOLS,toolFor,toolType,addViewer,GAP,STEP,defaults,migrate,consolidateEquipment,shown,hide,restore,place,resizeRect,nudge,toggleMaximum,validPosition,settle,fitPictureRect,boundedPictureResize} from './layout.js';
const production=document.body.dataset.production==='true',application=production?await import('./application.js'):null;
const requestedView=new URLSearchParams(location.search);
const openRemote=production&&['remote','live','stargazing','terrestrial','camera'].includes(requestedView.get('view'));
const requestedCamera=requestedView.get('view')==='camera'?'live-camera':'remote';
const standalone=openRemote&&requestedView.get('standalone')==='1';
const identityReview=production||new URLSearchParams(location.search).has('identity'),weatherReview=new URLSearchParams(location.search).has('weather');
const productionKey='openseestar.workbench.v1';
const priorKey=production?productionKey+'.equipment':BASE_KEY+(identityReview?'.identity-review':weatherReview?'.weather-review':'');
const KEY=priorKey+'.trajectory';
const $=id=>document.getElementById(id),node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text)e.textContent=text;return e;};
function canvasWidth(){
 const workbench=$('workbench');
 const style=getComputedStyle(workbench);
 return Math.floor(workbench.clientWidth-parseFloat(style.paddingLeft)-parseFloat(style.paddingRight));
}
let considerActivePreview=true;
const forWorkspace=state=>production?consolidateEquipment(state):state;
let state=forWorkspace(defaults(Math.max(360,canvasWidth()-16))),savedLayout=false,legacyRaw=null,storageBlocked=false,storageMessage='',mockSelection=null,gesture=null,ignoreRailClick=null,frame=0,autoScroll=0;
try{const raw=localStorage.getItem(KEY)||localStorage.getItem(priorKey)||(production?localStorage.getItem(productionKey):null);if(raw){const value=JSON.parse(raw);state=forWorkspace(migrate(value,$('rows').clientWidth||1100));legacyRaw=value.version===1?raw:null;savedLayout=true;}}catch{storageBlocked=true;storageMessage='Saved layout could not be verified. It is preserved; Reset layout explicitly to start again.';}
if(production){state.notes='';state.theme=window.OpenSeestarTheme?.get()||state.theme;}
if(openRemote&&state.status[requestedCamera]!=='shown')restore(state,requestedCamera);
const requestedTool=production&&!standalone?(requestedView.get('tool')==='telescope'?'equipment':requestedView.get('tool')):null;
const revealedTool=requestedTool&&Object.hasOwn(state.widgets,requestedTool)&&state.status[requestedTool]!=='shown'&&restore(state,requestedTool);
if(standalone){
 for(const id of shown(state))if(id!==requestedCamera)hide(state,id,'removed');
 document.body.classList.add('standalone-remote');
 if(requestedCamera==='live-camera')document.body.classList.add('standalone-camera');
 document.querySelector('.workbench-heading h1').textContent=requestedView.get('view')==='stargazing'?'Astronomical Imaging':requestedCamera==='live-camera'?'Live Camera':requestedView.get('view')==='terrestrial'?'Terrestrial':'Remote Control';
}
const identityController=identityReview?installIdentity({production}):null;
const observatoryHUD=production?installObservatoryHUD(document.querySelector('header.topbar')):null;
document.body.classList.add('freeform-workbench');$('rows').classList.add('workbench-canvas');$('rows').setAttribute('aria-label','Freeform observatory canvas');
$('new-row').hidden=true;document.querySelector('.grid-tag').textContent='Freeform · 24px grid · magnetic edges';
$('drag-help').textContent='Drag an instrument into any open space. Move freely; alignment and the 24px grid apply on release. Nearby edges prefer a 12px gap. Conflicts never move other instruments. On narrow screens the desktop arrangement is preserved.';
const help=$('drag-help').nextElementSibling;if(help)help.textContent='Resize with edges/corners or arrow keys on the resize handle. Images keep their display proportions. Arrow keys on a title move it. Escape cancels. Layout options, Min and Maximize offer button alternatives. Preferences are local to this workspace.';
const pulseHost=production?node('section','pulse-instrument'):null;
let pulseInstance;
const templates=production?application.templates:{
 pulse:'<p>Pulse is available in the production Workbench.</p>',
 remote:'<p>Remote control is available in the production Workbench. Lab only: no device transport or commands.</p>',
 telescope:`<div class="mock-label">Mock device · no connection</div><div class="scope-hero"><div><h3>Seestar S30 Pro</h3><p>Your telescope belongs<br>at the heart of the night.</p><span class="pill">◇ Demonstration state</span><div class="scope-details">No telemetry or commands.<br>Illustration only; pose is not measured.</div></div><img src="/visual/s30-pro.webp" alt="Existing S30 Pro illustration, not a live telescope view"></div>`,
 weather:'',
 targets:`<div class="mock-label">Mock discovery · no visibility calculation</div><div class="target-choice"><span class="target-glyph" aria-hidden="true">◎</span><div><strong>Andromeda</strong><small>M31 · galaxy</small></div><button type="button" data-plan-target="Andromeda">Try plan</button></div><div class="target-choice"><span class="target-glyph" aria-hidden="true">✧</span><div><strong>Orion Nebula</strong><small>M42 · emission nebula</small></div><button type="button" data-plan-target="Orion Nebula">Try plan</button></div><p class="discover-extra">A place for real catalogue cards in a future workbench. These symbols are decorative, not target photographs.</p>`,
 preview:`<div class="mock-label">Mock image workspace</div><div class="schematic"><svg viewBox="0 0 800 380" role="img" aria-label="Synthetic instrument framing diagram; no telescope image"><g fill="none" stroke="#39516f" stroke-width="1"><path d="M400 0V380M0 190H800"/><circle cx="400" cy="190" r="130" stroke-dasharray="3 7"/><circle cx="400" cy="190" r="68"/><path d="M180 90h40M180 90v40M620 90h-40M620 90v40M180 290h40M180 290v-40M620 290h-40M620 290v-40"/></g><g fill="#c7d6ed"><circle cx="240" cy="120" r="2"/><circle cx="530" cy="85" r="1.5"/><circle cx="600" cy="245" r="2"/><circle cx="310" cy="290" r="1.5"/><circle cx="448" cy="152" r="1.5"/></g><path d="M383 190h34M400 173v34" stroke="#8cb3d8" fill="none"/></svg><span class="preview-caption">Schematic preview · no camera or image stream</span></div>`,
 plan:`<div class="mock-label">Local mock itinerary</div><h3>A little room for discovery.</h3><ol class="plan-items"><li><strong>Andromeda</strong><span>60 min</span></li><li><strong>Orion Nebula</strong><span>30 min</span></li></ol><small>No saved observing plan is read or changed. The sample schedule is not calculated or executable.</small>`,
 notes:`<div class="mock-label">Lab notes · stored only here</div><label class="sr-only" for="lab-notes">Workbench Lab notes</label><textarea id="lab-notes" class="notes-field" maxlength="4000" spellcheck="true"></textarea>`
};
let weather=production?{...weatherModel({state:'unavailable',values:{},source:'No consented forecast loaded'}),live:true}:demoWeather(),weatherView={hour:0,hourScroll:0,details:false};
function paintWeather(){const host=document.querySelector('[data-kind=weather]');if(host)weatherWidget(host,weather,weatherView,paintWeather);}

function announce(text){$('announcer').textContent=text;}
function persist(message='Workbench layout saved.'){
 if(standalone)return;
 if(storageBlocked){$('save-status').textContent=storageMessage;return;}
 try{if(legacyRaw&&!localStorage.getItem(KEY+'.before-freeform'))localStorage.setItem(KEY+'.before-freeform',legacyRaw);localStorage.setItem(KEY,JSON.stringify(state));legacyRaw=null;storageMessage=message;}catch{storageMessage='Layout changed in this tab; browser storage is unavailable.';}
 $('save-status').textContent=storageMessage;
}
const mobile=()=>$('workbench').clientWidth<600;
const pictureAspects=new Map();
function focusTool(id,handle='move'){
 const card=document.querySelector(`[data-tool="${id}"]`);
 const b=card?.querySelector(pictureAspects.has(id)&&handle==='move'?'.picture-layout-controls [data-move]':
   handle==='resize'?'.canvas-resize-se':`[data-${handle}]`);b?.closest('article').scrollIntoView({block:'nearest',inline:'nearest'});b?.focus({preventScroll:true});identityController?.syncFocus();
}
function commit(message,id,handle='move'){persist(message);render();if(id)focusTool(id,handle);announce(message);}
function makeButton(text,label,action){const e=node('button','',text);e.type='button';e.setAttribute('aria-label',label);e.title=label;e.dataset.action=action;return e;}
function titleFor(id){return toolType(id)==='preview'&&id!=='preview'?'Image viewer '+id.slice(8):toolFor(id).title;}
function panel(id){
 const titleText=titleFor(id),card=node('article','lab-panel');card.dataset.tool=id;card.dataset.frame=['preview','telescope'].includes(toolType(id))?'feature':'standard';card.setAttribute('aria-label',titleText+' tool');
 const head=node('header','panel-header'),title=node('h2'),handle=makeButton('',`Move ${titleText}. Drag anywhere or use arrow keys.`,'move');handle.className='move-handle';handle.dataset.move='';handle.append(identityController?identityController.icon(toolType(id)):node('span','dots','⠿'),node('span','tool-title',titleText));title.append(handle);
 const controls=node('div','panel-controls'),menu=node('details','layout-menu'),summary=node('summary','','⋯');summary.setAttribute('aria-label',`Layout options for ${titleText}`);menu.dataset.transientMenu='';
 const choices=node('div','menu');for(const [text,action]of [['Left','left'],['Right','right'],['Up','up'],['Down','down'],['Minimum','minimum'],['Wider','wider'],['Narrower','narrower'],['Taller','taller'],['Shorter','shorter']])choices.append(makeButton(text,`${text}: ${titleText}`,action));menu.append(summary,choices);if(production&&id==='remote'){const stateLabel=node('span','equipment-state remote-header-state');stateLabel.dataset.remoteHeaderStatus='';controls.append(stateLabel);}controls.append(menu,makeButton('−',`Minimize ${titleText}`,'minimize'),makeButton('×',`Remove ${titleText}`,'remove'));head.append(title,controls);
 const body=node('div','panel-body'),content=node('div','tool-content');body.tabIndex=0;body.setAttribute('aria-label',titleText+' contents');content.dataset.kind=id;content.innerHTML=id==='pulse'&&production?'':templates[toolType(id)];
 if(id==='pulse'&&production)content.append(pulseHost);
 if(id==='weather')weatherWidget(content,weather,weatherView,paintWeather);body.append(content);
 if(id==='plan'&&mockSelection)content.querySelector('h3').textContent=`Selected in the lab: ${mockSelection}`;
 if(id==='notes'&&!production)content.querySelector('textarea').value=state.notes;
 const footer=node('footer','panel-footer'),sizes=node('div','size-buttons'),max=makeButton(state.maximized[id]?'Restore':'Maximize',`Toggle suggested maximum for ${titleText}`,'maximum');max.setAttribute('aria-pressed',String(!!state.maximized[id]));sizes.append(makeButton('Min',`Suggested minimum for ${titleText}`,'minimum'),max);footer.append(sizes,node('span','size-readout'));
 card.append(head,body,footer);
 if(toolType(id)==='preview'){
  const floatingControls=node('div','picture-layout-controls');
  const move=makeButton('✥','Move Picture Frame. Drag or use arrow keys.','move');
  move.dataset.move='';
  floatingControls.append(move,makeButton('−','Minimize Picture Frame','minimize'),
                          makeButton('×','Return Picture Frame to sidebar','remove'));
  card.append(floatingControls);
 }
 for(const edge of ['n','ne','e','se','s','sw','w','nw']){const grip=makeButton(edge==='se'?'◢':'',`Resize ${titleText}, ${edge} edge. Arrow keys resize; images stay proportional.`,'resize');grip.className='canvas-resize canvas-resize-'+edge;grip.dataset.resize=edge;grip.tabIndex=edge==='se'?0:-1;card.append(grip);}
 return card;
}
function imageGeometry(id){
 const aspect=pictureAspects.get(id);
 if(aspect)return {aspect,inset:10,chrome:10,picture:true};
 const v=state.viewers[id];if(!v?.width)return {};
 const card=document.querySelector(`[data-tool="${id}"]`),root=card?.querySelector('.wb-viewer'),viewport=card?.querySelector('.image-view-viewport'),body=card?.querySelector('.panel-body'),padding=body&&getComputedStyle(body);
 const inset=padding?parseFloat(padding.paddingLeft)+parseFloat(padding.paddingRight)+2:38;
 const chrome=root&&viewport?Math.max(180,root.getBoundingClientRect().height-viewport.getBoundingClientRect().height+parseFloat(padding.paddingTop)+parseFloat(padding.paddingBottom)+82):280;
 return {aspect:v.angle%180?v.height/v.width:v.width/v.height,inset,chrome};
}
function geometry(proposal=null){
 const narrow=mobile();document.body.classList.toggle('canvas-mobile',narrow);const canvas=$('rows'),width=Math.max(0,...shown(state).map(id=>{const r=id===gesture?.id&&proposal?proposal:state.widgets[id];return r.x+r.width;}));
 const height=Math.max(0,...shown(state).map(id=>{const r=id===gesture?.id&&proposal?proposal:state.widgets[id];return r.y+r.height;}));
 canvas.style.width=narrow?'100%':Math.max(canvasWidth(),width)+'px';canvas.style.height=narrow?'auto':Math.max($('workbench').clientHeight,height+420)+'px';
 for(const card of canvas.children){const id=card.dataset.tool,r=id===gesture?.id&&proposal?proposal:state.widgets[id];if(!r)continue;
  const aspect=pictureAspects.get(id);
  card.classList.toggle('picture-instrument',Boolean(aspect));
  card.style.left=narrow?'':r.x+'px';card.style.top=narrow?'':r.y+'px';card.style.width=narrow?'100%':r.width+'px';
  card.style.height=aspect&&narrow?'auto':(narrow?Math.min(900,Math.max(toolFor(id).minHeight,r.height)):r.height)+'px';card.style.zIndex=gesture?.id===id?'40':document.activeElement?.closest('[data-tool]')?.dataset.tool===id?'30':String(state.order.indexOf(id)+1);
  for(const b of card.querySelectorAll('.layout-menu .menu button[data-action],.panel-footer button[data-action]'))b.disabled=narrow;
  const read=card.querySelector('.size-readout');read.textContent=gesture?.id===id?`${Math.round(r.width)} × ${Math.round(r.height)} · ${Math.round(r.x)}, ${Math.round(r.y)}`:'';
 }
}
function render(){
 const active=document.activeElement?.closest('[data-tool]')?.dataset.tool;if(production)state.theme=window.OpenSeestarTheme?.get()||state.theme;
 document.documentElement.dataset.theme=state.theme;document.body.classList.toggle('rail-compact',state.compact);$('theme').value=state.theme;$('rail-toggle').setAttribute('aria-expanded',String(!state.compact));
 const entries=[...Object.keys(TOOLS).filter(id=>production?id!=='telescope':!['pulse','photographic-project'].includes(id)),...state.order.filter(id=>!Object.hasOwn(TOOLS,id))];
 $('tool-list').replaceChildren(...entries.map(id=>{const verb=state.status[id]==='shown'?'Focus':state.status[id]==='minimized'?'Restore':'Add',b=makeButton('',`${verb} ${titleFor(id)}, or drag into the canvas`,'tool');b.dataset.toolChoice=id;b.dataset.state=state.status[id];b.setAttribute('aria-describedby','drag-help');b.append(identityController?identityController.icon(toolType(id)):node('span','',toolFor(id).icon),node('span','rail-label',titleFor(id)));return b;}));
 if(production&&!standalone){const add=makeButton('','Add independent Image viewer','add-viewer');add.id='add-image-viewer';add.append(node('span','','＋'),node('span','rail-label','Image viewer'));$('tool-list').append(add);}
 const minimized=state.order.filter(id=>state.status[id]==='minimized');$('shelf').replaceChildren(...minimized.map(id=>{const b=makeButton('',`Restore ${titleFor(id)}`,'tool');b.dataset.toolChoice=id;b.append(identityController?identityController.icon(toolType(id)):node('span','',toolFor(id).icon),node('span','rail-label',titleFor(id)));return b;}));document.querySelector('.rail-shelf').hidden=!minimized.length;
 $('rows').replaceChildren(...shown(state).map(panel));$('empty').hidden=shown(state).length>0;$('save-status').textContent=storageMessage;geometry();identityController?.paint(state.theme);
 if(production)application.mount({
  openObservatoryMode:observatoryHUD.openMode,
  showActivePreview(view){
   if(!considerActivePreview||standalone||view?.stargazing||!(view?.requested||['starting','live','capturing'].includes(view?.phase)))return;
   considerActivePreview=false;
   const id=view?.terrestrial?'live-camera':'remote';
   if(state.status[id]!=='shown'&&restore(state,id))render();
  },
  pictureGeometry(id,aspect){
   const previous=pictureAspects.get(id);
   if(previous===aspect)return;
   if(!aspect){if(pictureAspects.delete(id))geometry();return;}
   pictureAspects.set(id,aspect);
   if(!gesture){
    const rectangle=state.widgets[id];
    const width=previous?Math.sqrt((rectangle.width-10)*(rectangle.height-10)*aspect)+10:
      Math.min(rectangle.width,(rectangle.height-10)*aspect+10);
    const fitted=fitPictureRect(rectangle,aspect,{width});
    const placed=settle(state,id,fitted,{radius:30000,picture:true});
    if(placed)state.widgets[id]=placed;
    persist('Picture Frame placement saved.');
    geometry();
   }
  },
  getViewer:id=>state.viewers[id]||{},saveViewer(id,value){state.viewers[id]={...state.viewers[id],...value};persist('Image viewing preferences saved.');},viewerLayout(){},
  imageGeometry(id,width,height,angle){
   const v=state.viewers[id]??={},first=!v.width,changed=v.width!==width||v.height!==height||v.angle!==angle;Object.assign(v,{width,height,angle});if(!changed||state.status[id]!=='shown'||mobile())return;
   requestAnimationFrame(()=>{if(gesture||!state.widgets[id]||state.status[id]!=='shown')return;const image=imageGeometry(id),before=state.widgets[id],r={...before};
    if(first){r.width=Math.max(toolFor(id).minWidth,Math.min(800,($('workbench').clientHeight-image.chrome-100)*image.aspect));r.height=(r.width-image.inset)/image.aspect+image.chrome;}
    else{r.width=Math.max(toolFor(id).minWidth,(before.height-image.chrome)*image.aspect+image.inset);r.height=(r.width-image.inset)/image.aspect+image.chrome;}
    const placed=settle(state,id,r,{radius:640});if(placed)state.widgets[id]=placed;geometry();document.querySelector(`[data-tool="${id}"] [data-move]`)?.scrollIntoView({block:'nearest',inline:'nearest'});persist('Image geometry saved.');
   });
  },setWeather(value){weather=value;paintWeather();},refreshHeader(){identityController?.paint(state.theme);}
 });
 if(production&&state.status.pulse==='shown'){
  if(pulseInstance)pulseInstance.relayout();
  else void import('/pulse.js').then(({mountPulse})=>{
   if(state.status.pulse==='shown'&&!pulseInstance)pulseInstance=mountPulse(pulseHost);
  });
 }else if(pulseInstance){pulseInstance.close();pulseInstance=null;}
 if(active&&document.querySelector(`[data-tool="${active}"]`))focusTool(active);
}
function changeSize(id,dx,dy){const image=imageGeometry(id),r=resizeRect(id,state.widgets[id],'se',dx,dy,image);return place(state,id,r,{resize:true,...image});}
function applyAction(id,action){
 if(['minimize','remove'].includes(action)){if(['remote','live-camera'].includes(id))considerActivePreview=false;hide(state,id,action==='minimize'?'minimized':'removed');commit(titleFor(id)+' '+action+'.');return;}
 if(mobile()){announce('Desktop placement is preserved on narrow screens.');return;}
 let changed=false;
 if(['left','right','up','down'].includes(action))changed=nudge(state,id,{left:'ArrowLeft',right:'ArrowRight',up:'ArrowUp',down:'ArrowDown'}[action]);
 else if(action==='maximum')changed=toggleMaximum(state,id,$('workbench').clientWidth,$('workbench').clientHeight,imageGeometry(id));
 else if(action==='minimum'||action==='compact'){const r=state.widgets[id],t=toolFor(id);changed=changeSize(id,t.minWidth-r.width,t.minHeight-r.height);}
 else if(['wider','narrower','taller','shorter'].includes(action))changed=changeSize(id,action==='wider'?STEP:action==='narrower'?-STEP:0,action==='taller'?STEP:action==='shorter'?-STEP:0);
 else return;
 commit(changed?'Instrument placement updated.':'No nearby space; previous placement retained.',id);
}
document.addEventListener('click',event=>{if(event.detail>0&&ignoreRailClick&&performance.now()<ignoreRailClick.until&&event.target.closest('[data-tool-choice]')?.dataset.toolChoice===ignoreRailClick.id){event.preventDefault();event.stopImmediatePropagation();}},true);
document.addEventListener('click',event=>{
 const b=event.target.closest('button');if(!b||gesture)return;
 if(b.dataset.action==='add-viewer'){const id=addViewer(state);if(id)commit('Independent Image viewer added.',id);else announce('Workspace instance limit reached.');return;}
 if(b.dataset.planTarget){mockSelection=b.dataset.planTarget;restore(state,'plan');commit(mockSelection+' selected in the mock plan.','plan');return;}
 if(b.dataset.toolChoice){const id=b.dataset.toolChoice;
  if(standalone&&id!==requestedCamera){location.assign('/?tool='+encodeURIComponent(id));return;}
  if(state.status[id]!=='shown'){restore(state,id);commit(titleFor(id)+' restored.',id);}else focusTool(id);return;}
 const card=b.closest('[data-tool]');if(card)applyAction(card.dataset.tool,b.dataset.action);
});
document.addEventListener('input',e=>{if(e.target.id==='lab-notes'){state.notes=e.target.value;persist('Lab notes saved locally.');}});
$('theme').onchange=()=>{state.theme=$('theme').value;if(production)window.OpenSeestarTheme?.set(state.theme);persist('Environment saved.');render();};
$('rail-toggle').onclick=()=>{state.compact=!state.compact;persist();render();};
$('reset').onclick=()=>{if(confirm('Reset this workspace layout? Images, plans, environment and opacity preferences are kept.')){const {theme,notes}=state;state=forWorkspace(defaults($('workbench').clientWidth-64));Object.assign(state,{theme,notes});storageBlocked=false;commit('Workspace layout reset.');}};
document.addEventListener('keydown',e=>{
 if(e.key==='Escape'&&gesture){e.preventDefault();finish(true);return;}
 const handle=e.target.closest('[data-move],[data-resize]');if(!handle||!e.key.startsWith('Arrow'))return;e.preventDefault();if(mobile()){announce('Desktop placement is retained on narrow screens.');return;}
 const id=handle.closest('[data-tool]').dataset.tool,isResize=handle.hasAttribute('data-resize');const image=imageGeometry(id);const changed=nudge(state,id,e.key,isResize,image);
 if(image.picture){persist();geometry();announce(changed?'Picture Frame updated.':'Picture Frame placement retained.');return;}
 commit(changed?'Instrument '+(isResize?'resized.':'moved.'):'Placement blocked; other instruments unchanged.',id,isResize?'resize':'move');
});
function canvasCoordinates(){
 const canvas=$('rows'),bounds=canvas.getBoundingClientRect();
 return {bounds,scale:bounds.width/(canvas.offsetWidth||bounds.width)||1};
}
function point(event){
 const {bounds,scale}=canvasCoordinates();
 return {x:(event.clientX-bounds.left)/scale,y:(event.clientY-bounds.top)/scale};
}
document.addEventListener('pointerdown',e=>{
 const handle=e.target.closest('[data-move],[data-resize],[data-tool-choice]');if(!handle||e.button!==0||mobile()||standalone)return;e.preventDefault();handle.focus({preventScroll:true});handle.setPointerCapture(e.pointerId);
 const id=handle.dataset.toolChoice||handle.closest('[data-tool]').dataset.tool;
 gesture={id,handle,pointer:e.pointerId,edge:handle.dataset.resize||'se',resize:handle.hasAttribute('data-resize'),fromRail:!!handle.dataset.toolChoice,before:structuredClone(state),origin:point(e),scale:canvasCoordinates().scale,client:{x:e.clientX,y:e.clientY},last:{x:e.clientX,y:e.clientY},proposal:{...state.widgets[id]},image:imageGeometry(id),active:false};
});
function previewGesture(){
 frame=0;const g=gesture;if(!g?.active)return;const p=g.resize?null:point({clientX:g.last.x,clientY:g.last.y});
 const dx=g.resize?(g.last.x-g.client.x)/g.scale:p.x-g.origin.x;
 const dy=g.resize?(g.last.y-g.client.y)/g.scale:p.y-g.origin.y;
 g.proposal=g.resize?resizeRect(g.id,g.before.widgets[g.id],g.edge,dx,dy,g.image):{...g.before.widgets[g.id],x:Math.max(0,g.fromRail?p.x-80:g.before.widgets[g.id].x+dx),y:Math.max(0,g.fromRail?p.y-20:g.before.widgets[g.id].y+dy)};
 const conflict=!validPosition(state,g.id,g.proposal);g.conflict=conflict;
 if(conflict&&g.resize&&g.image.picture)g.proposal=boundedPictureResize(state,g.id,g.before.widgets[g.id],g.proposal,g.edge,g.image.aspect);
 const card=document.querySelector(`[data-tool="${g.id}"]`);if(card){card.classList.add(g.resize?'is-resizing':'is-dragging');card.classList.toggle('placement-conflict',conflict);geometry(g.proposal);}
 else{const ghost=$('drag-ghost');ghost.hidden=false;ghost.style.left=g.last.x+12+'px';ghost.style.top=g.last.y+12+'px';ghost.textContent=titleFor(g.id)+(conflict?' · nearest clear position on release':' · release to place');}
 if(!g.resize&&g.active&&!autoScroll)autoScroll=requestAnimationFrame(scrollDrag);
}
function scrollDrag(){
 autoScroll=0;if(!gesture?.active)return;const r=$('workbench').getBoundingClientRect(),p=gesture.last;
 const dy=p.y>r.bottom-40?14:p.y<r.top+40?-14:0,dx=p.x>r.right-40?14:p.x<r.left+40?-14:0;
 if(dx||dy){$('workbench').scrollBy(dx,dy);if(!frame)frame=requestAnimationFrame(previewGesture);}autoScroll=requestAnimationFrame(scrollDrag);
}
document.addEventListener('pointermove',e=>{const g=gesture;if(!g||e.pointerId!==g.pointer||e.clientX===g.last.x&&e.clientY===g.last.y)return;g.last={x:e.clientX,y:e.clientY};if(!g.active&&Math.hypot(e.clientX-g.client.x,e.clientY-g.client.y)<5)return;g.active=true;if(!frame)frame=requestAnimationFrame(previewGesture);});
function finish(cancel=false){
 const g=gesture;if(!g)return;if(g.active&&!cancel)previewGesture();gesture=null;
 if(frame)cancelAnimationFrame(frame);if(autoScroll)cancelAnimationFrame(autoScroll);frame=autoScroll=0;try{g.handle.releasePointerCapture(g.pointer);}catch{}$('drag-ghost').hidden=true;
 if(!g.active)return;
 if(g.fromRail)ignoreRailClick={id:g.id,until:performance.now()+300};
 if(cancel){render();focusTool(g.id);announce('Placement cancelled.');return;}
 const bounds=$('workbench').getBoundingClientRect();if(!g.resize&&(g.last.x<bounds.left||g.last.x>bounds.right||g.last.y<bounds.top||g.last.y>bounds.bottom)){render();announce('Outside workspace; previous placement retained.');return;}
 if(g.fromRail&&state.status[g.id]!=='shown')restore(state,g.id);
 const moved=place(state,g.id,g.proposal,{resize:g.resize,edge:g.edge,...g.image});state.order=state.order.filter(id=>id!==g.id).concat(g.id);
 if(g.image.picture&&!g.fromRail){
  const card=g.handle.closest('[data-tool]');
  card?.classList.remove('is-resizing','is-dragging','placement-conflict');
  persist();
  geometry();
  announce(moved?'Picture Frame placement saved.':'Picture Frame placement retained.');
  return;
 }
 commit(!moved?'Previous placement retained; other instruments unchanged.':g.conflict?'Placed in the nearest clear space; other instruments unchanged.':'Instrument placed; grid and magnetic alignment applied.',g.id,g.resize?'resize':'move');
}
for(const type of ['pointerup','pointercancel'])document.addEventListener(type,e=>{if(gesture?.pointer===e.pointerId){gesture.last={x:e.clientX,y:e.clientY};finish(type==='pointercancel');}});
document.addEventListener('lostpointercapture',e=>{if(gesture?.pointer===e.pointerId)finish(true);});
let lastWidth=0;new ResizeObserver(()=>{const width=$('workbench').clientWidth;if(width===lastWidth)return;lastWidth=width;if(gesture)finish(true);geometry();}).observe($('workbench'));
document.addEventListener('focusin',e=>{if(e.target.closest('#rows'))geometry();});
if(revealedTool&&requestedTool==='pulse')persist('Pulse added to the Workbench.');
render();
if(requestedTool&&Object.hasOwn(state.widgets,requestedTool))focusTool(requestedTool);
if(!production){
 $('weather-scenario').onchange=()=>{weather=demoWeather($('weather-scenario').value);weatherView.hour=0;paintWeather();};
 $('weather-size').onchange=()=>{const sizes={small:[264,264],medium:[528,432],large:[960,696]},size=sizes[$('weather-size').value];if(!size)return;restore(state,'weather');const r=settle(state,'weather',{x:0,y:0,width:size[0],height:size[1]},{radius:30000});if(r)state.widgets.weather=r;commit('Weather review size applied.','weather');};
 $('weather-import').onchange=async()=>{const file=$('weather-import').files[0];if(!file)return;try{if(file.size>65536)throw Error('Weather snapshots are limited to 64 KiB.');const raw=JSON.parse(await file.text());weather=weatherModel(raw,{site:raw.site?.name||'Imported observatory',zone:raw.site?.timezone||'UTC'});paintWeather();$('weather-data-status').textContent='Imported snapshot only; no network request.';}catch(e){$('weather-data-status').textContent=e.message;}};
 if(weatherReview&&!savedLayout){$('weather-size').value='large';$('weather-size').dispatchEvent(new Event('change'));}
}
if(production)window.addEventListener('storage',e=>{if(e.key==='openseestar.theme')render();});
