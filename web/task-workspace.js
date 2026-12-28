// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Task routing and native disclosure only. Existing forms/state/authority stay put. */
import {installObservingLibrary} from '/observing-library.js';
import {rememberDisclosure} from '/observatory-preferences.js';
import {taskView} from '/application-shell.js';
const $=id=>document.getElementById(id),node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text)e.textContent=text;return e;};
export function installTaskWorkspace(){
 if(!document.body.classList.contains('app-shell')||document.body.dataset.tasksReady==='true')return;
 document.body.dataset.tasksReady='true';
 const main=$('main'),path=location.pathname;
 function disclose(element,label){
  if(!element)return null;
  const box=node('details','progressive-panel'),summary=node('summary','',label);
  element.before(box);box.append(summary,element);rememberDisclosure(box,path+label);return box;
 }
 function panel(id){return document.querySelector(`[aria-labelledby="${id}"]`);}
 let routePanels=[],library,lastHash;
 if(path==='/planner'){
  const catalogue=document.querySelector('.catalogue-panel'),column=document.querySelector('.plan-column');
  const overview=$('whole-night-overview'), desk=node('div','planning-desk mission-desk');
  const hero=node('section','panel desk-identity');
  const pageHeading=main.querySelector('.page-heading');
  const identity=node('p','desk-plan-identity muted');identity.id='desk-plan-identity';
  const saveState=node('span','plan-save-state');saveState.id='plan-save-state';saveState.setAttribute('role','status');
  pageHeading.querySelector('div').append(identity,saveState);hero.append(pageHeading);
  const standalone=new URLSearchParams(location.search).get('standalone')==='1';
  document.body.classList.toggle('desk-standalone',standalone);
  const workspaceControls=node('div','desk-workspace-controls');
  const fit=node('button','','Fit to viewport');fit.type='button';
  const fitKey='asterielle.planning-desk.fit.v1';
  let fitted=true;try{const pref=localStorage.getItem(fitKey);if(pref!==null)fitted=pref==='1';}catch{}
  const applyFit=()=>{document.body.classList.toggle('desk-fitted',fitted);fit.setAttribute('aria-pressed',String(fitted));fit.textContent=fitted?'Standard view':'Fit to viewport';};
  fit.onclick=()=>{fitted=!fitted;try{localStorage.setItem(fitKey,fitted?'1':'0');}catch{}applyFit();};
  workspaceControls.append(fit);applyFit();
  if(!standalone){
   const pop=node('a','button','Pop out');pop.href='/planner?standalone=1#plan';pop.target='_blank';pop.rel='noopener';
   pop.setAttribute('aria-label','Pop out Planning Desk');
   pop.addEventListener('click',event=>{if(event.button!==0||event.ctrlKey||event.metaKey||event.shiftKey||event.altKey)return;event.preventDefault();window.open(pop.href,'_blank','popup,noopener,width=1500,height=940');});
   workspaceControls.append(pop);
  }else{
   const full=node('button','','Fullscreen');full.type='button';
   full.onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();}catch{full.textContent='Fullscreen unavailable';}};
   document.addEventListener('fullscreenchange',()=>{full.textContent=document.fullscreenElement?'Exit fullscreen':'Fullscreen';});
   workspaceControls.append(full);
  }
  pageHeading.append(workspaceControls);
  const plannerStatus=$('planner-status');hero.append(pageHeading,plannerStatus);

  // Keep loading and errors visible even when the planner has not initialized.
  $('planner').before(hero);
  const metrics=node('div','desk-metrics');metrics.id='desk-metrics';
  const conditions=node('aside','desk-conditions');conditions.id='desk-conditions';conditions.setAttribute('aria-label','Calculated site and sky information');
  const controlsDeck=node('section','panel desk-controls');controlsDeck.setAttribute('aria-label','Plan controls');
  const controlsHead=node('h2','','Plan controls');
  const tools=node('div','desk-tools'), actions=node('div','desk-schedule-actions');
  actions.id='desk-schedule-actions';
  controlsDeck.append(controlsHead,actions,tools);
  overview.before(desk);desk.append(metrics,column,overview,conditions,controlsDeck);
  function availableHeight(){
   const header=document.querySelector('.shell-header');
   const top=desk.getBoundingClientRect().top+window.scrollY+12;
   const height=Math.max(260,Math.floor(window.innerHeight-top));
   const next=height+'px';
   if(desk.style.getPropertyValue('--desk-available')!==next)desk.style.setProperty('--desk-available',next);
  }
  const measure=new ResizeObserver(availableHeight);
  measure.observe(hero);const header=document.querySelector('.shell-header');if(header)measure.observe(header);
  window.addEventListener('resize',availableHeight);availableHeight();

  function toolWindow(id,label,payload){
   const dialog=node('dialog','desk-dialog'),bar=node('div','desk-dialog-bar');
   dialog.id=id;
   const title=node('h2','',label);title.id=id+'-title';dialog.setAttribute('aria-labelledby',title.id);
   const close=node('button','','Close');close.type='button';close.onclick=()=>dialog.close();
   bar.append(title,close);const feedback=node('p','desk-dialog-feedback');feedback.setAttribute('role','alert');feedback.hidden=true;dialog.append(bar,feedback);
   dialog.addEventListener('close',()=>{feedback.hidden=true;});
   if(payload)dialog.append(payload);
   document.body.append(dialog);
   return dialog;
  }
  function toolButton(label,dialog,container=tools,glyph=''){
   const button=node('button','desk-tool-button');button.type='button';button.setAttribute('aria-haspopup','dialog');button.dataset.deskTool=dialog.id;
   if(glyph){const icon=node('span','desk-tool-glyph',glyph);icon.setAttribute('aria-hidden','true');button.append(icon);}
   button.append(document.createTextNode(label));
   button.onclick=()=>dialog.showModal();container.append(button);
   return button;
  }

  const libraryDialog=toolWindow('desk-library','Target library');
  const targetsHeader=panel('plan-title').querySelector('.panel-heading');
  toolButton('Add target',libraryDialog,targetsHeader,'+');
  const planToolbar=document.querySelector('.plan-toolbar');
  planToolbar.append($('rename-plan-form'));
  for(const [id,label,payload,glyph] of [
   ['desk-window','Observing window',document.querySelector('.visibility-panel'),'◷'],
   ['desk-choreographer','Night Choreographer',$('night-choreographer'),'≋'],
   ['desk-wish','WISH',$('wish'),'✧'],
   ['desk-weather','Weather outlook',$('planning-weather'),'☁'],
   ['desk-site','Site & skyline',panel('site-title'),'⌖'],
   ['desk-plans','Manage plans',planToolbar,'≡'],
   ['desk-transfer','Import / export',panel('transfer-title'),'⇄'],
  ]) {
   const button=toolButton(label,toolWindow(id,label,payload),tools,glyph);
   if(id==='desk-plans')button.dataset.guideId='plan.manage';
  }
  const beginWish=node('button','desk-wish-primary','Make a WISH');
  beginWish.type='button';
  beginWish.onclick=()=>document.querySelector('[data-desk-tool="desk-wish"]')?.click();
  pageHeading.append(beginWish);
  const visitInspector=toolWindow('desk-target-inspector','Target inspector',node('div','desk-inspector-content'));
  const scheduleDialog=toolWindow('desk-schedule-editor','Acquisition window editor',node('div','desk-schedule-content'));
  const scheduleButton=toolButton('Edit windows',scheduleDialog,tools,'↔');
  scheduleButton.onclick=()=>{
   scheduleDialog.removeAttribute('data-target-entry');
   for(const row of scheduleDialog.querySelectorAll('[data-whole-entry]'))row.hidden=false;
   scheduleDialog.showModal();
  };
  const timeline=$('target-night-timeline'),timelineDialog=toolWindow('desk-target-timeline','Target trajectory',timeline);
  new MutationObserver(()=>{
   if(timeline.hidden){if(timelineDialog.open)timelineDialog.close();}
   else if(!timelineDialog.open)timelineDialog.showModal();
  }).observe(timeline,{attributes:true,attributeFilter:['hidden']});
  timelineDialog.addEventListener('close',()=>{timeline.hidden=true;});

  function deferDismissal(covered,covering){
   // One close request can dismiss a group of stacked dialogs. Disable native
   // dismissal of the covered layer until the active dialog's close event.
   covering.addEventListener('beforetoggle',event=>{
    if(event.newState==='open'&&covered.open)covered.setAttribute('closedby','none');
   });
   covering.addEventListener('close',()=>{
    if(!covering.open)covered.removeAttribute('closedby');
   });
  }
  deferDismissal(visitInspector,timelineDialog);
  deferDismissal(timelineDialog,$('sky-dome-dialog'));

  document.addEventListener('openseestar:imaging-mode',()=>{
   if(document.body.dataset.task==='plan'){
    if(catalogue.parentElement!==libraryDialog)libraryDialog.append(catalogue);
   }else if(document.body.dataset.task==='explore'&&catalogue.parentElement===libraryDialog){
    for(const dialog of document.querySelectorAll('dialog[id^="desk-"][open]'))dialog.close();
    document.querySelector('.planner-grid').prepend(catalogue);
   }
  });
  routePanels=[[desk,['plan']]];
  const controls=node('details','target-ranking'),summary=node('summary','','Visibility and ranking tools');controls.append(summary);
  const start=catalogue.querySelector('.ranking-workflow'),end=catalogue.querySelector('#catalogue-list');
  if(start&&end){start.before(controls);while(controls.nextSibling&&controls.nextSibling!==end)controls.append(controls.nextSibling);controls.prepend(summary,start);}
  const intro=node('p','task-intro','Find a familiar name, inspect the actual target, then add it to your plan. Selecting a target never moves the telescope.');catalogue.prepend(intro);
  const shortcuts=node('div','task-shortcuts');for(const [name,q]of [['Andromeda','M31'],['Orion','M42'],['Rosette','Rosette']]){const b=node('button','',name);b.type='button';b.onclick=()=>{$('target-search').value=q;$('target-search').dispatchEvent(new Event('input'));$('target-search').focus();};shortcuts.append(b);}catalogue.querySelector('#target-search').after(shortcuts);
  const planLink=node('a','button','Review your plan');planLink.href='/planner#plan';catalogue.append(planLink);
  document.querySelector('.planner-jumps')?.replaceChildren(...[['Explore Sky','#explore'],['Observing window','#visibility-title'],['Observing site','#site-title'],['Import / export','#transfer-title']].map(([name,href])=>{const a=node('a','',name);a.href=href;return a;}));
 }else if(path==='/imaging'){
  const settings=document.querySelector('.imaging-settings');
  const librarySection=node('section','panel recording-library');librarySection.dataset.frame='feature';
  library=node('div');librarySection.append(node('h2','','Image Library'),library);
  document.querySelector('.imaging-results').prepend(librarySection);
  routePanels.push([librarySection,['images']]);
  const inspector=node('details','library-inspector');inspector.id='library-scientific-inspector';inspector.append(node('summary','','Scientific image workspace · FITS inspection'));document.querySelector('.scientific-viewer').before(inspector);
  document.addEventListener('openseestar:inspect-stack',()=>{if(document.body.dataset.task==='images')inspector.open=true;});
  const subnav=node('nav','task-subnav');subnav.setAttribute('aria-label','Capture workspace');
  for(const [label,href]of [['Configure capture','#capture'],['Remote Control','/?view=remote&standalone=1'],['Sessions & images','#images']]){const a=node('a','button',label);a.href=href;if(href==='#capture')a.dataset.guideId='capture.workspace';subnav.append(a);}document.querySelector('.imaging-title').after(subnav);
  const source=node('div','task-source');source.append($('imaging-source').closest('label'),$('imaging-source-note'));subnav.after(source);
  routePanels.push(...[[settings,['capture']],[document.querySelector('.imaging-durable-sessions'),['images']],[document.querySelector('.imaging-preview-panel'),['images']]]);
  const horizon=disclose($('observation-panel'),'Obstruction observations');
  routePanels.push([horizon,['control','images']]);
  // The separate remote panel is populated by the existing imaging module.
  const remote=node('section','panel remote-panel');remote.id='remote-panel';remote.dataset.frame='feature';settings.before(remote);routePanels.push([remote,['control']]);
  const quick=disclose(panel('imaging-session-title'),'Capture run & saved frames');
  routePanels.push([quick,['capture','control']]);
  // Keep the image workspace as the common right-hand viewing instrument.
  for(const element of [document.querySelector('#imaging-form .imaging-pair:has(#imaging-gain)'),document.querySelector('#imaging-form .imaging-pair:has(#imaging-pattern)')]){
   if(element?.querySelector('#imaging-gain')){
    const gain=$('imaging-gain-kind').closest('label');disclose(gain,'Gain & sensor settings');
   }else disclose(element,'Individual exposure count');
  }
  // User can reveal each advanced processing detail independently of overall level.
 }else if(path==='/'){
  const now=node('section','panel observatory-now');now.dataset.frame='feature';now.id='observatory-now';
  now.innerHTML='<p class="eyebrow">YOUR OBSERVATORY</p><h2 id="now-state">Checking current state…</h2><p id="now-source" class="tag">Source not yet available</p><p id="now-detail" class="small"></p><nav class="task-actions" aria-label="What would you like to do?"><a class="button primary-button" href="/planner#explore">Explore targets</a><a class="button" href="/planner#plan">Build a plan</a><a class="button" id="now-controls" href="/?view=remote&amp;standalone=1">Open telescope controls</a><a class="button" href="/imaging#images">Review sessions & images</a></nav>';
  $('connection-banner').after(now);now.after($('environment-standalone'));now.dataset.workspace='observatory';
  const environment=document.querySelector('.eq-environment');if(environment){const brief=node('p','small');brief.id='weather-brief';environment.querySelector('h3').after(brief);const info=node('details','weather-source-details');const location=node('p');location.id='weather-location';info.append(node('summary','','Provider, freshness & location'),location,$('eq-weather-status'));environment.append(info);}
  for(const [selector,label]of [['.eq-capabilities','Detailed capabilities']])disclose(document.querySelector(selector),label);
  disclose(document.querySelector('.preview-panel'),'Illustrated scenario preview · not control telemetry');
  disclose(document.querySelector('.telescope-panel'),'Scenario readings · synthetic fixture');
  disclose(document.querySelector('.next-panel'),'Saved plan summary');
 }
 function route(){
  const view=taskView(),previous=document.body.dataset.task;document.body.dataset.task=view;
  if(view==='images'&&previous!==view&&library)installObservingLibrary(library);
  for(const [element,views]of routePanels)if(element)element.hidden=!views.includes(view);
  if(path==='/imaging'){const results=document.querySelector('.imaging-results'),viewer=document.querySelector('.scientific-viewer');const inspector=$('library-scientific-inspector'),source=document.querySelector('.task-source');if(view==='images'){inspector.append(viewer);results.append(inspector);inspector.hidden=false;$('library-session-tools').prepend(source);}else{results.prepend(viewer);inspector.hidden=true;document.querySelector('.task-subnav').after(source);}}
  if(path==='/planner'||path==='/imaging'){
   const title={explore:'Explore Sky',plan:'Mission Control',capture:'Capture & Control',control:'Telescope controls',images:'Sessions & Images'}[view];
   const h=main.querySelector('h1');if(h)h.textContent=view==='plan'?'Planning Desk':title;
   document.title=title+' · Asterielle';
   if(path==='/imaging'){const heading=document.querySelector('.imaging-title');heading.querySelector('.eyebrow').textContent=view==='images'?'YOUR PRESERVED PHOTONS':'YOUR NEXT PHOTOGRAPH';heading.querySelector('div>p:not(.eyebrow)').textContent=view==='images'?'Browse saved sessions and exposures. Every original stays intact.':'Plan an exposure. Rehearse a session. Keep every original.';}
  }
  main.querySelector('.desk-identity')?.classList.toggle('desk-identity-active',view==='plan');
  for(const a of document.querySelectorAll('.task-subnav a')){a.hidden=a.hash==='#'+view;}
  const hash=location.hash.slice(1),anchor=lastHash!==hash?$(hash):null;
  lastHash=hash;
  if(anchor){const dialog=anchor.closest('.desk-dialog');if(view==='plan'&&dialog&&!dialog.open)dialog.showModal();let p=anchor.parentElement;while(p&&p!==main){if(p.tagName==='DETAILS')p.open=true;p=p.parentElement;}}
  document.dispatchEvent(new Event('openseestar:imaging-mode'));
 }
 document.addEventListener('openseestar:settings',route);window.addEventListener('hashchange',route);route();
}
