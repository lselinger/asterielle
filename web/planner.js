// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {guideState,guidePlan} from '/observatory-preferences.js';
import {formatDuration} from '/planner-model.js';
import {captureHref} from '/planner-model.js';
import {targetStyle} from '/celestial-trajectory.js';
import {installSkyAtlas} from '/sky-atlas.js';
import {installPlanNavigation} from '/plan-navigation.js';
import {createVisibility} from '/planner-visibility.js';
import {
  ASSIGNMENTS, STORAGE_KEY, WINDOW_KEY, SELECTION_KEY, withPlanWrite, createStore, exportJSON, importJSON,
  mergeImport, newId, validateLibraryManifest, validateSite, appendTarget, acquisitionTargetId, planWithAcquisitionTargets, missingPreviousCentre, MISSING_PREVIOUS_CENTRE,
} from '/planner-model.js';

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
function planningSite(){
  if(virtualSite)return {...virtualSites[virtualSite],id:'holodeck-'+virtualSite,simulation_site:virtualSite,simulated_at:virtualClock};
  return state.sites.find(site=>site.id===activePlan()?.site_id)??configuredSite;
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
async function act(change, notice = 'Saved locally in this browser.', guideAction=null) {
  const original=store;
  return withPlanWrite(()=>{
  try {
    if(externalPending||store!==original)throw new Error('The plan changed in another window. Close this tool and choose Load latest plan before saving.');
    const next = structuredClone(state);
    change(next);
    for(const p of next.plans)if(p.schedule)p.schedule.blocks=p.schedule.blocks.filter(b=>p.items.some(i=>i.id===b.entry_id));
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

function renderItems(plan) {
  $('plan-total').textContent = plan ? `${formatDuration(plan.items.reduce((n, item) => n + item.duration_minutes, 0)*60)} integration planned` : 'NO PLAN';
  const windowMinutes=visibility?.windowMinutes(),totalMinutes=plan?.items.reduce((n,i)=>n+i.duration_minutes,0);
  if(Number.isFinite(windowMinutes)&&totalMinutes>windowMinutes)$('plan-total').textContent+=` · exceeds ${formatDuration(windowMinutes*60)} window (advisory)`;
  $('plan-empty').hidden = !!plan?.items.length;
  $('plan-items').replaceChildren(...(plan?.items ?? []).map((item, index) => {
    const historicalMissing=missingPreviousCentre(catalogue,item);
    const target = objectCache.get(item.target_id) ?? {name: 'Metadata loading / unavailable', identifiers: [item.target_id]};
    const row = el('li', undefined, 'plan-item'); row.dataset.itemId = item.id;row.classList.toggle('trajectory-selected',$('whole-night-overview').dataset.selectedEntry===item.id);row.style.setProperty('--target-color',targetStyle(item.target_id).color);
    const heading = el('div', undefined, 'item-heading');
    const inspector=$('desk-target-inspector');
    const showInspector=()=>{
      const content=inspector?.querySelector('.desk-inspector-content');
      if(!content)return;
      inspector.dataset.entryId=item.id;
      $('desk-target-inspector-title').textContent=target.name;
      const controls = el('div', undefined, 'item-controls');
      const move = delta => act(s => {
        const items = s.plans.find(p => p.id === plan.id).items;
        [items[index], items[index + delta]] = [items[index + delta], items[index]];
      });
      const up = button('↑', () => move(-1), !store.writable || index === 0); up.setAttribute('aria-label', `Move ${target.name} up`);
      const down = button('↓', () => move(1), !store.writable || index === plan.items.length - 1); down.setAttribute('aria-label', `Move ${target.name} down`);
      up.id = `up-${item.id}`; down.id = `down-${item.id}`;
      const remove = button('Remove', async () => {if(await act(s => {
        const p = s.plans.find(p => p.id === plan.id); p.items = p.items.filter(i => i.id !== item.id);
      }))inspector.close();}, !store.writable);
      remove.id = `remove-${item.id}`; remove.setAttribute('aria-label', `Remove ${target.name} from plan`);
      const capture=el('a','Configure Capture','button');capture.href=captureHref(plan,item);capture.dataset.guideId='plan.capture';capture.dataset.guideEntry=item.id;capture.setAttribute('aria-label',`Configure Capture for ${target.name}`);const timeline=button('Night timeline',()=>{inspector.close();visibility.openTimeline(objectCache.get(acquisitionTargetId(item)),item.duration_minutes,()=>activePlan()?.items.find(i=>i.id===item.id)?.duration_minutes);},!objectCache.has(acquisitionTargetId(item)));timeline.dataset.timelineTarget=target.id;controls.append(timeline,capture,up,down,remove);
      const update = change => act(s => change(s.plans.find(p => p.id === plan.id).items.find(i => i.id === item.id)));
      const fields = el('div', undefined, 'item-fields');
      const duration = el('input'); duration.type = 'number'; duration.min = '1'; duration.max = '720'; duration.step = '1';
      duration.dataset.guideId='plan.goal';duration.dataset.guideEntry=item.id;duration.value = item.duration_minutes; duration.id = `duration-${item.id}`; duration.disabled = !store.writable;
      duration.addEventListener('change', async () => {if(await update(i => { i.duration_minutes = duration.valueAsNumber; }))document.dispatchEvent(new CustomEvent('openseestar:workflow-action',{detail:{action:'goal-saved',entryId:item.id}}));});
      const durationWrap = el('div'), durationLabel = el('label', 'Target integration · minutes'); durationLabel.htmlFor = duration.id; durationWrap.append(durationLabel, duration);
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
      const notesWrap = el('div', undefined, 'item-notes'), notes = el('textarea'); notes.id = `notes-${item.id}`; notes.maxLength = 2000; notes.value = item.notes; notes.disabled = !store.writable;
      notes.addEventListener('change', () => update(i => { i.notes = notes.value; }));
      const notesLabel = el('label', 'Notes'); notesLabel.htmlFor = notes.id; notesWrap.append(notesLabel, notes);
      const select=button('Edit acquisition window',()=>{inspector.close();visibility.selectEntry(item.id);});
      const plannedTarget=objectCache.get(acquisitionTargetId(item));
      const geometry=plannedTarget&&visibility?.summary(plannedTarget,item.duration_minutes);
      content.replaceChildren(controls,select,fields,notesWrap);
      if(historicalMissing)content.append(el('p',MISSING_PREVIOUS_CENTRE,'warning'));
      if(geometry)content.append(geometry);
      if(!inspector.open)inspector.showModal();
    };
    if(inspector?.open&&inspector.dataset.entryId===item.id)showInspector();
    const art=el('div',undefined,'desk-target-art');pictures.thumbnail?.(target,art);
    const inspect=button(target.name,()=>{visibility?.focusTarget(item.id);showInspector();});inspect.className='desk-target-name';
    inspect.dataset.guideId='plan.inspect';inspect.dataset.guideEntry=item.id;
    inspect.setAttribute('aria-haspopup','dialog');
    inspect.setAttribute('aria-label','Inspect '+target.name);
    heading.append(inspect);
    const allocation=el('p','Unscheduled','card-allocation');allocation.dataset.cardAllocation=item.id;
    const opportunity=el('p',historicalMissing?'Original acquisition centre unavailable':'Opportunity unavailable','card-opportunity');
    if(historicalMissing)opportunity.title=MISSING_PREVIOUS_CENTRE;
    const warning=el('p','','card-warning');warning.hidden=true;
    const facts=el('div',undefined,'desk-target-facts');
    facts.append(heading,el('p',`${target.identifiers[0]} · ${formatDuration(item.duration_minutes*60)} goal`,'card-goal'),allocation,opportunity,warning);
    row.append(art,facts);return row;
  }));publishGuide();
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
  $('site-select').replaceChildren(option('', configuredSite ? `Configured default: ${configuredSite.name} · ${configuredSite.timezone}` : 'No observing site selected'), ...state.sites.map(s => option(s.id, s.name)));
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
    try {
      const response=await fetch('/api/settings/v1',{signal:AbortSignal.timeout(5000)});if(!response.ok)throw new Error('Settings unavailable');
      const settings=await response.json();configuredSite=settings.config?.sites.find(s=>s.id===settings.config.active_site_id)??null;
      $('configured-site-state').textContent=configuredSite?`Service default: ${configuredSite.name} · ${configuredSite.timezone} · ${configuredSite.elevation_m} m. Used when this plan has no browser-local site. Copy explicitly to retain a plan association.`:'No service default. Select/create a browser-local site, or open Settings. Existing sites are preserved.';
      $('copy-configured-site').disabled=!configuredSite||!store.writable;
      $('copy-configured-site').addEventListener('click',()=>act(s=>{
        const site=structuredClone(configuredSite);const collision=s.sites.find(old=>old.id===site.id);
        if(collision&&!['name','latitude','longitude','timezone','elevation_m'].every(k=>collision[k]===site[k]))site.id=newId();
        if(!s.sites.some(old=>old.id===site.id))s.sites.push(site);
        s.plans.find(p=>p.id===s.selected_plan_id).site_id=site.id;
      },'Configured site copied/selected explicitly; existing browser sites retained.'));
    }catch{$('configured-site-state').textContent='Service settings unavailable; browser-local sites remain usable.';}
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
          activePlan()?.items.every(i=>objectCache.has(acquisitionTargetId(i)))?'ready':'loading'):catalogueStatus,getSite:planningSite, getPlanId: () => activePlan()?.id,getPlan:()=>planWithAcquisitionTargets(activePlan()),getTarget:id=>objectCache.get(id),saveSchedule:(schedule,order,planId,check)=>act(s=>{
        const p=s.plans.find(p=>p.id===planId);
        if(!p||s.selected_plan_id!==planId)throw new Error('The selected plan changed. Review the draft and save again.');
        check?.();
        p.schedule=schedule;p.items=order.map(id=>p.items.find(i=>i.id===id)).filter(Boolean);
      },'Proposed schedule saved locally; no telescope execution authorized.'), getTargets: () => document.body.dataset.task==='plan'?[...new Set(activePlan()?.items.map(acquisitionTargetId)||[])].map(id=>objectCache.get(id)).filter(Boolean):lastTargets,getRequestedMinutes:id=>activePlan()?.items.find(i=>i.target_id===id)?.duration_minutes, redraw: () => {if(catalogueStatus==='ready')drawTargets(lastTargets);renderItems(activePlan());}});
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
    const origin=new URLSearchParams(location.search);const selected=state.plans.find(p=>p.id===origin.get('plan'));
    if(selected&&selected.id!==state.selected_plan_id)act(s=>{s.selected_plan_id=selected.id;});
    render(); $('planner').hidden = false;
    const entry=origin.get('entry');if(entry){const row=[...$('plan-items').children].find(r=>r.dataset.itemId===entry);if(row){row.tabIndex=-1;row.focus({preventScroll:true});row.scrollIntoView({block:'center'});}}
    window.addEventListener('hashchange',()=>{
      if(atlas?.route())discovery?.reset();
      renderCatalogue();visibility.controls();renderItems(activePlan());
    });
    document.addEventListener('asterielle:visibility-status',()=>atlas?.updateOpportunity());
    if (!store.writable) message(store.problem, true);
    else message('Saved locally · offline catalogue · plan intent only. No telescope connection.', false, {atlasFeedback:false});
  } catch (error) { message(`Planner unavailable: ${error.message}. Existing saved data has not been replaced.`, true); }
}

start();
