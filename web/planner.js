// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {siteClock} from '/observing-time.js';
import {returnDestination} from '/observatory-preferences.js';
import {guideState,guidePlan} from '/observatory-preferences.js';
import {formatDuration, visitGoalSeconds, programmePlanItem, observingObjectives, appendVisit, splitVisit, splitVisitGoals, visitSettingsLabel, observeVisitHref, acceptedVisits} from '/planner-model.js';
import {captureHref} from '/planner-model.js';
import {planTargetStyles} from '/celestial-trajectory.js';
import {installSkyAtlas} from '/sky-atlas.js';
import {installPlanNavigation} from '/plan-navigation.js';
import {createVisibility} from '/planner-visibility.js';
import {
  ASSIGNMENTS, STORAGE_KEY, WINDOW_KEY, SELECTION_KEY, withPlanWrite, createStore, exportJSON, importJSON,
  configuredPlanningSite, planningSiteSelection, planningSiteIdentity, planningSiteLabel, mergeImport, newId, newPlanItem, saveWindowIntent, windowIntentKey, scheduleContext, validateLibraryManifest, validateSite, appendTarget, acquisitionTargetId, planWithAcquisitionTargets, missingPreviousCentre, MISSING_PREVIOUS_CENTRE,
} from '/planner-model.js';

import {getProject,projectWrite,reviewProjectVisits} from '/photographic-projects.js';
import {installWish} from '/wish.js';
import {installChoreographer} from '/night-choreographer.js';

const $ = id => document.getElementById(id);
const el = (tag, text, className) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
};
let catalogue = [], store, state, pendingImport = null, editingSiteId = null, shownSiteId;
let importGeneration = 0, searchGeneration = 0, page = 0, total = 0;
let configuredSite=null,discovery=null,personalTools=null;
let virtualSites=null, virtualSite=null, virtualClock=null;
function selectedPlanningSite(){
  const virtual=virtualSite?{...virtualSites[virtualSite],id:'holodeck-'+virtualSite,simulation_site:virtualSite,simulated_at:virtualClock}:null;
  return planningSiteSelection(activePlan(),state.sites,configuredSite,virtual);
}
const planningSite=()=>selectedPlanningSite().site;
const planningIdentity=()=>[selectedPlanningSite().source,planningSiteIdentity(planningSite())];

let siteRead=Promise.resolve();
function refreshConfiguredSite() {
  const next=siteRead.then(async()=>{
    const prior=JSON.stringify(configuredSite);
    try{
      const response=await fetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});
      if(!response.ok)throw Error('Configured site unavailable.');
      configuredSite=configuredPlanningSite((await response.json()).config);
    }catch{configuredSite=null;}
    if(JSON.stringify(configuredSite)!==prior&&visibility)render();
    $('configured-site-state').textContent=configuredSite?
      planningSiteLabel(configuredSite,'configured')+'. Used when the plan has no saved alternative.':
      'Configured site unavailable. Select a saved alternative or check Settings.';
  });
  siteRead=next.catch(()=>{});
  return next;
}
function checkPlanningSite(){
  return selectedPlanningSite().source==='configured'?refreshConfiguredSite():Promise.resolve();
}

function updatePlanningMode(context, redraw=true){
  if(!context)return;
  const prior=virtualSite;
  virtualSites=context.mode==='simulator'?context.simulator_planning_sites:null;
  virtualSite=virtualSites?(virtualSites[prior]?prior:context.simulator_site):null;
  virtualClock=context.simulator_telemetry?.simulated_at??null;
  $('planner-virtual-location').hidden=!virtualSite;
  if(virtualSite){
    $('planner-virtual-site').replaceChildren(...Object.entries(virtualSites).map(([id,value])=>option(id,value.name)));
    $('planner-virtual-site').value=virtualSite;
  }
  if(redraw&&visibility)render();
}
let pictures={decorate(){}};
let observingEvidence=null,evidenceReady=false;
let catalogueStatus='loading';
let atlas, library, visibility, lastSearchKey = '', lastTargets = [], filterNotice = '';
const objectCache = new Map();
const selectedTypes = () => [...document.querySelectorAll('#type-filters input:checked')].map(n => n.value);
async function libraryRequest(path, params) {
  const response = await fetch(`/api/catalogue/v1/${path}?${new URLSearchParams(params)}`, {signal: AbortSignal.timeout(5000)});
  if (!response.ok) throw new Error('Local target library unavailable.');
  return response.json();
}
const isExplore = () => document.body.dataset.task==='explore';
const pageSize = () => isExplore()?8:20;
const activePlan = () => state?.plans.find(p => p.id === state.selected_plan_id);

function message(text, error = false, {atlasFeedback=true} = {}) {
  $('planner-status').textContent = text;
  $('planner-status').className = `banner ${error ? 'warning' : ''}`;
  if (atlasFeedback) atlas?.message(text,error);
  if(externalPending&&loadShared)$('planner-status').append(' ',button('Load latest plan',loadShared));
  const alert=document.activeElement?.closest('.desk-dialog')?.querySelector('.desk-dialog-feedback')||
    [...document.querySelectorAll('.desk-dialog[open] .desk-dialog-feedback')].at(-1);
  if(alert){alert.hidden=!error;alert.textContent=error?text:'';}
}

let externalPending=false,loadShared=null,guardPlan=callback=>callback(),scheduleDirty=false;
document.addEventListener('asterielle:schedule-draft', event => {
  scheduleDirty=event.detail;
  updatePlanState();
});
async function act(change, notice = 'Saved locally in this browser.', guideAction=null, beforeSave=null) {
  const original=store;
  return withPlanWrite(async ()=>{
  try {
    if(externalPending||store!==original)throw new Error('The plan changed in another window. Close this tool and choose Load latest plan before saving.');
    const next = structuredClone(state);
    change(next);
    for(const p of next.plans)if(p.schedule)p.schedule.blocks=p.schedule.blocks.filter(b=>p.items.some(i=>i.id===b.entry_id));
    if(beforeSave){
      store.prepare(next);
      if(localStorage.getItem(STORAGE_KEY)!==(original.original()??null))
        throw Error('Planner changed in another tab. Reload before editing.');
      await beforeSave(next);
      if(externalPending||store!==original)throw Error('The browser plan changed while saving. Review the current plan before retrying.');
    }
    state = store.save(next);
    render(); message(notice);
    if(guideAction)document.dispatchEvent(new CustomEvent('openseestar:workflow-action',{detail:{action:guideAction}}));
    return true;
  } catch (error) {
    message(`Not saved: ${error.message}`, true);
    return false;
  }
  });
}

function option(value, label) { const node = el('option', label); node.value = value; return node; }
function button(label, action, disabled = false) {
  const node = el('button', label); node.type = 'button'; node.disabled = disabled;
  node.addEventListener('click', action); return node;
}

let guideTarget=null;
const publishGuide=guideState('planner',()=>({ready:!!store,plan:guidePlan(activePlan()),plans:state?.plans.map(p=>({id:p.id,name:p.name}))||[],selectedTarget:guideTarget,writable:!!store?.writable,windowMinutes:visibility?.windowMinutes()??null}));
document.addEventListener('openseestar:target-reviewed',e=>{guideTarget=e.detail;publishGuide();});
async function renderCatalogue() {
  const explore=isExplore();
  const params = {q: $('target-search').value, types: selectedTypes().join(','), page: String(page), page_size: String(pageSize())};
  $('type-count').textContent = selectedTypes().length ? `(${selectedTypes().length})` : '';
  if ($('favourites-only').checked) params.ids = state.favourites.join(',');
  const key = JSON.stringify([explore,explore?atlas?.key():null,params,explore?state.favourites:null]), generation = ++searchGeneration;
  try {
    if (key !== lastSearchKey) {
      catalogueStatus='loading';visibility?.controls();
      $('catalogue-count').textContent = 'Searching…';
      if(explore&&atlas)atlas.render([],0,'Searching local library…');
      else $('catalogue-list').replaceChildren(el('p', 'Searching local library…', 'empty-state'));
      const result = explore&&atlas ? await atlas.fetchResults(params,library,state.favourites) : await libraryRequest('search', params);
      if (generation !== searchGeneration) return;
      lastTargets = result.targets; total = result.total; filterNotice = result.filterNotice || ''; lastSearchKey = key;
      for (const target of lastTargets) objectCache.set(target.id, target);
    }
    catalogueStatus='ready';
    drawTargets(lastTargets);
    $('catalogue-count').textContent = `${total.toLocaleString()} / ${library.total.toLocaleString()}`;
    $('page-status').textContent = total ? `${page + 1} / ${Math.ceil(total / pageSize())}` : 'No results';
    $('previous-page').disabled = page === 0;
    $('next-page').disabled = (page + 1) * pageSize() >= total;
  } catch (error) {
    if (generation !== searchGeneration) return;
    catalogueStatus='unavailable';visibility?.controls();
    if(explore&&atlas)atlas.render([],0,error.message+' Change search to retry.');
    else $('catalogue-list').replaceChildren(el('p', error.message + ' Change search to retry.', 'warning'));
    $('catalogue-count').textContent = 'Unavailable';
  }
}

function drawTargets(targets) {
  discovery?.refresh();
  const focusId = document.activeElement?.id;
  const shown = visibility ? visibility.order(targets) : targets;
  if(isExplore()&&atlas){atlas.render(shown,total,targets.length&&!shown.length?'Catalogue matches found. None on this page pass the active visibility filters.':filterNotice);return;}
  $('catalogue-list').replaceChildren(...shown.map(t => {
    const card = el('article', undefined, 'target-card'); card.dataset.targetId = t.id;
    const content = el('div',undefined,'target-info'); content.append(el('h3', t.name), el('p', t.identifiers.slice(0, 2).join(' · '), 'small muted'),
      el('p', library.types.find(type => type.id === t.type)?.label ?? 'Unknown', 'object-type'),
      el('p', Number.isFinite(t.ra_hours) && Number.isFinite(t.dec_degrees) ? `RA ${t.ra_hours.toFixed(5)} h · Dec ${t.dec_degrees.toFixed(5)}° · J2000` : 'Coordinates unavailable', 'coordinates'));
    const details = el('details'), summary = el('summary', 'Identifiers & provenance');
    details.append(summary, el('p', [...t.identifiers, ...t.aliases].join(' · '), 'small muted'),
      el('p', t.provenance.map(p => `${p.dataset}: ${p.source_id} · ${p.licence} · ${p.version}`).join('; '), 'small muted'));
    if (t.dimensions?.major_arcmin) details.append(el('p', `Angular size: ${t.dimensions.major_arcmin}′${t.dimensions.minor_arcmin ? ` × ${t.dimensions.minor_arcmin}′` : ' (minor axis unavailable)'}`, 'small muted'));
    details.insertBefore(content.querySelector('.coordinates'),summary.nextSibling);
    content.append(details);
    const calculated = visibility?.summary(t);
    const actions = el('div', undefined, 'target-actions');
    const fav = button(state.favourites.includes(t.id) ? '★' : '☆', () => act(s => {
      s.favourites = s.favourites.includes(t.id) ? s.favourites.filter(id => id !== t.id) : [...s.favourites, t.id];
    }), !store.writable);
    fav.className = 'favourite'; fav.setAttribute('aria-label', `Favourite ${t.name}`);
    fav.id = `favourite-${t.id}`;
    fav.setAttribute('aria-pressed', String(state.favourites.includes(t.id)));
    const add = button(state.plans.length?'Add to plan':'Add to first plan', () => act(s => appendTarget(s,t,catalogue), `${t.identifiers[0]} added. Saved locally.`), !store.writable || state.plans.length>0&&!activePlan());
    add.setAttribute('aria-label', `Add ${t.name} to plan`);
    add.id = `add-${t.id}`;add.dataset.guideId='target.add';add.dataset.guideTarget=t.id;
    const imaging=el('a','Plan exposure','button');imaging.href='/imaging?target='+encodeURIComponent(t.id)+'#capture';imaging.setAttribute('aria-label',`Plan exposure for ${t.name}`);
    if(t.frame==='J2000'){
      for(const [label,intent] of [['GoTo','goto'],['Image Now','image']]){
        const observe=el('a',label,'button');observe.href='/observe?target='+encodeURIComponent(t.id)+'&intent='+intent;
        observe.setAttribute('aria-label',`${label} · ${t.name}`);actions.append(observe);
      }
    }
    actions.append(fav, add, imaging); card.append(content, actions);if(calculated)card.append(calculated); return card;
  }));
  pictures.decorate();
  if (targets.length && !shown.length) $('catalogue-list').append(el('p', 'No qualifying opportunities on this page. Other catalogue pages have not been calculated.', 'empty-state'));
  if (!targets.length) $('catalogue-list').append(el('p', 'No matching targets in this bundled library. Coverage is incomplete.', 'empty-state'));
  if (focusId && $(focusId)) $(focusId).focus({preventScroll: true});
}

function siteFields(site) {
  editingSiteId = site?.id ?? null;
  $('site-name').value = site?.name ?? '';
  $('site-latitude').value = site?.latitude ?? '';
  $('site-longitude').value = site?.longitude ?? '';
  $('site-timezone').value = site?.timezone ?? 'UTC';
  $('site-elevation').value = site?.elevation_m ?? '';
  $('save-site').textContent = site ? 'Save site changes' : 'Save new site';
}

function visitReadback(value){
 if(!value)return '';
 const status={imaging:'Acquiring',stopping:'Stopping',completed:'Session complete',stopped:'Interrupted',incomplete:'Interrupted',failed:'Session failed'}[value.outcome];
 return [status,formatDuration(value.seconds)+' accepted',value.frames+' frames'].filter(Boolean).join(' · ');
}

let projectLinks={}, projectLinkKey='', projectRead=0;
function updateProjectBadges(plan) {
  for(const badge of $('plan-items').querySelectorAll('[data-project-visit]')){
    const item=plan?.items.find(i=>i.id===badge.dataset.projectVisit);
    const link=item&&projectLinks[item.id];
    badge.replaceChildren();
    badge.hidden=!link;
    if(!link)continue;
    const target=objectCache.get(acquisitionTargetId(item));
    const matches=target&&acquisitionTargetId(item)===link.field[0]&&
      item.capture?.filter===link.filter&&item.capture?.seconds===link.seconds;
    const url='/framing?'+new URLSearchParams({field:link.field[0],project:link.project,from:'plan',returnPlan:plan.id,returnVisit:item.id});
    const anchor=el('a',link.name);anchor.href=url;
    badge.append(anchor,link.confirmed&&matches?' · Goals v'+link.version:' · Project link needs review');
    if(link.split_pending&&matches)badge.append(' ',button('Review split links',async()=>{
      const lineage=JSON.stringify(link.split_parent);
      const visits=plan.items.filter(visit=>JSON.stringify(projectLinks[visit.id]?.split_parent)===lineage);
      if(!confirm('Link '+visits.length+' saved visits to '+link.name+' and keep their existing settings?'))return;
      try{
        if(activePlan()?.id!==plan.id||localStorage.getItem(STORAGE_KEY)!==(store.original()??null))
          throw Error('The plan has changed. Review the latest saved visits.');
        await projectWrite('split',{plan:plan.id,entry:item.id,revision:item.visit_revision??null,visits});
        await refreshProjectLinks(true);
      }catch(error){message(error.message,true);}
    }));
  }
}

async function refreshProjectLinks(force=false) {
  const plan=activePlan();
  if(!plan?.items.length){projectLinks={};projectLinkKey='';return;}
  const items=plan.items.filter(item=>item.target_id.startsWith('FIELD:')).map(item=>({id:item.id,revision:item.visit_revision??null}));
  if(!items.length){projectLinks={};projectLinkKey='';return;}
  const key=JSON.stringify([plan.id,items]);
  if(!force&&key===projectLinkKey)return;
  const request=++projectRead;
  projectLinkKey=key;
  try{
    const result=await projectWrite('links',{plan:plan.id,items});
    if(request!==projectRead||activePlan()?.id!==plan.id)return;
    projectLinks=result;updateProjectBadges(activePlan());
  }catch{if(request===projectRead)projectLinkKey='';}
}

function renderItems(plan) {
  $('plan-total').textContent = plan ? `${formatDuration(plan.items.reduce((n, item) => n + visitGoalSeconds(item), 0))} integration planned` : 'NO PLAN';
  const windowMinutes=visibility?.windowMinutes(),totalMinutes=plan?.items.reduce((n,i)=>n+i.duration_minutes,0);
  if(Number.isFinite(windowMinutes)&&totalMinutes>windowMinutes)$('plan-total').textContent+=` · exceeds ${formatDuration(windowMinutes*60)} window in requested time and reservations (advisory)`;
  $('plan-empty').hidden = !!plan?.items.length;
  const expanded=new Set([...$('plan-items').querySelectorAll('details[open]')].map(node=>node.dataset.objectiveDetails));
  const objectives=observingObjectives(plan);
  const style=planTargetStyles(objectives.map(group=>group.id));
  const credit=acceptedVisits(plan,observingEvidence,id=>objectCache.get(id));
  const inspector=$('desk-target-inspector');
  const locked=!store.writable||externalPending;
  const editStructure=(change,notice)=>guardPlan(()=>act(next=>{
    if(next.selected_plan_id!==plan.id)throw Error('The selected plan changed. Reopen the objective.');
    change(next.plans.find(candidate=>candidate.id===plan.id));
  },notice));
  const mosaicState=new Map([...$('plan-items').querySelectorAll('details[data-mosaic-group]')]
    .map(group=>[group.dataset.mosaicGroup,group.open]));
  const mosaicGroups=new Map(), rows=[];
  for(const objective of objectives){
   const {visits}=objective,representative=visits[0];
   const target=objectCache.get(objective.targetId)??{name:objective.targetId,identifiers:[objective.targetId]};
   const row=el('li',undefined,'plan-item');
   row.dataset.itemId=representative.id;
   row.dataset.objective=objective.id;
   row.classList.toggle('trajectory-selected',visits.some(item=>item.id===$('whole-night-overview').dataset.selectedEntry));
   row.style.setProperty('--target-color',style(objective.id).color);
   const art=el('div',undefined,'desk-target-art');
   if(!target.mosaic_root)pictures.thumbnail?.(target.picture_target_id?{...target,id:target.picture_target_id}:target,art);
   const facts=el('div',undefined,'desk-target-facts');
   const entries=el('ul',undefined,'objective-visits');
   const history=visits.map(item=>credit.get(item.id)).filter(Boolean);
   const actual=history.length?formatDuration(history.reduce((sum,item)=>sum+item.seconds,0))+' accepted · Holodeck':'Accepted integration unassigned or unavailable';
   const composition=target.mosaic_root?'Mosaic panel '+target.panel_number+' of '+target.panel_count:target.composition_revision?`Saved composition · R${target.composition_revision}`:objective.id.startsWith('previous:')?'Historical catalogue centre':target.framing_for?'Personal framing':objective.targetId.startsWith('CUSTOM:')?'Personal target':'Catalogue centre';
   const factsText=el('p',composition+' · '+formatDuration(objective.requested)+' requested','card-goal');
   const total=el('p',formatDuration(objective.allocated)+' saved wall time','card-allocation');
   total.dataset.objectiveAllocation=objective.id;
   if(target.composition_revision){
     const frame=el('a','Open saved framing');
     frame.href='/framing?'+new URLSearchParams({field:target.id,from:'plan',returnPlan:plan.id});
     facts.append(frame);
   }
   const selected=()=>visits.find(item=>item.id===$('whole-night-overview').dataset.selectedEntry)||representative;
   let inspect;
   for(const [number,item] of visits.entries()){
    const historicalMissing=missingPreviousCentre(catalogue,item);
    const index=plan.items.indexOf(item);
    const showInspector=()=>{
      const content=inspector?.querySelector('.desk-inspector-content');
      if(!content)return;
      inspector.dataset.entryId=item.id;
      $('desk-target-inspector-title').textContent=target.name+' · Visit '+(number+1);
      const controls = el('div', undefined, 'item-controls');
      const move = delta => act(s => {
        const items = s.plans.find(p => p.id === plan.id).items;
        [items[index], items[index + delta]] = [items[index + delta], items[index]];
      });
      const up = button('↑', () => move(-1), !store.writable || index === 0); up.setAttribute('aria-label', `Move ${target.name} up`);
      const down = button('↓', () => move(1), !store.writable || index === plan.items.length - 1); down.setAttribute('aria-label', `Move ${target.name} down`);
      up.id = `up-${item.id}`; down.id = `down-${item.id}`;
      const remove = button('Remove visit', () => {
        if(!window.confirm(`Remove visit ${number+1} and its window? This removes ${formatDuration(visitGoalSeconds(item))} from the plan goal. Acquired data is retained.`))return;
        inspector.close();
        editStructure(p=>{p.items=p.items.filter(i=>i.id!==item.id);},'Visit removed and plan saved.');
      },locked);
      remove.id = `remove-${item.id}`;
      const capture=el('a','Configure Capture','button');capture.href=captureHref(plan,item);capture.dataset.guideId='plan.capture';capture.dataset.guideEntry=item.id;capture.setAttribute('aria-label',`Configure Capture for ${target.name}`);const timeline=button('Night timeline',()=>{
          const currentVisit=()=>activePlan()?.id===plan.id?activePlan().items.find(i=>i.id===item.id):null;
          const getTarget=()=>{const visit=currentVisit();return visit?objectCache.get(acquisitionTargetId(visit)):null;};
          const field=getTarget();
          if(!field)return;
          visibility.openTimeline(field,visitGoalSeconds(item)/60,()=>{
            const visit=currentVisit();return visit?visitGoalSeconds(visit)/60:null;
          },null,{id:item.id,label:`Visit ${number+1} · ${composition}`,getTarget,
            onReturn:()=>{
              if(inspector.open&&inspector.dataset.entryId===item.id&&currentVisit()){
                inspector.querySelector('[data-visit-timeline]')?.focus({preventScroll:true});
              }
            }});
        },!objectCache.has(acquisitionTargetId(item)));
      timeline.dataset.visitTimeline='';
      const observe=el('a','Observe visit in Holodeck','button');
      observe.href=observeVisitHref(plan,item);
      controls.append(timeline,capture);
      if(virtualSite&&!historicalMissing)controls.append(observe);
      controls.append(up,down,remove);
      const update = change => act(s => {
        const visit=s.plans.find(p => p.id === plan.id).items.find(i => i.id === item.id);
        if(visit.wall_budget && !Object.hasOwn(visit,'integration_goal_seconds') && visitGoalSeconds(visit)>0)
          visit.integration_goal_seconds=visitGoalSeconds(visit);
        change(visit);
      });
      const fields = el('div', undefined, 'item-fields');
      const duration = el('input'); duration.type = 'number'; duration.min = '1'; duration.max = '720'; duration.step = '1';
      duration.dataset.guideId='plan.goal';duration.dataset.guideEntry=item.id;duration.value = item.duration_minutes; duration.id = `duration-${item.id}`; duration.disabled = !store.writable;
      duration.addEventListener('change', async () => {if(await update(i => { i.duration_minutes = duration.valueAsNumber; }))document.dispatchEvent(new CustomEvent('openseestar:workflow-action',{detail:{action:'goal-saved',entryId:item.id}}));});
      const durationWrap = el('div'), durationLabel = el('label', item.wall_budget?'Programme wall time · minutes':'Target integration · minutes'); durationLabel.htmlFor = duration.id; durationWrap.append(durationLabel, duration);
      const assignment = el('select'); assignment.id = `assignment-${item.id}`; assignment.disabled = !store.writable;
      assignment.append(option('', 'Unassigned · plan intent only'));
      for (const [deviceRef, profile] of Object.entries(ASSIGNMENTS)) {
        for (const [cameraRef, label] of Object.entries(profile.cameras)) assignment.append(option(`${deviceRef}/${cameraRef}`, `${profile.label} / ${label}`));
      }
      assignment.value = item.assignment ? `${item.assignment.device_ref}/${item.assignment.camera_ref}` : '';
      assignment.addEventListener('change', () => update(i => {
        const [device_ref, camera_ref] = assignment.value.split('/'); i.assignment = device_ref ? {device_ref, camera_ref} : null;
      }));
      const assignmentWrap = el('div'), assignmentLabel = el('label', 'Simulated device / camera'); assignmentLabel.htmlFor = assignment.id; assignmentWrap.append(assignmentLabel, assignment);
      fields.append(durationWrap, assignmentWrap);
      if(item.wall_budget)durationWrap.append(el('small',formatDuration(visitGoalSeconds(item))+' reviewed integration goal'));
      const captureField=(label,key,choices)=>{
        const wrap=el('label',label),select=el('select');
        select.append(option('','Choose at capture'),...choices.map(([value,name])=>option(value,name)));
        select.value=item.capture?.[key]??'';
        select.disabled=locked;
        select.onchange=()=>update(i=>{
          const recipe={filter:null,seconds:null,...i.capture,[key]:select.value===''?null:key==='seconds'?Number(select.value):select.value};
          if(recipe.filter||recipe.seconds)i.capture=recipe;else delete i.capture;
        });
        wrap.append(select);return wrap;
      };
      fields.append(captureField('Planned filter','filter',[['ircut','IR/CUT'],['lp','LP']]),
        captureField('Planned exposure','seconds',[10,20,30,60].map(value=>[value,value+' s'])));
      const actions=el('div',undefined,'item-controls');
      const panel=el('div',undefined,'visit-split');
      panel.hidden=true;
      const share=el('input');share.type='number';share.min='1';share.max=String(item.duration_minutes-1);
      share.value=String(Math.floor(item.duration_minutes/2));share.required=true;
      const label=el('label',item.wall_budget?'First visit wall reservation (minutes)':'Split requested integration at (minutes)');label.append(share);
      const preview=el('div');preview.setAttribute('role','status');
      const split=button('Split acquisition visit',()=>{
        panel.hidden=false;split.hidden=true;share.focus();share.select();
      },locked||item.duration_minutes<2||credit.has(item.id)||(virtualSite&&!evidenceReady));
      const splitStatus=el('div',undefined,'warning');
      splitStatus.setAttribute('role','alert');
      const commitSplit=async(first)=>{
        if(!inspector.open||!panel.isConnected||panel.hidden)throw Error('Split cancelled.');
        let response,result;
        try{
          const settings=await fetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});
          const token=(await settings.json()).csrf_token;
          if(!settings.ok||!token)throw Error('Sign-in unavailable.');
          response=await fetch('/api/observe/v1/split-visit',{
            method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},
            signal:AbortSignal.timeout(8000),
            body:JSON.stringify({plan:plan.id,entry:item.id,revision:item.visit_revision??null,
              total:item.duration_minutes,first}),
          });
          result=await response.json();
        }catch{
          throw Error('Could not verify the split result. Retry the same split to recover it if committed.');
        }
        if(!response.ok)throw Error(result?.error||'Split unavailable. Retry to verify the visit.');
        if(result?.total!==item.duration_minutes||result.first!==first||
          !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(result.revision))
          throw Error('Could not verify the split result. Retry the same split to recover it if committed.');
        return result.revision;
      };
      const confirmSplit=button('Confirm split and save',()=>{
        if(!share.reportValidity())return;
        const first=share.valueAsNumber;
        guardPlan(async()=>{
          share.disabled=confirmSplit.disabled=true;
          splitStatus.textContent='Checking visit history…';
          let current,added,committed=false;
          const saved=await act(next=>{
            const currentPlan=next.plans.find(candidate=>candidate.id===plan.id);
            current=currentPlan?.items.find(visit=>visit.id===item.id);
            if(next.selected_plan_id!==plan.id||JSON.stringify(current)!==JSON.stringify(item))
              throw Error('This visit changed. Reopen it before splitting.');
            added=splitVisit(currentPlan,item.id,first);
            current.visit_revision=added.id; // Preflight the workspace size with a UUID.
          },'Visit split. Total request unchanged. Allocate the new visit or use SMART Optimize.',null,async()=>{
            const revision=await commitSplit(first);
            current.visit_revision=added.id=revision;
            committed=true;
          });
          if(saved)inspector.close();
          else{
            share.disabled=confirmSplit.disabled=false;
            splitStatus.textContent=$('planner-status').textContent+(committed?
              ' The split was recorded. Reopen the original visit and confirm the same split to recover it.':'');
          }
        });
      });
      const showSplit=()=>{
        const first=share.valueAsNumber,minutes=n=>n+(n===1?' minute':' minutes');
        confirmSplit.disabled=!share.validity.valid;
        if(confirmSplit.disabled){
          preview.textContent='Enter a whole number from 1 to '+share.max+'.';
          return;
        }
        try {
          const [a,b]=splitVisitGoals(item,first);
          const wall=(length)=>item.wall_budget?' · '+minutes(length)+' wall':'';
          preview.replaceChildren(el('div','Existing visit: '+formatDuration(a)+' goal'+wall(first)),
            el('div','New visit: '+formatDuration(b)+' goal'+wall(item.duration_minutes-first)),
            el('strong','Total requested integration: '+formatDuration(a+b)));
        }catch(error){
          confirmSplit.disabled=true;
          preview.textContent=error.message;
        }
      };
      share.oninput=showSplit;showSplit();
      panel.append(label,preview,el('p','The existing window stays unchanged. The new visit starts unscheduled.'),
        splitStatus,confirmSplit,button('Cancel',()=>{splitStatus.textContent='';panel.hidden=true;split.hidden=false;split.focus();}));
      actions.append(split,panel);
      if(virtualSite&&!evidenceReady)actions.append(el('small','Waiting for the Holodeck history check before splitting.'));

      const notesWrap = el('div', undefined, 'item-notes'), notes = el('textarea'); notes.id = `notes-${item.id}`; notes.maxLength = 2000; notes.value = item.notes; notes.disabled = !store.writable;
      notes.addEventListener('change', () => update(i => { i.notes = notes.value; }));
      const notesLabel = el('label', 'Notes'); notesLabel.htmlFor = notes.id; notesWrap.append(notesLabel, notes);
      const select=button('Edit acquisition window',()=>{inspector.close();visibility.selectEntry(item.id);});
      const plannedTarget=objectCache.get(acquisitionTargetId(item));
      const geometry=plannedTarget&&visibility?.summary(plannedTarget,visitGoalSeconds(item)/60);
      content.replaceChildren(controls,select,fields,notesWrap,actions);
      if(historicalMissing)content.append(el('p',MISSING_PREVIOUS_CENTRE,'warning'));
      if(geometry)content.append(geometry);
      if(!inspector.open)inspector.showModal();
    };
    if(inspector?.open&&inspector.dataset.entryId===item.id&&!inspector.querySelector('.visit-split:not([hidden])'))showInspector();
    const choice=button(visits.length===1?'Edit visit':`Visit ${number+1}`,()=>{visibility?.focusTarget(item.id);showInspector();});
    choice.dataset.openVisit=item.id;
    choice.dataset.guideId='plan.inspect';choice.dataset.guideEntry=item.id;
    choice.setAttribute('aria-label',`Inspect ${target.name}, visit ${number+1}`);
    const visitRow=el('li',undefined,'objective-visit');visitRow.dataset.visitId=item.id;
    const savedWindow=plan.schedule?.blocks.find(block=>block.entry_id===item.id);
    const local=siteClock(plan.schedule?.context.site?.timezone||'UTC', {hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
    const allocation=el('span',savedWindow?`${local.format(Date.parse(savedWindow.start_utc))}–${local.format(Date.parse(savedWindow.end_utc))} · Allocated`:'Unscheduled','card-allocation');
    allocation.dataset.cardAllocation=item.id;
    const allocate=button('Allocate',()=>visibility.selectEntry(item.id));
    allocate.className='visit-allocate';allocate.hidden=!!savedWindow;
    allocate.setAttribute('aria-label',`Allocate ${target.name}, visit ${number+1}`);
    const measured=credit.get(item.id);
    visitRow.append(choice,el('small',formatDuration(visitGoalSeconds(item))+' goal · '+(item.wall_budget?formatDuration(item.duration_minutes*60)+' reserved wall · ':'')+visitSettingsLabel(item)),allocation,allocate);
    const measuredText=el('small',visitReadback(measured));
    measuredText.dataset.visitAccepted='';measuredText.hidden=!measured;visitRow.append(measuredText);
    const warning=el('small',historicalMissing?MISSING_PREVIOUS_CENTRE:'','card-warning');warning.hidden=!historicalMissing;
    if(historicalMissing)warning.dataset.missingCentre='';
    const projectBadge=el('small');projectBadge.dataset.projectVisit=item.id;projectBadge.hidden=true;
    visitRow.append(warning,projectBadge);entries.append(visitRow);
    if(selected().id===item.id)inspect=()=>choice.click();
   }
   const heading=button(target.mosaic_root?'Panel '+target.panel_number:target.name,()=>inspect?.());heading.className='desk-target-name';
   if(target.mosaic_root)heading.setAttribute('aria-label',target.name);
   heading.setAttribute('aria-haspopup','dialog');
   const opportunity=el('p','','card-opportunity');opportunity.dataset.objectiveOpportunity=objective.id;
   const warning=el('p','','card-warning');warning.dataset.objectiveWarning=objective.id;warning.hidden=true;
   const tools=el('div',undefined,'objective-actions');
   tools.append(button('Add 30-minute visit',()=>editStructure(p=>{
      const source=p.items.find(item=>item.id===selected().id);
      appendVisit(p,source,30);
    },'Added an unscheduled 30-minute visit. Edit its goal and settings on the objective card.'),locked),
    button('Remove objective',()=>{
      if(!window.confirm(`Remove ${target.name} and its ${visits.length} visits from this plan? Acquired data is retained.`))return;
      editStructure(p=>{
       const current=observingObjectives(p).find(group=>group.id===objective.id);
       if(JSON.stringify(current?.visits)!==JSON.stringify(visits))throw Error('This objective changed. Review it again before removing it.');
       const ids=new Set(visits.map(visit=>visit.id));p.items=p.items.filter(item=>!ids.has(item.id));
      },'Objective and its windows removed. Plan saved.');
    },locked));
   const list=el('details',undefined,'objective-details');
   list.dataset.objectiveDetails=objective.id;
   list.open=expanded.has(objective.id);
   const summary=el('summary',visits.length===1?'1 acquisition visit':visits.length+' acquisition visits');
   const pending=el('span',undefined,'visit-pending');
   summary.append(pending);
   const hint=el('small','Allocate manually or try SMART Optimize.','visit-hint');
   const count=visits.filter(item=>!plan.schedule?.blocks.some(block=>block.entry_id===item.id)).length;
   pending.textContent=count?' · '+count+' unscheduled':'';
   hint.hidden=!count;
   list.append(summary,hint,entries,tools);
   facts.append(heading,factsText,total,el('p',actual,'objective-actual'),opportunity,warning,list);
   row.append(art,facts);
   if(!target.mosaic_root){rows.push(row);continue;}
   let group=mosaicGroups.get(target.mosaic_root);
   if(!group){
     const card=el('li',undefined,'mosaic-plan-card');
     const details=el('details'), header=el('summary'), info=el('p',undefined,'card-goal');
     const children=el('ul',undefined,'plan-items mosaic-plan-panels');
     details.dataset.mosaicGroup=target.mosaic_root;
     details.open=mosaicState.get(target.mosaic_root)??true;
     const link=el('a','Open saved mosaic');
     link.href='/framing?'+new URLSearchParams({field:target.mosaic_root,from:'plan',returnPlan:plan.id});
     details.append(header,info,link,children);card.append(details);
     group={card,header,info,children,requested:0,allocated:0,visits:0,count:0};
     mosaicGroups.set(target.mosaic_root,group);rows.push(card);
   }
   group.count++;group.requested+=objective.requested;group.allocated+=objective.allocated;group.visits+=visits.length;
   group.header.textContent=target.mosaic_name+' · Mosaic R'+target.composition_revision;
   group.info.textContent=group.count+' / '+target.panel_count+' panels · '+group.visits+' visits · '+
      formatDuration(group.requested)+' requested total · '+formatDuration(group.allocated)+' saved wall time';
   group.children.append(row);
  }
  $('plan-items').replaceChildren(...rows);publishGuide();
  updateProjectBadges(plan);
  void refreshProjectLinks();
}

function updatePlanState(){
  const label=!store?.writable?'Read only':externalPending?'Changed in another window':scheduleDirty?'Unsaved schedule':'Saved locally';
  const badge=$('plan-save-state');
  if(badge&&badge.textContent!==label){badge.textContent=label;badge.dataset.dirty=String(scheduleDirty||externalPending);}
  atlas?.planState(activePlan(),label,scheduleDirty||externalPending);
}
function render() {
  updatePlanState();
  const focusId = document.activeElement?.id;
  const plan = activePlan();
  const localSite=state.sites.find(site=>site.id===plan?.site_id);
  const selectedSite=planningSite();
  window.OpenSeestarPlannerSite={site:selectedSite?{name:selectedSite.name,timezone:selectedSite.timezone}:null,source:virtualSite?'Holodeck planning site':localSite?'Browser-local plan site':'Configured default'};
  document.dispatchEvent(new Event('openseestar:planner-site'));
  $('plan-select').replaceChildren(...state.plans.map(p => option(p.id, p.name)));
  if (!plan) $('plan-select').append(option('', 'Create a plan to begin'));
  $('plan-select').value = plan?.id ?? '';
  $('plan-name').value = plan?.name ?? '';
  $('site-select').replaceChildren(option('', configuredSite ? planningSiteLabel(configuredSite,'configured') : 'Configured default unavailable'), ...state.sites.map(s => option(s.id, planningSiteLabel(s,'alternative'))));
  $('site-select').value = plan?.site_id ?? '';
  if (shownSiteId !== (plan?.site_id ?? null)) { siteFields(state.sites.find(s => s.id === plan?.site_id)); shownSiteId = plan?.site_id ?? null; }
  renderCatalogue(); renderItems(plan);visibility?.controls();
  const missing=[...new Set((plan?.items??[]).flatMap(item=>missingPreviousCentre(catalogue,item)?[item.target_id]:[item.target_id,acquisitionTargetId(item)]))].filter(id=>!objectCache.has(id));
  for(let offset=0;offset<missing.length;offset+=100){
    libraryRequest('objects',{ids:missing.slice(offset,offset+100).join(',')}).then(result=>{
      result.targets.forEach(t=>objectCache.set(t.id,t));
      if(activePlan()?.id===plan.id&&!$('plan-items').contains(document.activeElement)){visibility?.controls();renderItems(activePlan());}
    }).catch(()=>{});
  }
  for (const form of ['new-plan-form', 'site-form', 'rename-plan-form']) {
    $(form).querySelectorAll('input,button').forEach(node => { node.disabled = !store.writable || (form !== 'new-plan-form' && !plan); });
  }
  $('plan-select').disabled = !store.writable;
  $('site-select').disabled = !store.writable || !plan;
  $('copy-configured-site').disabled = !configuredSite || !store.writable || !plan;
  $('apply-import').disabled = !store.writable;
  $('recover-storage').hidden = store.writable || !store.original();
  if (focusId) {
    const restored = $(focusId);
    (restored && !restored.disabled ? restored : $('plan-title')).focus({preventScroll: true});
  }
}

function download(text, filename) {
  const url = URL.createObjectURL(new Blob([text], {type: 'application/json'}));
  const anchor = el('a'); anchor.href = url; anchor.download = filename; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function start() {
  try {
    const response = await fetch('/api/catalogue/v1/manifest', {signal: AbortSignal.timeout(4000)});
    if (!response.ok) throw new Error('Bundled catalogue unavailable.');
    library = await response.json();
    catalogue = validateLibraryManifest(library);
    for (const type of library.types) {
      const label = el('label', undefined, 'check-label'), input = el('input');
      input.type = 'checkbox'; input.value = type.id;
      input.addEventListener('change', () => { page = 0; renderCatalogue(); });
      label.append(input, document.createTextNode(`${type.label} (${type.count.toLocaleString()})`));
      $('type-filters').append(label);
    }
    let storage;
    try { storage = localStorage; } catch { storage = {getItem() { throw new Error('Browser storage denied'); }}; }
    store = createStore(storage, catalogue); state = store.state;
    if (!state.plans.length && store.writable) {
      const plan = {id: newId(), name: 'My first night', site_id: null, items: []};
      state.plans.push(plan); state.selected_plan_id = plan.id;
      try { state = await withPlanWrite(()=>store.save(state)); } catch { store=createStore(storage,catalogue);state=store.state; }
    }
    await refreshConfiguredSite();
    $('copy-configured-site').addEventListener('click',()=>guardPlan(async()=>{
      await refreshConfiguredSite();
      if(!configuredSite){message('Configured site unavailable. Check Settings.',true);return;}
      return act(s=>{
        const site=structuredClone(configuredSite), collision=s.sites.find(old=>old.id===site.id);
        if(collision&&!['name','latitude','longitude','timezone','elevation_m'].every(k=>collision[k]===site[k]))site.id=newId();
        if(!s.sites.some(old=>old.id===site.id))s.sites.push(site);
        s.plans.find(p=>p.id===s.selected_plan_id).site_id=site.id;
      },'Configured site copied as a saved alternative. Existing browser sites retained.');
    }));
    const initialQuery=new URLSearchParams(location.search).get('q');if(initialQuery&&initialQuery.length<=100)$('target-search').value=initialQuery;
    const resetSearch = () => { page = 0; renderCatalogue(); };
    $('target-search').placeholder='Search a name or designation · Teddy Bear, M31, Sh2-157';
    let searchTimer;
    $('target-search').addEventListener('input', () => {
      ++searchGeneration;atlas?.queryChanged();clearTimeout(searchTimer);
      searchTimer=setTimeout(resetSearch,140);
    });
    try{const {installTargetPictures}=await import('/target-pictures.js');pictures=installTargetPictures();}catch{/* Optional picture module: preserve the established Planner on an older backend. */}
    try{
      const {installTargetDiscovery}=await import('/target-discovery.js');
      discovery=installTargetDiscovery({canAdd:()=>store.writable&&(!state.plans.length||!!activePlan()),typeLabel:type=>library.types.find(t=>t.id===type)?.label||type,
        onSelect:match=>{
          if(!isExplore()||!atlas||!match.planning_available)return false;
          atlas.choose(match.target,{open:true});
          return true;
        },
        onFrame:t=>personalTools?.frameTarget(t),
        onAdd:t=>act(s=>appendTarget(s,t,catalogue),`${t.name} added explicitly. Saved locally.`)});
    }catch{if($('identity-message'))$('identity-message').textContent='Identity discovery needs the updated backend at the next coordinated restart. Existing catalogue cards and plans remain usable.';}
    let identityRefresh;
    function refreshIdentities(){
      const request=libraryRequest('manifest',{}).then(latest=>{
        if(identityRefresh!==request)return identityRefresh;
        const identities=validateLibraryManifest(latest);
        catalogue.splice(0,catalogue.length,...identities);
        catalogue.total=identities.total;
        catalogue.hasPackedTarget=identities.hasPackedTarget;
        catalogue.previousCentreIds=identities.previousCentreIds;
        catalogue.preservedCentreIds=identities.preservedCentreIds;
        library=latest;
      });
      identityRefresh=request;
      return request;
    }
    const {installPersonalTargets}=await import('/personal-targets.js');
    personalTools=installPersonalTargets({host:$('identity-review').parentElement,onSaved:async target=>{
      await refreshIdentities();
      objectCache.set(target.id,target);lastSearchKey='';page=0;$('target-search').value=target.identifiers[0]||target.name;
      $('favourites-only').checked=false;document.querySelectorAll('#type-filters input').forEach(n=>n.checked=false);
      atlas?.savedTarget(target);render();
    }});
    $('identity-review').after(personalTools);
    const canWrite=()=>store.writable&&!externalPending;
    if(pictures.referenceIds){
      atlas=installSkyAtlas({
        pictures,request:libraryRequest,onFilter:({keepPage=false}={})=>{if(!keepPage)page=0;lastSearchKey='';renderCatalogue();},
        getPage:()=>page,setPage:value=>{page=value;},personalTools,
        typeLabel:type=>library.types.find(t=>t.id===type)?.label||type,
        onAdd:target=>act(s=>appendTarget(s,target,catalogue),`${target.name} added to ${activePlan()?.name||'your plan'}.`),
        onFavourite:async target=>{
          await act(s=>{
            s.favourites=s.favourites.includes(target.id)?s.favourites.filter(id=>id!==target.id):[...s.favourites,target.id];
          },'Favourites updated.');
          atlas.updateInspector();
        },
        canWrite,getFavourite:id=>state.favourites.includes(id),
        opportunity:()=>({...visibility?.progress(),summary:target=>visibility?.summary(target),calculate:()=>visibility?.calculate()}),
      });
      await atlas.ready;
    }

    $('favourites-only').addEventListener('change', resetSearch);
    $('clear-types').addEventListener('click', () => { document.querySelectorAll('#type-filters input').forEach(n => { n.checked = false; }); resetSearch(); });
    $('previous-page').addEventListener('click', () => { if (page) { page--; renderCatalogue(); } });
    $('next-page').addEventListener('click', () => { if ((page + 1) * pageSize() < total) { page++; renderCatalogue(); } });
    $('new-plan-form').addEventListener('submit', event => {
      event.preventDefault();const name=$('new-plan-name').value.trim();guardPlan(()=>act(s => {
        const plan = {id: newId(), name, site_id: null, items: []};
        s.plans.push(plan); s.selected_plan_id = plan.id;
      }, 'Plan created. Saved locally.', 'plan-selected'));
    });
    $('plan-select').addEventListener('change', () => {
      const id=$('plan-select').value;
      $('plan-select').value=activePlan()?.id??'';
      guardPlan(()=>act(s=>{s.selected_plan_id=id;},'Plan selected.','plan-selected'));
    });
    $('rename-plan-form').addEventListener('submit', event => {
      event.preventDefault(); act(s => { s.plans.find(p => p.id === s.selected_plan_id).name = $('plan-name').value.trim(); });
    });
    $('site-select').addEventListener('change', () => act(s => { s.plans.find(p => p.id === s.selected_plan_id).site_id = $('site-select').value || null; }));
    $('new-site').addEventListener('click', () => siteFields(null));
    $('site-form').addEventListener('submit', event => {
      event.preventDefault(); act(s => {
        const site = validateSite({id: editingSiteId ?? newId(), name: $('site-name').value.trim(),
          latitude: $('site-latitude').valueAsNumber, longitude: $('site-longitude').valueAsNumber, timezone: $('site-timezone').value.trim(),
          ...($('site-elevation').value===''?{}:{elevation_m:$('site-elevation').valueAsNumber})});
        const index = s.sites.findIndex(existing => existing.id === site.id);
        if (index < 0) s.sites.push(site); else s.sites[index] = site;
        s.plans.find(p => p.id === s.selected_plan_id).site_id = site.id;
      });
    });
    $('export-plans').addEventListener('click', () => {
      try { download(exportJSON(state, catalogue, $('export-sites').checked), 'openseestar-plans.json'); message('Exported plans and notes. Site coordinates ' + ($('export-sites').checked ? 'included by choice.' : 'omitted.')); }
      catch (error) { message(error.message, true); }
    });
    $('recover-storage').addEventListener('click', () => download(store.original(), 'openseestar-planner-original-unredacted.json'));
    $('import-file').addEventListener('change', async () => {
      const generation = ++importGeneration;
      pendingImport = null; $('apply-import').hidden = true;
      try {
        const file = $('import-file').files[0]; if (!file) return;
        if (file.size > 262144) throw new Error('Import is limited to 256 KiB.');
        const text = await file.text();
        if (generation !== importGeneration) return;
        pendingImport = importJSON(text, catalogue);
        $('import-summary').textContent = `Reviewed: ${pendingImport.plans.length} plans, ${pendingImport.sites.length} sites. Add copies without replacing existing data?`;
        $('apply-import').hidden = false;
      } catch (error) { $('import-summary').textContent = error.message; }
    });
    $('apply-import').addEventListener('click', () => guardPlan(async () => {
      if (!pendingImport) return;
      if (await act(s => Object.assign(s, mergeImport(s, pendingImport, catalogue)), 'Imported copies added. Existing plans retained.')) {
        pendingImport = null; $('apply-import').hidden = true; $('import-file').value = '';
        $('import-summary').textContent = 'Reviewed plans added. Select another file to import again.';
      }
    }));
    let receiving=0;
    function keepLocalDraft(){
      externalPending=true;updatePlanState();visibility?.sharedChanged();
      message('Plan changed in another window. Your local edits are still here. Load the latest plan to replace the local draft.',true);
    }
    async function receiveShared(){
      const request=++receiving;
      try{await refreshIdentities();}
      catch{
        if(request!==receiving)return;
        externalPending=true;updatePlanState();visibility?.sharedChanged();
        message('Could not refresh target identities. Your local plan is still here. Load latest plan to retry.',true);
        return;
      }
      if(request!==receiving)return;
      if(visibility?.hasDraft()||document.querySelector('.desk-dialog[open]')){
        keepLocalDraft();
        return;
      }
      store=createStore(storage,catalogue);state=store.state;externalPending=false;
      visibility?.reloadShared();render();
      message(store.writable?'Plan updated from your other window.':store.problem,!store.writable);
    }
    loadShared=()=>guardPlan(receiveShared);
    window.addEventListener('storage', event => {
      if(event.key===SELECTION_KEY){
        if(!externalPending&&!document.querySelector('.desk-dialog[open]'))visibility?.syncSelection(event.newValue);
        return;
      }
      if(![STORAGE_KEY,WINDOW_KEY,null].includes(event.key))return;
      if(externalPending||visibility?.hasDraft()||document.querySelector('.desk-dialog[open]')){
        keepLocalDraft();
        return;
      }
      void receiveShared();
    });
    visibility = createVisibility({canSaveWindow:()=>!externalPending,
      getPlanWriteState:()=>({revision:state.revision,windowRevision:storage.getItem(WINDOW_KEY),
        externalPending:externalPending||!store.writable||storage.getItem(STORAGE_KEY)!==(store.original()??null)}),
      getPageState:()=>document.body.dataset.task==='plan'?
        (activePlan()?.items.some(i=>missingPreviousCentre(catalogue,i))?'historical-unavailable':
          activePlan()?.items.every(i=>objectCache.has(acquisitionTargetId(i)))?'ready':'loading'):catalogueStatus,getSite:planningSite, getSiteIdentity:planningIdentity, refreshSite:checkPlanningSite, getPlanId: () => activePlan()?.id,getPlan:()=>planWithAcquisitionTargets(activePlan()),getTarget:id=>objectCache.get(id),saveSchedule:(schedule,order,planId,check,verify)=>act(s=>{
        const p=s.plans.find(p=>p.id===planId);
        if(!p||s.selected_plan_id!==planId)throw new Error('The selected plan changed. Review the draft and save again.');
        check?.();
        p.schedule=schedule;p.items=order.map(id=>p.items.find(i=>i.id===id)).filter(Boolean);
      },'Proposed schedule saved locally; no telescope execution authorized.',null,async()=>{
        await verify();
        check();
      }), getTargets: () => document.body.dataset.task==='plan'?[...new Set(activePlan()?.items.map(acquisitionTargetId)||[])].map(id=>objectCache.get(id)).filter(Boolean):lastTargets,getRequestedMinutes:id=>{
        const group=observingObjectives(activePlan()).find(objective=>objective.id===id);
        const selected=group?.visits.find(item=>item.id===$('whole-night-overview').dataset.selectedEntry);
        const visit=selected??(group?.visits.length===1?group.visits[0]:null);
        return visit?visitGoalSeconds(visit)/60:null;
      }, redraw: () => {if(catalogueStatus==='ready')drawTargets(lastTargets);renderItems(activePlan());}});
    guardPlan=installPlanNavigation({
      hasDraft:()=>visibility.hasDraft(),
      saveDraft:()=>visibility.saveDraft(),
      discardDraft:()=>visibility.discardDraft(),
      reviewDraft:()=>{
        document.querySelector('.desk-dialog[open]')?.close();
        if(document.body.dataset.task!=='plan')location.hash='plan';
        requestAnimationFrame(()=>document.querySelector('[data-desk-tool="desk-schedule-editor"]')?.click());
      },
    });
    const hud=await fetch('/api/observatory/v1/hud',{signal:AbortSignal.timeout(5000)}).then(r=>r.ok?r.json():null).catch(()=>null);
    if(hud?.operating_context)updatePlanningMode(hud.operating_context,false);
    const popout=document.querySelector('[aria-label="Pop out Planning Desk"]');
    function updatePopout(){
      if(!popout)return;
      const url=new URL(popout.href);
      if(planningSite()?.simulation_site)url.searchParams.set('site',planningSite().simulation_site);
      else url.searchParams.delete('site');
      popout.href=url;
    }
    const requestedSite=new URLSearchParams(location.search).get('site');
    if(virtualSites&&Object.hasOwn(virtualSites,requestedSite)){
      virtualSite=requestedSite;
      $('planner-virtual-site').value=virtualSite;
    }
    updatePopout();
    $('planner-virtual-site').onchange=event=>{virtualSite=event.target.value;updatePopout();render();};
    document.addEventListener('asterielle:operating-context',updatePopout);
    document.addEventListener('asterielle:operating-context',event=>updatePlanningMode(event.detail));
    visibility.init();
    let refreshingSite=false;
    async function refreshWhileVisible(){
      if(document.hidden||refreshingSite||virtualSite)return;
      refreshingSite=true;
      try{await refreshConfiguredSite();}finally{refreshingSite=false;}
    }
    window.addEventListener('focus',refreshWhileVisible);
    window.addEventListener('pageshow',refreshWhileVisible);
    document.addEventListener('visibilitychange',refreshWhileVisible);
    setInterval(refreshWhileVisible,5000);
    const origin=new URLSearchParams(location.search);const selected=state.plans.find(p=>p.id===origin.get('plan'));
    if(selected&&selected.id!==state.selected_plan_id)await act(s=>{s.selected_plan_id=selected.id;});
    render(); $('planner').hidden = false;
    const requestedTool=new Map([['wish','desk-wish'],['weather','desk-weather']]).get(origin.get('tool'));
    if(requestedTool)
      requestAnimationFrame(()=>document.querySelector('[data-desk-tool="'+requestedTool+'"]')?.click());
    if(origin.has('from')){
      const {label,href}=returnDestination(origin);
      const back=el('a','Return to '+label,'button');
      back.href=href;
      document.querySelector('.desk-workspace-controls')?.prepend(back);
    }
    function openProjectReview(project,wish=null){
      const context=el('a','Project details','button');
      context.href='/framing?'+new URLSearchParams({view:'projects',project,from:'plan',returnPlan:activePlan()?.id??''});
      document.querySelector('.desk-workspace-controls')?.prepend(context);
      void getProject({id:project}).then(value=>{
        context.textContent='Project · '+value.name;
      }).catch(()=>{});
      void reviewProjectVisits(project,{
        wish,
        plan:activePlan,mode:()=>virtualSite?'simulator':'physical',
        visibility:ids=>visibility.previewFields(ids),
        focus:id=>{visibility.focusTarget(id);$('plan-items').querySelector('[data-visit-id="'+id+'"] button')?.focus();},
        refreshLinks:()=>refreshProjectLinks(true),
        write:async(reviewed,visits)=>{
          if(visibility.hasDraft())throw Error('Finish or discard the open schedule draft before adding visits.');
          await refreshIdentities();
          const allPresent=visits.every(v=>activePlan()?.items.some(old=>old.id===v.id));
          if(allPresent&&activePlan().id===reviewed.id)return;
          const ok=await act(next=>{
            const plan=next.plans.find(p=>p.id===reviewed.id);
            if(next.selected_plan_id!==reviewed.id||JSON.stringify(plan)!==JSON.stringify(reviewed))
              throw Error('The observing plan changed. Reopen Continue project with the current plan.');
            if(plan.items.length+visits.length>100||visits.some(v=>plan.items.some(old=>v.id===old.id)))
              throw Error('The project visits do not fit this plan or have already been added.');
            plan.items.push(...visits);
          },'Project visits saved · choose Allocate or SMART Optimize to schedule them.',null,wish?.verify);
          if(!ok)throw Error($('planner-status').textContent);
        },
      });
    }
    let outlookError='';
    const project=origin.get('project');
    if(project){
      function clearReviewLocation(){
        const url=new URL(location.href);url.searchParams.delete('project');url.searchParams.delete('outlook');url.hash='plan';
        history.replaceState(null,'',url);
      }
      if(origin.get('outlook')==='1'){
        try{
          if(!selected||activePlan()?.id!==selected.id)throw Error('Select the originating Outlook plan before reviewing this visit.');
          const {outlookReview}=await import('/project-outlook.js');
          const review=await outlookReview({id:selected.id,project,selection:()=>{
            if(activePlan()?.id!==selected.id||externalPending||storage.getItem(STORAGE_KEY)!==store.original())return null;
            return selectedPlanningSite();
          },refreshSite:checkPlanningSite,visibility:visibility.wishInputs,surveyRevision:visibility.surveyRevision,
          getProject:()=>getProject({id:project})});
          const finish=()=>{review.finish();clearReviewLocation();};
          openProjectReview(project,{...review,finish});
        }catch(error){outlookError=error.message;}
      }else{clearReviewLocation();openProjectReview(project);}

    }

    const wishContext=()=>({...visibility.wishInputs(),site:planningSite(),
      selection:virtualSite?'holodeck':activePlan()?.site_id?'configured':'default',planId:activePlan()?.id});
    installWish({
      context:wishContext,csrf:()=>visibility.wishCsrf(),
      async transfer({selected,night,assessment,request,verify}){
        if(visibility.hasDraft())throw Error('Finish or discard the open schedule draft before creating a WISH plan.');
        const site=planningSite(), sourcePlan=activePlan(), id=newId();
        const name='WISH · '+night.window.date;
        const projectId=selected[0].project;
        await refreshIdentities();
        let stagedWindow;
        const saved=await act(next=>{
          if(visibility.hasDraft()||next.selected_plan_id!==sourcePlan?.id)
            throw Error('The current planning workspace changed. Reassess WISH before creating a plan.');
          if(next.plans.length>=30)throw Error('The planner holds 30 plans. Manage existing plans before creating a WISH plan.');
          const items=projectId?[]:selected.map(row=>({
            ...newPlanItem(row.target,row.suggested_minutes,catalogue),
            capture:{filter:row.filter,seconds:row.seconds},
          }));
          next.plans.push({id,name,site_id:sourcePlan.site_id,items});
          next.selected_plan_id=id;
        },'WISH plan created · review the unscheduled visits with SMART Optimize.',null,async()=>{
          await verify();
          if(visibility.hasDraft())throw Error('The schedule draft changed. Review it before creating a plan.');
          const before=storage.getItem(WINDOW_KEY);
          if(!saveWindowIntent(windowIntentKey(id,site),site,night.window))throw Error('The reviewed observing window could not be saved.');
          stagedWindow={before,after:storage.getItem(WINDOW_KEY)};
        });
        if(!saved){
          if(stagedWindow)await withPlanWrite(()=>{
            if(storage.getItem(WINDOW_KEY)!==stagedWindow.after)return;
            if(stagedWindow.before===null)storage.removeItem(WINDOW_KEY);
            else storage.setItem(WINDOW_KEY,stagedWindow.before);
          });
          throw Error($('planner-status').textContent);
        }
        document.getElementById('desk-wish').close();
        if(request.policy==='strict'){
          try {await visibility.adoptWishWeather(assessment.forecast_revision,request.limits);}
          catch(error){message(error.message,true);}
        }
        if(projectId){
          const rows=new Map(selected.map(row=>[row.goal,row.suggested_minutes]));
          openProjectReview(projectId,{rows,verify});
        }
      },
    });
    installChoreographer({context:wishContext,csrf:()=>visibility.wishCsrf(),handoff:{
      async prepare(record,night){
        if(visibility.hasDraft())throw Error('Finish or discard the open schedule draft before transferring a night.');
        await refreshIdentities();
        const site=planningSite(), source=activePlan(), id=newId(), groups=new Map();
        const items=night.visits.map(visit=>{
          const item=programmePlanItem(visit,catalogue);
          if(visit.project){
            let group=groups.get(visit.project);
            if(!group){
              group={project:visit.project,version:visit.objective_version,generation:visit.objective_generation,rows:[]};
              groups.set(visit.project,group);
            }
            group.rows.push({goal:visit.goal,visit:item});
          }
          return item;
        });
        const blocks=night.visits.map((visit,index)=>({entry_id:items[index].id,start_utc:visit.start_utc,end_utc:visit.end_utc}));
        const schedule={version:1,context:scheduleContext(site,night.start_utc,night.end_utc,record.input.request),blocks};
        return {plan:{id,site_id:source.site_id,name:'Programme · '+night.window.date,items,schedule},
          binding:{plan:id,mode:virtualSite?'simulator':'physical',groups:[...groups.values()]},
          request:newId().replaceAll('-','')};
      },
      async apply(pending, record, night, verify, check){
        if(visibility.hasDraft())throw Error('Finish or discard the open schedule draft before transferring a night.');
        const {plan,binding,request}=pending;
        const existing=state.plans.find(old=>old.id===plan.id);
        if(existing&&JSON.stringify(existing)!==JSON.stringify(plan))
          throw Error('The transferred plan changed. Keep it for manual review and reassess the programme.');
        if(!existing){
          const site=planningSite();
          await refreshIdentities();
          let stagedWindow;
          const ok=await act(next=>{
            if(next.plans.length>=30)throw Error('The planner holds 30 plans. Manage existing plans before transferring this night.');
            if(visibility.hasDraft()||next.plans.some(old=>old.id===plan.id))
              throw Error('The planning workspace changed while transferring this night.');
            next.plans.push(plan);next.selected_plan_id=plan.id;
          },'Reviewed night saved. Checking project links if needed.',null,async()=>{
            await verify();
            const before=storage.getItem(WINDOW_KEY);
            if(!saveWindowIntent(windowIntentKey(plan.id,site),site,night.window))
              throw Error('The reviewed observing window could not be saved.');
            stagedWindow={before,after:storage.getItem(WINDOW_KEY)};
          });
          if(!ok){
            if(stagedWindow)await withPlanWrite(()=>{
              if(storage.getItem(WINDOW_KEY)!==stagedWindow.after)return;
              if(stagedWindow.before===null)storage.removeItem(WINDOW_KEY);
              else storage.setItem(WINDOW_KEY,stagedWindow.before);
            });
            throw Error($('planner-status').textContent);
          }
        }
        if(binding.groups.length){
          try {
            const entries=binding.groups.flatMap(group=>group.rows.map(row=>[group,row]));
            const links=await projectWrite('links',{plan:plan.id,items:entries.map(([,row])=>({id:row.visit.id,revision:null}))});
            if(!entries.every(([group,row])=>links[row.visit.id]?.confirmed&&
               links[row.visit.id].project===group.project&&links[row.visit.id].goal===row.goal&&
               links[row.visit.id].version===group.version)){
              check();
              await verify();
              if(JSON.stringify(state.plans.find(p=>p.id===plan.id))!==JSON.stringify(plan))
                throw Error('The transferred plan changed before project association.');
              const result=await projectWrite('bind-programme',binding,request);
              if(result.plan!==plan.id||result.linked.length!==entries.length)
                throw Error('Project link confirmation is uncertain. Resume the handoff from Night Choreographer.');
            }
          }catch(error){
            throw Error('The Mission Control plan was saved. Project links could not be confirmed. Resume the night handoff to check the outcome. '+error.message);
          }
        }else if(existing)await verify();
        check();
        if(activePlan()?.id!==plan.id&&!await act(next=>{next.selected_plan_id=plan.id;}))
          throw Error('The night was saved. Select it in Manage plans.');
        await refreshProjectLinks(true);
        message('Programme night transferred. Review the saved schedule in Mission Control.');
        if(record.input.request.policy==='strict'){
          try {await visibility.adoptWishWeather(record.programme.forecast_revision,record.input.request.limits);}
          catch(error){message(error.message,true);}
        }else visibility.advisoryWeather();
      },
      async open(id){
        if(visibility.hasDraft())throw Error('Finish or discard the open schedule draft before opening another plan.');
        if(!state.plans.some(plan=>plan.id===id))throw Error('This Mission Control plan has been removed. Reassess the programme.');
        if(activePlan()?.id!==id&&!await act(next=>{next.selected_plan_id=id;}))
          throw Error($('planner-status').textContent);
      },
    }});
    const entry=origin.get('visit')||origin.get('entry');
    if(entry){
      visibility.focusTarget(entry);
      const visit=[...$('plan-items').querySelectorAll('[data-visit-id]')].find(row=>row.dataset.visitId===entry);
      if(visit){visit.closest('details').open=true;visit.querySelector('button')?.focus();}
    }
    void refreshObjectiveEvidence();
    window.addEventListener('hashchange',()=>{
      if(atlas?.route())discovery?.reset();
      renderCatalogue();visibility.controls();renderItems(activePlan());
    });
    document.addEventListener('asterielle:visibility-status',()=>atlas?.updateOpportunity());
    if (!store.writable) message(store.problem, true);
    else if(outlookError)message(outlookError,true);
    else message('Saved locally · offline catalogue · plan intent only. No telescope connection.', false, {atlasFeedback:false});
  } catch (error) { message(`Planner unavailable: ${error.message}. Existing saved data has not been replaced.`, true); }
}

start();

// Read existing session evidence only. A failed or mode-mismatched read never
// supplies credit. Keep updates out of open editors and active schedule gestures.
async function refreshObjectiveEvidence(){
 if(!store||isExplore()||document.hidden||!virtualSite)return;
 try{
   const reply=await fetch('/api/observe/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});
   if(!reply.ok)return;
   const evidence=await reply.json();
   evidenceReady=evidence.operating_context?.mode==='simulator';
   observingEvidence=evidenceReady?evidence:null;
 }catch{observingEvidence=null;evidenceReady=false;}
 if(!document.querySelector('.desk-dialog[open]')&&!$('plan-items').contains(document.activeElement)&&!visibility?.hasDraft()){
   const plan=activePlan();
   if(plan){
     const totals=acceptedVisits(plan,observingEvidence,id=>objectCache.get(id));
     for(const card of $('plan-items').querySelectorAll('[data-objective]')){
       const values=[...card.querySelectorAll('[data-visit-id]')].map(row=>{
         const value=totals.get(row.dataset.visitId),label=row.querySelector('[data-visit-accepted]');
         label.textContent=visitReadback(value);
         label.hidden=!value;return value;
       }).filter(Boolean);
       const label=card.querySelector('.objective-actual');
       label.textContent=values.length?formatDuration(values.reduce((sum,value)=>sum+value.seconds,0))+' accepted · Holodeck':'Accepted integration unassigned or unavailable';
     }
   }
 }
}
setInterval(refreshObjectiveEvidence,5000);
