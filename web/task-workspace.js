// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Task routing and native disclosure only. Existing forms/state/authority stay put. */
import {installObservingLibrary} from '/observing-library.js';
import {taskView} from '/application-shell.js';
const $=id=>document.getElementById(id),node=(tag,cls,text)=>{const e=document.createElement(tag);if(cls)e.className=cls;if(text)e.textContent=text;return e;};
export function installTaskWorkspace(){
 if(!document.body.classList.contains('app-shell')||document.body.dataset.tasksReady==='true')return;
 document.body.dataset.tasksReady='true';
 const main=$('main'),path=location.pathname,disclosures=[];
 function disclose(element,label,level='intermediate'){
  if(!element)return null;
  const box=node('details','progressive-panel'),summary=node('summary','',label);box.dataset.detailLevel=level;
  element.before(box);box.append(summary,element);disclosures.push(box);return box;
 }
 function panel(id){return document.querySelector(`[aria-labelledby="${id}"]`);}
 let routePanels=[],library;
 if(path==='/planner'){
  const catalogue=document.querySelector('.catalogue-panel'),column=document.querySelector('.plan-column');
  const windowPanel=disclose(document.querySelector('.visibility-panel'),'When and where can I observe?');
  disclose(panel('site-title'),'Observing site & local conditions');
  disclose(panel('transfer-title'),'Import / export plans','advanced');
  routePanels=[[catalogue,['explore']],[column,['plan']],[windowPanel,['plan']],[document.querySelector('.plan-toolbar'),['plan']]];
  const controls=node('details','target-ranking'),summary=node('summary','','Visibility and ranking tools');controls.append(summary);
  const start=catalogue.querySelector('.ranking-workflow'),end=catalogue.querySelector('#catalogue-list');
  if(start&&end){start.before(controls);while(controls.nextSibling&&controls.nextSibling!==end)controls.append(controls.nextSibling);controls.prepend(summary,start);}
  const intro=node('p','task-intro','Find a familiar name, inspect the actual target, then add it to your plan. Selecting a target never moves the telescope.');catalogue.prepend(intro);
  const shortcuts=node('div','task-shortcuts');for(const [name,q]of [['Andromeda','M31'],['Orion','M42'],['Rosette','Rosette']]){const b=node('button','',name);b.type='button';b.onclick=()=>{$('target-search').value=q;$('target-search').dispatchEvent(new Event('input'));$('target-search').focus();};shortcuts.append(b);}catalogue.querySelector('#target-search').after(shortcuts);
  const planLink=node('a','button','Review your plan');planLink.href='/planner#plan';catalogue.append(planLink);
  const explore=node('a','button','Add targets from Explore Sky');explore.href='/planner#explore';panel('plan-title')?.append(explore);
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
  const horizon=disclose($('observation-panel'),'Obstruction observations','advanced');
  routePanels.push([horizon,['control','images']]);
  // The separate remote panel is populated by the existing imaging module.
  const remote=node('section','panel remote-panel');remote.id='remote-panel';remote.dataset.frame='feature';settings.before(remote);routePanels.push([remote,['control']]);
  const quick=disclose(panel('imaging-session-title'),'Capture run & saved frames');
  routePanels.push([quick,['capture','control']]);
  // Keep the image workspace as the common right-hand viewing instrument.
  for(const element of [document.querySelector('#imaging-form .imaging-pair:has(#imaging-gain)'),document.querySelector('#imaging-form .imaging-pair:has(#imaging-pattern)')]){
   if(element?.querySelector('#imaging-gain')){
    const gain=$('imaging-gain-kind').closest('label');disclose(gain,'Gain & sensor settings');
   }else disclose(element,'Individual exposure count','advanced');
  }
  // User can reveal each advanced processing detail independently of overall level.
 }else if(path==='/'){
  const now=node('section','panel observatory-now');now.dataset.frame='feature';now.id='observatory-now';
  now.innerHTML='<p class="eyebrow">YOUR OBSERVATORY</p><h2 id="now-state">Checking current state…</h2><p id="now-source" class="tag">Source not yet available</p><p id="now-detail" class="small"></p><nav class="task-actions" aria-label="What would you like to do?"><a class="button primary-button" href="/planner#explore">Explore targets</a><a class="button" href="/planner#plan">Build a plan</a><a class="button" id="now-controls" href="/?view=remote&amp;standalone=1">Open telescope controls</a><a class="button" href="/imaging#images">Review sessions & images</a></nav>';
  $('connection-banner').after(now);now.after($('environment-standalone'));now.dataset.workspace='observatory';
  const environment=document.querySelector('.eq-environment');if(environment){const brief=node('p','small');brief.id='weather-brief';environment.querySelector('h3').after(brief);const info=node('details','weather-source-details');const location=node('p');location.id='weather-location';info.append(node('summary','','Provider, freshness & location'),location,$('eq-weather-status'));environment.append(info);}
  for(const [selector,label,level]of [['.eq-capabilities','Detailed capabilities','advanced']])disclose(document.querySelector(selector),label,level);
  disclose(document.querySelector('.preview-panel'),'Illustrated scenario preview · not control telemetry');
  disclose(document.querySelector('.telescope-panel'),'Scenario readings · synthetic fixture');
  disclose(document.querySelector('.next-panel'),'Saved plan summary');
 }
 const density=node('a','presentation-link','Presentation: loading…');density.href='/settings#experience-title';document.querySelector('.shell-context-content')?.prepend(density);
 function levels(){
  const level=window.OpenSeestarConfig?.experience_level||'beginner',rank={beginner:0,intermediate:1,advanced:2};
  document.body.dataset.experience=level;density.textContent='Presentation: '+({beginner:'Beginner',intermediate:'Novice',advanced:'Expert'}[level]||'Beginner');
  for(const details of disclosures)details.open=rank[level]>=rank[details.dataset.detailLevel];
 }
 function route(){
  const view=taskView(),previous=document.body.dataset.task;document.body.dataset.task=view;
  if(view==='images'&&previous!==view&&library)installObservingLibrary(library);
  for(const [element,views]of routePanels)if(element)element.hidden=!views.includes(view);
  if(path==='/imaging'){const results=document.querySelector('.imaging-results'),viewer=document.querySelector('.scientific-viewer');const inspector=$('library-scientific-inspector'),source=document.querySelector('.task-source');if(view==='images'){inspector.append(viewer);results.append(inspector);inspector.hidden=false;$('library-session-tools').prepend(source);}else{results.prepend(viewer);inspector.hidden=true;document.querySelector('.task-subnav').after(source);}}
  if(path==='/planner'||path==='/imaging'){
   const title={explore:'Explore Sky',plan:'Plan your night',capture:'Capture & Control',control:'Telescope controls',images:'Sessions & Images'}[view];
   const h=main.querySelector('h1');if(h)h.textContent=title;
   document.title=title+' · Asterielle';
   if(path==='/imaging'){const heading=document.querySelector('.imaging-title');heading.querySelector('.eyebrow').textContent=view==='images'?'YOUR PRESERVED PHOTONS':'YOUR NEXT PHOTOGRAPH';heading.querySelector('div>p:not(.eyebrow)').textContent=view==='images'?'Browse saved sessions and exposures. Every original stays intact.':'Plan an exposure. Rehearse a session. Keep every original.';}
  }
  for(const a of document.querySelectorAll('.task-subnav a')){a.hidden=a.hash==='#'+view;}
  const hash=location.hash.slice(1),anchor=$(hash);
  if(anchor){let p=anchor.parentElement;while(p&&p!==main){if(p.tagName==='DETAILS')p.open=true;p=p.parentElement;}}
  document.dispatchEvent(new Event('openseestar:imaging-mode'));
 }
 document.addEventListener('openseestar:settings',()=>{levels();route();});window.addEventListener('hashchange',route);levels();route();
}
