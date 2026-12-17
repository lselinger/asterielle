// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {formatDuration, observingObjectives} from '/planner-model.js';

const $ = id => document.getElementById(id);
const CONTEXT_KEY = 'asterielle.explore-sky.v1';
const CATEGORIES = new Map([
  ['Nebulae', ['emission_nebula','reflection_nebula','planetary_nebula','dark_nebula','nebula','cluster_nebula','supernova_remnant']],
  ['Galaxies', ['galaxy','galaxy_cluster','galaxy_group']],
  ['Clusters', ['open_cluster','globular_cluster','stellar_association']],
]);
const SCOPES = ['photos','all','favourites','personal'];
const INTRO_FIELDS = ['OSS:SH2-157','OSS:SH2-171','OSS:OU4','NGC7023','NGC4565','IC1795','NGC7078','WD:Q16605469'];

function node(tag, text, className) {
  const element = document.createElement(tag);
  if (text) element.textContent = text;
  if (className) element.className = className;
  return element;
}
function button(text, action, className) {
  const element = node('button', text, className);
  element.type = 'button';
  element.onclick = action;
  return element;
}
function link(text, url, className = 'button') {
  const element = node('a', text, className);
  element.href = url;
  return element;
}

export function installSkyAtlas({pictures, request, onFilter, getPage, setPage, onAdd, onFavourite,
                                 getFavourite, canWrite, personalTools, typeLabel, opportunity}) {
  const catalogue = document.querySelector('.catalogue-panel');
  const search = $('target-search');
  function keepQueryFocus(event) {
    // Closing typeahead during pointer down can move the clicked result or filter.
    if (event.button===0 && document.activeElement===search) event.preventDefault();
  }
  const searchBar = node('div', '', 'atlas-search-bar');
  search.before(searchBar);
  searchBar.append(search,button('Clear', () => {
    search.value='';
    search.dispatchEvent(new Event('input'));
    search.focus();
  },'atlas-clear'));
  const listing = $('catalogue-list');
  const ranking = catalogue.querySelector('.target-ranking');
  const host = node('div', '', 'atlas-workspace');
  const gallery = node('section', '', 'atlas-gallery');
  listing.tabIndex = 0;
  const title = node('h3', 'Photographic atlas');
  title.id = 'atlas-gallery-title';
  listing.setAttribute('role', 'region');
  listing.setAttribute('aria-labelledby', title.id);
  const counter = node('span', '', 'atlas-result-count');
  counter.setAttribute('role', 'status');
  const galleryTitle = node('div', '', 'atlas-gallery-title');
  galleryTitle.append(title, counter);
  const filterStatus = node('div', '', 'atlas-filter-status');
  filterStatus.hidden = true;
  const filterText = node('span');
  const clearFilters = button('Clear filters', () => {
    resetFilters();
    scopeButtons.get('all').focus({preventScroll:true});
  });
  clearFilters.addEventListener('mousedown', keepQueryFocus);
  filterStatus.append(filterText, clearFilters);
  const inspector = node('aside', '', 'atlas-inspector');
  inspector.setAttribute('aria-label', 'Selected target');
  inspector.tabIndex = 0;
  const sheet = node('dialog', '', 'atlas-sheet');
  sheet.setAttribute('aria-label', 'Selected target');
  document.body.append(sheet);
  listing.before(host);
  gallery.append(galleryTitle, filterStatus, listing, catalogue.querySelector('.catalogue-pages'));
  host.append(gallery, inspector);

  const toolbar = node('nav', '', 'atlas-filterbar');
  toolbar.setAttribute('aria-label', 'Atlas filters');
  (catalogue.querySelector('.explore-tools')||catalogue.querySelector('.type-filter')).before(toolbar);
  const strip = node('section', '', 'atlas-plan-strip');
  strip.setAttribute('aria-label', 'Current observing plan');
  const planName = node('strong'), totals = node('span'), status = node('span', '', 'plan-save-state');
  status.setAttribute('role', 'status');
  const planFeedback = node('p', '', 'atlas-plan-feedback');
  planFeedback.setAttribute('role', 'status');
  const planLink = link('Open Mission Control', '/planner#plan');
  strip.append(planName, totals, status, planLink, planFeedback);
  catalogue.after(strip);
  const create = button('Create personal target', () => showEditor(null), 'atlas-create');
  const controls = node('div', '', 'atlas-controls');
  while (catalogue.firstChild !== host) controls.append(catalogue.firstChild);
  while (host.nextSibling) controls.append(host.nextSibling);
  const discovery = node('div', '', 'atlas-discovery');
  const selection = node('div', '', 'atlas-selection');
  discovery.append(controls, gallery);
  selection.append(create, inspector);
  host.replaceChildren(discovery, selection);

  // Reserve space for the plan summary before sizing the atlas panes.
  function fitAtlas() {
    if (!isExplore() || !catalogue.getClientRects().length) return;
    const top = catalogue.getBoundingClientRect().top + window.scrollY;
    const planSpace = strip.getBoundingClientRect().height +
      parseFloat(getComputedStyle(strip).marginTop) +
      parseFloat(getComputedStyle(catalogue).marginBottom) +
      parseFloat(getComputedStyle(strip.parentElement).rowGap);
    catalogue.style.setProperty('--atlas-available', Math.floor(window.innerHeight - top - planSpace - 12) + 'px');
  }
  const measure = new ResizeObserver(fitAtlas);
  for (const element of [strip, document.querySelector('.desk-identity'), document.querySelector('.shell-header')]) {
    if (element) measure.observe(element);
  }
  window.addEventListener('resize', fitAtlas);
  const editor = node('dialog', '', 'desk-dialog atlas-editor');
  editor.setAttribute('aria-label', 'Personal target');
  editor.append(button('Close', () => editor.close()), personalTools);
  document.body.append(editor);
  const originalReview = $('identity-review');
  originalReview.after(personalTools);
  editor.addEventListener('close', () => {
    originalReview.after(personalTools);
    if (editorOrigin?.isConnected) editorOrigin.focus({preventScroll:true});
  });
  let editorOrigin;
  function showEditor(target) {
    editorOrigin = document.activeElement;
    editor.append(personalTools);
    personalTools.open = true;
    editor.showModal();
    if (target) personalTools.frameTarget(target);
    else personalTools.startManual();
  }

  let scope = 'photos', selected, selectedId = '', selectionGeneration = 0, lastTargets = [],
      selectionMade = false, photoIds = [], scroll = 0, suspended, previousRoute, cardOrigin;
  const query = new URLSearchParams(location.search);
  let saved;
  try { saved = JSON.parse(sessionStorage.getItem(CONTEXT_KEY)); } catch {}
  const readTypes = () => [...document.querySelectorAll('#type-filters input:checked')].map(box => box.value);
  function saveContext() {
    if (!isExplore() || suspended) return;
    try {
      sessionStorage.setItem(CONTEXT_KEY, JSON.stringify({
        search:search.value, types:readTypes(),favourites:$('favourites-only').checked, scope, page:getPage(), selected:selectedId,
        scroll:window.scrollY, galleryScroll:listing.scrollTop,
      }));
    } catch {}
  }
  function restore() {
    if (!saved || (previousRoute===undefined && query.has('q'))) return;
    search.value = typeof saved.search === 'string' ? saved.search.slice(0,100) : '';
    scope = SCOPES.includes(saved.scope) ? saved.scope : 'photos';
    $('favourites-only').checked = saved.favourites === true;
    for (const box of document.querySelectorAll('#type-filters input')) box.checked = Array.isArray(saved.types) && saved.types.includes(box.value);
    selectedId = typeof saved.selected === 'string' ? saved.selected.slice(0,100) : '';
    selectionMade = Boolean(selectedId);
    if (Number.isSafeInteger(saved.page) && saved.page>=0) setPage(saved.page);
    scroll = Number.isFinite(saved.scroll) ? saved.scroll : 0;
    suspended = true;
  }
  function isExplore() {return document.body.dataset.task === 'explore';}
  function route() {
    const next = isExplore();
    if (previousRoute === next) return false;
    if (next) {
      restore();
      if (selected?.id!==selectedId) {
        selected=undefined;
        restoreSelection();
      }
    } else if (previousRoute) {
      // Same-document navigation keeps the discovery controls separate from
      // the target picker used inside the plan dialog.
      saved = {search:search.value,types:readTypes(),favourites:$('favourites-only').checked,scope,page:getPage(),selected:selectedId,
        scroll:window.scrollY,galleryScroll:listing.scrollTop};
      suspended = true;
      search.value = '';
      $('favourites-only').checked = false;
      for (const box of document.querySelectorAll('#type-filters input')) box.checked = false;
      setPage(0);
    }
    previousRoute = next;
    if (next) requestAnimationFrame(fitAtlas);
    updateFilters();
    return true;
  }

  function resetFilters() {
    scope = 'all';
    for (const box of document.querySelectorAll('#type-filters input:checked')) box.checked = false;
    for (const id of ['favourites-only', 'opportunities-only', 'clear-skyline-only']) $(id).checked = false;
    updateFilters();
    onFilter();
  }

  const scopeButtons = new Map();
  for (const [value,label] of [['photos','Reference photos'],['all','All targets'],['favourites','Favourites'],['personal','Personal']]) {
    const control = button(label, value==='all' ? resetFilters : () => {scope=value; updateFilters(); onFilter();});
    control.addEventListener('mousedown', keepQueryFocus);
    scopeButtons.set(value,control);
    toolbar.append(control);
  }
  const typeButtons = new Map();
  for (const [label,types] of CATEGORIES) {
    const control = button(label, () => {
      const active = control.getAttribute('aria-pressed') === 'true';
      for (const box of document.querySelectorAll('#type-filters input')) box.checked = !active && types.includes(box.value);
      updateFilters(); onFilter();
    });
    control.addEventListener('mousedown', keepQueryFocus);
    typeButtons.set(label,control);
    toolbar.append(control);
  }
  const filterDetails = ranking.closest('.explore-tools');
  const rankingVisible = () => ranking.open && (!filterDetails || filterDetails.open);
  const visibility = button('Tonight’s opportunity', () => {
    const open = !rankingVisible();
    if (open && filterDetails) filterDetails.open = true;
    ranking.open = open;
    if (open) ranking.querySelector('summary')?.focus();
  });
  for (const details of [ranking,filterDetails]) {
    details?.addEventListener('toggle', () => visibility.setAttribute('aria-expanded',String(rankingVisible())));
  }
  visibility.setAttribute('aria-expanded',String(rankingVisible()));
  toolbar.append(visibility);
  function updateFilters() {
    for (const [value,control] of scopeButtons) control.setAttribute('aria-pressed', String(scope===value));
    const types = readTypes();
    for (const [label,control] of typeButtons) {
      const supported = [...document.querySelectorAll('#type-filters input')].filter(box=>CATEGORIES.get(label).includes(box.value));
      control.setAttribute('aria-pressed', String(types.length>0 && types.length===supported.length && supported.every(box=>box.checked)));
    }
    const active = [];
    // The default photo browse already has its active tab and gallery title.
    if (scope!=='all' && (scope!=='photos' || search.value.trim())) active.push(scopeButtons.get(scope).textContent);
    if (types.length) {
      const category = [...typeButtons].find(([,control])=>control.getAttribute('aria-pressed')==='true');
      active.push(category ? category[0] : 'Selected categories');
    }
    if (scope!=='favourites' && $('favourites-only').checked) active.push('Favourites');
    for (const [id, label] of [['opportunities-only','Dark opportunity'],['clear-skyline-only','Skyline clearance']]) {
      const control = $(id);
      if (control.checked) active.push(label+(control.disabled?' (awaiting calculation)':''));
    }
    filterStatus.hidden = !active.length;
    filterText.textContent = active.length ? 'Filters · '+active.join(' · ') : '';
  }
  function queryChanged() {
    if (isExplore() && scope==='photos') scope='all';
    updateFilters();
  }
  if (query.get('q')?.trim()) scope = 'all';

  const photoReady = pictures.referenceIds().then(ids => {
    const initial = INTRO_FIELDS.filter(id => ids.includes(id));
    photoIds = [...initial, ...ids.filter(id => !initial.includes(id))];
  });
  function filters(params, manifest, favourites) {
    if (scope==='photos') params.ids=photoIds.join(',');
    if (scope==='personal') params.ids=(manifest.personal_ids||[]).join(',');
    if (scope==='favourites' || $('favourites-only').checked) {
      const subset = Object.hasOwn(params,'ids') ? new Set(params.ids.split(',')) : null;
      params.ids=favourites.filter(id=>!subset||subset.has(id)).join(',');
    }
  }
  async function fetchResults(params, manifest, favourites) {
    filters(params,manifest,favourites);
    if (scope==='photos' && !params.q.trim() && !params.types && !$('favourites-only').checked) {
      const start = Number(params.page)*Number(params.page_size);
      const ids = photoIds.slice(start,start+Number(params.page_size));
      const data = ids.length ? await request('objects',{ids:ids.join(',')}) : {targets:[]};
      return {...data,total:photoIds.length};
    }
    const submittedScope = scope, favouritesOnly = $('favourites-only').checked;
    const result = await request('search',params);
    const q = params.q.trim();
    if (q && !result.total && (params.types || Object.hasOwn(params,'ids'))) {
      // One bounded unfiltered lookup distinguishes a genuine miss from an
      // active filter. Keep the selected filters and the inspector intact.
      const unfiltered = await request('search',{q,page:'0',page_size:'1'});
      if (unfiltered.total) {
        const filters = [];
        if (params.types) filters.push('Category');
        if (submittedScope==='photos') filters.push('Reference photos');
        if (submittedScope==='personal') filters.push('Personal');
        if (submittedScope==='favourites' || favouritesOnly) filters.push('Favourites');
        result.filterNotice = 'Catalogue matches found. No results with the active filters ('+
          filters.join(', ')+'). Adjust the filters to see the matches.';
      }
    }
    return result;
  }

  function updateSelection() {
    for (const card of listing.querySelectorAll('.atlas-card')) {
      card.setAttribute('aria-pressed',String(card.dataset.targetId===selectedId));
    }
  }
  function placeholder(text = 'No reference photograph') {
    const panel = node('div','', 'atlas-placeholder');
    const glyph = node('span','✧');
    glyph.setAttribute('aria-hidden','true');
    panel.append(glyph,node('small',text));
    return panel;
  }
  function render(targets, total, label) {
    lastTargets = targets;
    title.textContent = scope==='photos' && !search.value.trim() ? 'Photographic atlas' : 'Catalogue results';
    counter.textContent = label || (total ? `${total.toLocaleString()} ${scope==='photos'?'photographed ':''}target${total===1?'':'s'}` : 'No results');
    updateFilters();
    const fragment = document.createDocumentFragment();
    for (const target of targets) {
      const card = button('', () => {
        choose(target, {open:true, origin:card});
        if (!sheet.open) card.focus({preventScroll:true});
      }, 'atlas-card');
      card.addEventListener('mousedown', keepQueryFocus);
      card.dataset.targetId = target.id;
      const art = placeholder();
      const info = node('span','','atlas-card-info');
      info.append(node('small',typeLabel(target.type),'atlas-type'), node('strong',target.name),
                  node('small',target.identifiers[0] || target.id));
      card.append(art,info);
      const frame=node('div',undefined,'atlas-card-frame');
      frame.append(card);
      fragment.append(frame);
      pictures.tile(target,art,frame);
    }
    if (!targets.length) fragment.append(node('p',label||'No matching targets. Try another name or filter.','atlas-empty'));
    listing.replaceChildren(fragment);
    updateSelection();
    if (!selectedId && !selectionMade && !search.value.trim() && targets.length) choose(targets[0]);
    if (suspended && !label.startsWith('Searching')) {
      suspended = false;
      const galleryScroll = saved?.galleryScroll ?? 0;
      requestAnimationFrame(() => {
        listing.scrollTop = galleryScroll;
        window.scrollTo({top:scroll});
      });
    }
    updateOpportunity();
    if (!suspended) saveContext();
  }

  function choose(target, {open=false, origin}={}) {
    const changedTarget = target.id !== selectedId;
    selected = target;
    selectedId = target.id;
    selectionMade = true;
    selectionGeneration++;
    cardOrigin = origin ?? document.activeElement;
    updateSelection();
    if (open && matchMedia('(max-width: 740px)').matches) {
      if (!sheet.open) sheet.showModal();
    }
    updateInspector();
    if (changedTarget) inspector.scrollTop = 0;
    if (sheet.open) sheet.querySelector('button')?.focus();
    if (!suspended) saveContext();
  }
  sheet.addEventListener('close', () => {
    if (cardOrigin?.isConnected) cardOrigin.focus({preventScroll:true});
  });
  function updateOpportunity() {
    const destination = (sheet.open?sheet:inspector).querySelector('.atlas-opportunity');
    if (!destination || !selected) return;
    const state = opportunity();
    const result = state.summary(selected);
    const canCalculate = lastTargets.some(target=>target.id===selected.id);
    const feedback = state.busy?'Calculating visibility…':state.error||(!state.valid?'Choose a site and window in Mission Control.':
        !canCalculate?'Return to this target’s results to calculate its visibility.':'Visibility has not been calculated for this result.');
    const signature=JSON.stringify([selected.id,state.busy,state.valid,canCalculate,result?.textContent,feedback]);
    if(destination.dataset.signature===signature)return;
    destination.dataset.signature=signature;
    destination.replaceChildren(node('strong','Tonight’s opportunity'));
    if(result){
      const details=node('details');
      details.append(node('summary',result.firstChild.textContent),result);
      destination.append(details);
    } else destination.append(node('p',feedback));
    const calculate=button('Calculate this page',state.calculate);
    calculate.disabled=state.busy||!state.valid||!canCalculate;
    destination.append(calculate,link('Site & window','/planner#visibility-title'));
  }
  let activePlan=null;
  function updateMembership(add,target){
    const objective=observingObjectives(activePlan).find(group=>group.id===target.id);
    const existing=objective?.visits.length||0;
    add.textContent=existing?`In plan · ${existing} ${existing===1?'visit':'visits'} · Open objective`:'Add to Plan';
    add.disabled=!existing&&!canWrite();
    add.onclick=()=>existing?location.assign('/planner?plan='+encodeURIComponent(activePlan.id)+'&visit='+encodeURIComponent(objective.visits[0].id)+'#plan'):onAdd(target);
  }
  function updateInspector() {
    const current = selected;
    if (!current) {
      inspector.replaceChildren(node('p','Select a target to see its field and coordinates.','atlas-empty'));
      return;
    }
    const content = node('div','','atlas-inspector-content');
    const media = node('div','','atlas-media');
    const body = node('div','','atlas-inspector-body');
    const heading = node('h3',current.name);
    const favourite = button(getFavourite(current.id)?'★':'☆',()=>onFavourite(current),'atlas-favourite');
    favourite.setAttribute('aria-label','Favourite '+current.name);
    favourite.setAttribute('aria-pressed',String(getFavourite(current.id)));
    favourite.disabled=!canWrite();
    const head = node('div','','atlas-inspector-head');
    head.append(heading,favourite);
    const facts = node('dl','','atlas-coordinates');
    for(const [term,value] of [['RA · '+current.frame,current.ra_hours.toFixed(5)+' h'],['Dec · '+current.frame,current.dec_degrees.toFixed(5)+'°']]){
      const item=node('div');item.append(node('dt',term),node('dd',value));facts.append(item);
    }
    const evidence = node('details','','atlas-evidence');
    evidence.append(node('summary','Identity & source evidence'));
    if(current.identity_note) evidence.append(node('p',current.identity_note));
    if(current.position_role)evidence.append(node('p','Position role · '+current.position_role.replaceAll('_',' ')));
    if(current.dimensions?.major_arcmin)evidence.append(node('p',`Major size · ${current.dimensions.major_arcmin}′`));
    evidence.append(node('p',[...current.identifiers,...current.aliases].join(' · ')));
    for(const record of current.provenance||[]){
      const item=node('p',[record.dataset,record.source_id,record.licence].filter(Boolean).join(' · '));
      if(/^https:\/\//.test(record.url||'')){const source=link('Source',record.url,'');source.target='_blank';source.rel='noopener';item.append(' ',source);}
      if(record.licence==='ODbL-1.0'){
        item.append(' ',link('Database licence','https://opendatacommons.org/licenses/odbl/1-0/',''));
      }
      evidence.append(item);
    }
    const actions = node('div','','atlas-actions');
    const add = button('Add to Plan',()=>onAdd(current),'primary-action');
    add.dataset.guideId='target.add';add.dataset.guideTarget=current.id;
    updateMembership(add,current);
    const observe = new URLSearchParams({target:current.id,intent:'image',from:'explore'});
    const goto = new URLSearchParams({target:current.id,intent:'goto',from:'explore'});
    actions.append(add,link('Observe now','/observe?'+observe),link('GoTo','/observe?'+goto));
    const options = node('div', '', 'atlas-actions');
    options.append(link('Frame this field','/framing?'+new URLSearchParams({target:current.id,from:'explore'})),link('Capture settings','/imaging?'+new URLSearchParams({target:current.id,from:'explore'})+'#capture'),
      button('Personal centre',()=>showEditor(current)),button('Picture options',()=>pictures.choose(current)));
    const field = node('section','','atlas-opportunity');
    field.setAttribute('aria-live', 'polite');
    const identity = node('div', '', 'atlas-inspector-identity');
    identity.append(node('p',(current.identifiers[0]||current.id)+' · '+typeLabel(current.type),'atlas-type'),head);
    body.append(facts,field,evidence);
    content.append(identity,actions,media,options,body);
    // Render each view only when it is in use. Retiring its host also retires
    // any asynchronous personal-image result from an older selection.
    const destination=sheet.open?sheet:inspector;
    destination.replaceChildren();
    if(destination===sheet)destination.append(button('Close target',()=>sheet.close(),'atlas-sheet-close'));
    destination.append(content);
    pictures.present(current,media);
    updateOpportunity();
  }
  sheet.addEventListener('close',updateInspector);
  window.addEventListener('pagehide',saveContext);
  const saveOnScroll = () => saveContext();
  window.addEventListener('scroll',saveOnScroll,{passive:true});
  listing.addEventListener('scroll',saveOnScroll,{passive:true});
  document.addEventListener('openseestar:picture-changed', () => {
    if(isExplore())onFilter({keepPage:true});
  });

  // Restore by canonical ID, never by the first match for a nickname.
  function restoreSelection() {
    if (!selectedId) return;
    const token = ++selectionGeneration;
    request('objects',{ids:selectedId}).then(({targets})=>{
      if (token===selectionGeneration && isExplore() && targets.length===1) choose(targets[0]);
    }).catch(()=>{});
  }
  route();
  updateInspector();
  return {
    ready:photoReady, route, queryChanged, fetchResults, render, choose, updateInspector, updateOpportunity, saveContext,
    key:()=>scope,
    savedTarget(target){
      if(editor.open)editor.close();
      if(isExplore()){scope='all';choose(target);}
    },
    openPersonal:()=>showEditor(null),
    planState(plan,label,dirty){
      activePlan=plan;
      const objectives=observingObjectives(plan);
      const allocated=objectives.reduce((total,objective)=>total+objective.allocated,0);
      if(selected)for(const add of document.querySelectorAll('[data-guide-id="target.add"]')){
        if(add.dataset.guideTarget===selected.id)updateMembership(add,selected);
      }
      planName.textContent=plan?.name||'Observing plan';
      totals.textContent=plan ? `${objectives.length} ${objectives.length===1?'objective':'objectives'} · ${plan.items.length} ${plan.items.length===1?'visit':'visits'} · ${formatDuration(allocated)} saved occupancy` : 'No plan selected';
      if(status.textContent!==label)status.textContent=label;
      status.dataset.dirty=String(dirty);
    },
    message(text,error){
      planFeedback.textContent=text;
      planFeedback.classList.toggle('warning',error);
    },
  };
}
