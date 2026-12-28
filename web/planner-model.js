// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {hasSiteZone} from '/observing-time.js';
import {acquisitionCadence,acquisitionCapacity} from '/acquisition-budget.js';
import {newBrowserId} from '/browser-id.js';
// Plan intent, storage and reviewed UI handoff. Catalogue/geometry requests only; no device adapters or execution methods.
export const STORAGE_KEY = 'openseestar.planner';
export const BACKUP_KEY = `${STORAGE_KEY}.backup`;
export const SELECTION_KEY='openseestar.planner.selected-target';
export const withPlanWrite=job=>globalThis.navigator?.locks?navigator.locks.request(STORAGE_KEY,job):Promise.resolve().then(job);
export const FORMAT = 'openseestar-night-planner';
export const ASSIGNMENTS = Object.freeze({
  'demo-s30-pro': {label: 'Demo Observatory · S30 Pro', cameras: {tele: 'Synthetic telephoto'}},
  'demo-s50': {label: 'Garden Observatory · S50', cameras: {tele: 'Synthetic telephoto'}},
});
const fail = message => { throw new Error(message); };
const object = v => v && typeof v === 'object' && !Array.isArray(v);
const exact = (v, keys) => object(v) && Object.keys(v).length === keys.length && keys.every(k => Object.hasOwn(v, k));
const string = (v, max, required = false) => typeof v === 'string' && v.length <= max && (!required || v.trim().length > 0);
const uuid = v => typeof v === 'string' && /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(v);
const list = (v, max) => Array.isArray(v) && v.length <= max;
const uniqueIds = rows => rows.every(r => uuid(r.id)) && new Set(rows.map(r => r.id)).size === rows.length;
export const newId = () => newBrowserId();
export const emptyState = () => ({schema_version: 1, revision: 0, sites: [], plans: [], favourites: [], selected_plan_id: null});

export function newPlanItem(targetId, minutes, catalogue) {
 const item={id:newId(),target_id:targetId,duration_minutes:minutes,notes:'',assignment:null};
 if(catalogue?.previousCentreIds?.has(targetId))item.catalogue_centre='current';
 return item;
}

// Legacy programme visits stored only whole minutes of occupancy.
export function visitGoalSeconds(item) {
 if (!item.wall_budget) return item.duration_minutes*60;
 return item.integration_goal_seconds ?? visitFrameCapacity(item,item.duration_minutes*60);
}

export function visitFrameCapacity(item, wallSeconds) {
 return acquisitionCapacity(wallSeconds*1000,acquisitionCadence('live',item.capture?.seconds))/1000;
}

export function programmePlanItem(visit, catalogue) {
 const item=newPlanItem(visit.target,visit.wall_seconds/60,catalogue);
 item.capture={filter:visit.filter,seconds:visit.seconds};
 if(visit.cadence) {
   item.wall_budget=true;
   const goal=visit.integration_goal_seconds??visit.integration_ceiling_seconds;
   if(goal!=null)item.integration_goal_seconds=goal;
 }
 return item;
}

export function acquisitionTargetId(item) {
 return item?.catalogue_centre==='previous'&&!item.target_id.startsWith('previous:')?'previous:'+item.target_id:item?.target_id;
}

// Observer-facing identifier. Coordinate and visit matching still uses the saved ID.
export function observingDesignation(target) {
 const id=target?.id;
 if(!id?.startsWith('FIELD:'))return id??'';
 return Number.isSafeInteger(target.composition_revision)?'R'+target.composition_revision:'Saved composition';
}

export const MISSING_PREVIOUS_CENTRE='Original acquisition centre unavailable. Recover it from the previous Asterielle release or choose a new target centre explicitly.';

export function missingPreviousCentre(catalogue,item) {
 return item.catalogue_centre==='previous'&&!catalogue.preservedCentreIds?.has(item.target_id);
}

// A legacy item remains readable by the older release. A new item that chose
// a revised centre must keep its explicit flag across restarts and exports.
function portablePlanState(state) {
 const copy=structuredClone(state);
 for(const plan of copy.plans)for(const item of plan.items){
   if(item.catalogue_centre==='previous')delete item.catalogue_centre;
 }
 return copy;
}

export function planWithAcquisitionTargets(plan) {
 return plan && {...plan,items:plan.items.map(item=>({...item,target_id:acquisitionTargetId(item)}))};
}

// The projection is never serialized. In particular, legacy and current
// centres and separately saved personal framings each keep their own lane.
export function observingObjectives(plan) {
 const groups=new Map();
 const blocks=new Map((plan?.schedule?.blocks||[]).map(block=>[block.entry_id,block]));
 for(const visit of plan?.items||[]){
   const id=acquisitionTargetId(visit);
   if(!groups.has(id))groups.set(id,{id,targetId:visit.target_id,visits:[],requested:0,allocated:0});
   const objective=groups.get(id),block=blocks.get(visit.id);
   objective.visits.push(visit);
   objective.requested+=visitGoalSeconds(visit);
   if(block)objective.allocated+=(Date.parse(block.end_utc)-Date.parse(block.start_utc))/1000;
 }
 return [...groups.values()];
}

export function visitSettingsLabel(item) {
 const filter={ircut:'IR/CUT',lp:'LP'}[item.capture?.filter];
 return [filter,item.capture?.seconds&&item.capture.seconds+' s',
   item.assignment&&ASSIGNMENTS[item.assignment.device_ref]?.cameras[item.assignment.camera_ref]].filter(Boolean).join(' · ')||'Settings chosen at capture';
}

export function acquisitionField(target) {
 return target&&[target.id,target.ra_hours,target.dec_degrees,target.frame];
}

export function observeVisitHref(plan,item) {
 return '/observe?'+new URLSearchParams({plan:plan.id,entry:item.id,target:item.target_id});
}

export function acceptedVisits(plan,snapshot,getTarget) {
 const result=new Map();
 if(!plan||snapshot?.operating_context?.mode!=='simulator')return result;
 const visits=new Map(plan.items.map(item=>[item.id,item]));
 const used=new Set();
 const sessions=(snapshot.recorded_history||[]).filter(row=>row.source==='synthetic_fixture');
 if(snapshot.source==='simulator'&&snapshot.plan_visit?.session===snapshot.id)
   sessions.push({id:snapshot.id,plan_visit:snapshot.plan_visit,stats:snapshot.stats,
     outcome:snapshot.recorded_outcome||snapshot.phase});
 for(const {id,plan_visit:link,stats,outcome} of sessions){
   if(!id||used.has(id)||link?.session!==id||link.plan!==plan.id||link.mode!=='simulator')continue;
   const visit=visits.get(link.entry),field=visit&&acquisitionField(getTarget(acquisitionTargetId(visit)));
   if(!field||JSON.stringify(field)!==JSON.stringify(link.field)||
      (visit.capture?.filter&&visit.capture.filter!==link.filter)||
      (visit.capture?.seconds&&visit.capture.seconds!==link.seconds)||
      !Number.isFinite(stats?.integration_seconds)||stats.integration_seconds<0||
      !Number.isInteger(stats.accepted)||stats.accepted<0)continue;
   used.add(id);
   const credit=result.get(visit.id)||{seconds:0,frames:0,outcome};
   if(snapshot.busy&&id===snapshot.id)credit.outcome=outcome;
   credit.seconds+=stats.integration_seconds;
   credit.frames+=stats.accepted;
   result.set(visit.id,credit);
 }
 return result;
}

export function appendVisit(plan,source,minutes) {
 if(!Number.isInteger(minutes)||minutes<1||minutes>720)fail('Enter a visit goal from 1 to 720 whole minutes.');
 if(!plan||!source||!plan.items.some(item=>item.id===source.id))fail('This visit changed. Reopen the observing objective.');
 const visit={...structuredClone(source),id:newId(),duration_minutes:minutes,notes:''};
 delete visit.visit_revision;
 delete visit.wall_budget;
 delete visit.integration_goal_seconds;
 plan.items.splice(plan.items.indexOf(source)+1,0,visit);
 return visit;
}

export function splitVisitGoals(item, firstMinutes) {
 if(!item||!Number.isInteger(firstMinutes)||firstMinutes<1||firstMinutes>=item.duration_minutes)
   fail('Both visits must retain at least one whole minute.');
 const secondMinutes=item.duration_minutes-firstMinutes;
 if(!item.wall_budget)return [firstMinutes*60,secondMinutes*60];
 const sub=acquisitionCadence('live',item.capture?.seconds).sub;
 const total=visitGoalSeconds(item);
 const first=Math.min(visitFrameCapacity(item,firstMinutes*60),total-sub);
 const second=total-first;
 if(first<sub||second>visitFrameCapacity(item,secondMinutes*60))
   fail('These wall reservations cannot fit the reviewed goal in two visits. Choose a different split or reassess the programme.');
 return [first,second];
}

export function splitVisit(plan,entry,firstMinutes) {
 const item=plan?.items.find(candidate=>candidate.id===entry);
 const [firstGoal,secondGoal]=splitVisitGoals(item,firstMinutes);
 const second=appendVisit(plan,item,item.duration_minutes-firstMinutes);
 item.duration_minutes=firstMinutes;
 if(item.wall_budget){
   item.integration_goal_seconds=firstGoal;
   second.wall_budget=true;
   second.integration_goal_seconds=secondGoal;
 }
 return second;
}

export function appendTarget(state,target,catalogue){
 let plan=state.plans.find(p=>p.id===state.selected_plan_id);
 if(!plan&&!state.plans.length){plan={id:newId(),name:'My first night',site_id:null,items:[]};state.plans.push(plan);state.selected_plan_id=plan.id;}
 if(!plan)throw Error('Choose which existing plan should receive this target.');
 const item=newPlanItem(target.id,30,catalogue);
 if(target.id.startsWith('previous:'))fail('Choose the composition in Mission Control to add a historical-centre visit.');
 if(observingObjectives(plan).some(group=>group.id===acquisitionTargetId(item)))
   fail('This composition is already in the plan. Choose Add visit on its Mission Control card.');
 plan.items.push(item);
}

export function validateCatalogue(data) {
  if (data?.schema_version !== 1 || data.provenance?.licence !== 'CC-BY-SA-4.0'
      || !list(data.targets, 100) || data.targets.length === 0) fail('Invalid local catalogue.');
  const ids = new Set();
  for (const t of data.targets) {
    if (!/^NGC\d{4}$/.test(t.id) || ids.has(t.id) || !string(t.name, 100, true)
        || !Array.isArray(t.identifiers) || !t.identifiers.length || !t.identifiers.every(v => string(v, 40, true))
        || !Array.isArray(t.aliases) || !t.aliases.every(v => string(v, 100, true))
        || !string(t.type, 20, true) || t.frame !== 'J2000'
        || !Number.isFinite(t.ra_hours) || t.ra_hours < 0 || t.ra_hours >= 24
        || !Number.isFinite(t.dec_degrees) || Math.abs(t.dec_degrees) > 90
        || !string(t.ra_sexagesimal, 20, true) || !string(t.dec_sexagesimal, 20, true)) fail('Invalid target record in local catalogue.');
    ids.add(t.id);
  }
  return data.targets;
}

export function validateSite(site) {
  if (!(exact(site, ['id', 'name', 'latitude', 'longitude', 'timezone']) || exact(site, ['id', 'name', 'latitude', 'longitude', 'timezone', 'elevation_m'])) || !uuid(site.id)
      || (Object.hasOwn(site,'elevation_m') && (!Number.isFinite(site.elevation_m)||site.elevation_m < -500||site.elevation_m > 9000))
      || !string(site.name, 80, true) || !Number.isFinite(site.latitude) || Math.abs(site.latitude) > 90
      || !Number.isFinite(site.longitude) || Math.abs(site.longitude) > 180
      || !string(site.timezone, 80, true)) fail('Site needs a name, latitude −90…90, longitude −180…180 and a valid timezone.');
  if (!hasSiteZone(site.timezone)) { fail('Timezone is not recognized. Use an IANA name such as America/Regina or UTC.'); }
  return site;
}

export function validateAssignment(value) {
  if (value === null) return value;
  if (!exact(value, ['device_ref', 'camera_ref']) || !Object.hasOwn(ASSIGNMENTS, value.device_ref)
      || !Object.hasOwn(ASSIGNMENTS[value.device_ref].cameras, value.camera_ref)) {
    fail('Assignment must reference a known simulated device and available camera.');
  }
  return value;
}

export function validateState(state, catalogue) {
  if (!exact(state, ['schema_version', 'revision', 'sites', 'plans', 'favourites', 'selected_plan_id'])
      || state.schema_version !== 1 || !Number.isSafeInteger(state.revision) || state.revision < 0
      || !list(state.sites, 30) || !list(state.plans, 30) || !uniqueIds(state.sites) || !uniqueIds(state.plans)
      || !list(state.favourites, catalogue.length)) fail('Unsupported or invalid planner schema. Existing saved data has not been replaced.');
  const targetIds = new Set(catalogue.map(t => t.id));
  const hasTarget = id => targetIds.has(id) || !!catalogue.hasPackedTarget?.(id);
  state.sites.forEach(validateSite);
  const siteIds = new Set(state.sites.map(s => s.id));
  const itemIds = [];
  for (const plan of state.plans) {
    if (!(exact(plan, ['id', 'name', 'site_id', 'items']) || exact(plan, ['id', 'name', 'site_id', 'items', 'schedule'])) || !string(plan.name, 100, true)
        || !(plan.site_id === null || siteIds.has(plan.site_id)) || !list(plan.items, 100) || !uniqueIds(plan.items)) fail('Invalid plan or site reference.');
    if(Object.hasOwn(plan,'schedule'))validateSchedule(plan.schedule,plan.items);
    for (const item of plan.items) {
      const itemFields=['id','target_id','duration_minutes','notes','assignment'];
      if (Object.hasOwn(item,'catalogue_centre'))itemFields.push('catalogue_centre');
      if (Object.hasOwn(item,'capture'))itemFields.push('capture');
      if (Object.hasOwn(item,'visit_revision'))itemFields.push('visit_revision');
      if (item.wall_budget===true)itemFields.push('wall_budget');
      if (item.wall_budget===true && Object.hasOwn(item,'integration_goal_seconds'))
        itemFields.push('integration_goal_seconds');
      if (!exact(item,itemFields) || (Object.hasOwn(item,'catalogue_centre')&&
          (!catalogue.previousCentreIds?.has(item.target_id)||!['previous','current'].includes(item.catalogue_centre))) ||
          (Object.hasOwn(item,'visit_revision')&&!uuid(item.visit_revision)) ||
          (Object.hasOwn(item,'capture')&&(!exact(item.capture,['filter','seconds'])||
            ![null,'ircut','lp'].includes(item.capture.filter)||![null,10,20,30,60].includes(item.capture.seconds))) || !hasTarget(item.target_id)
          || !Number.isInteger(item.duration_minutes) || item.duration_minutes < 1 || item.duration_minutes > 720
          || !string(item.notes, 2000)) fail('Plan items need a catalogue target, 1–720 whole minutes and notes up to 2000 characters.');
      if (Object.hasOwn(item,'integration_goal_seconds')) {
        const goal=item.integration_goal_seconds, sub=acquisitionCadence('live',item.capture?.seconds).sub;
        if (!Number.isSafeInteger(goal)||goal<sub||goal%sub||goal>visitFrameCapacity(item,item.duration_minutes*60))
          fail('The planned exposure and wall reservation must fit the reviewed integration goal. Reassess the programme to change the goal.');
      }
      validateAssignment(item.assignment);
      itemIds.push(item.id);
    }
  }
  if (new Set(itemIds).size !== itemIds.length || new Set(state.favourites).size !== state.favourites.length
      || !state.favourites.every(hasTarget)
      || !(state.selected_plan_id === null || state.plans.some(p => p.id === state.selected_plan_id))) fail('Invalid or duplicate planner references.');
  if (new TextEncoder().encode(JSON.stringify(portablePlanState(state))).length > 200000) fail('Planner workspace exceeds the 200 kB local limit.');
  return state;
}

export function migrateState(input, catalogue) {
  if (input?.schema_version === 0) {
    // Only this explicit legacy shape is understood; migration is in memory first.
    if (!exact(input, ['schema_version', 'sites', 'plans', 'favourites', 'selected_plan_id'])) fail('Unrecognized legacy planner schema.');
    input = {...input, schema_version: 1, revision: 0};
  }
  validateState(input, catalogue);
  for(const plan of input.plans)for(const item of plan.items){
    if(!Object.hasOwn(item,'catalogue_centre')&&catalogue.previousCentreIds?.has(item.target_id))item.catalogue_centre='previous';
  }
  return input;
}

export function exportJSON(state, catalogue, includeSites = false) {
  const copy = portablePlanState(validateState(state, catalogue));
  if (!includeSites) {
    copy.sites = [];
    copy.plans.forEach(plan => { plan.site_id = null;if(plan.schedule)plan.schedule.context.site=null; });
  }
  copy.revision = 0;
  return JSON.stringify({format: FORMAT, schema_version: 1, data: copy});
}

export function importJSON(text, catalogue) {
  if (typeof text !== 'string' || new TextEncoder().encode(text).length > 262144) fail('Import is limited to 256 KiB.');
  let parsed;
  try { parsed = JSON.parse(text); } catch { fail('The file is not valid JSON.'); }
  if (!exact(parsed, ['format', 'schema_version', 'data']) || parsed.format !== FORMAT || parsed.schema_version !== 1) fail('This is not a supported Asterielle planner export.');
  return structuredClone(migrateState(parsed.data, catalogue));
}

export function mergeImport(current, imported, catalogue) {
  const next = structuredClone(validateState(current, catalogue));
  const incoming = structuredClone(validateState(imported, catalogue));
  const sites = new Map();
  for (const site of incoming.sites) {
    const id = newId(); sites.set(site.id, id); next.sites.push({...site, id});
  }
  for (const plan of incoming.plans) {
    const id = newId();
    const entries=new Map(plan.items.map(item=>[item.id,newId()]));
    next.plans.push({...plan, id, site_id: sites.get(plan.site_id) ?? null,
      items: plan.items.map(item => {
        const copy = {...item, id: entries.get(item.id)};
        delete copy.visit_revision;
        return copy;
      }),
      ...(plan.schedule?{schedule:{...plan.schedule,blocks:plan.schedule.blocks.map(block=>({...block,entry_id:entries.get(block.entry_id)}))}}:{})});
    next.selected_plan_id = id;
  }
  next.favourites = [...new Set([...next.favourites, ...incoming.favourites])];
  return validateState(next, catalogue);
}

export function createStore(storage, catalogue) {
  let raw, state, writable = true, problem = '';
  try {
    raw = storage.getItem(STORAGE_KEY);
    state = raw === null ? emptyState() : migrateState(JSON.parse(raw), catalogue);
    if (raw !== null && JSON.parse(raw).schema_version === 0) {
      storage.setItem(BACKUP_KEY, raw); // Retain original before any migration write.
      const migrated = JSON.stringify(portablePlanState(state));
      storage.setItem(STORAGE_KEY, migrated);
      raw = migrated;
    }
  } catch (error) {
    state = emptyState(); writable = false;
    problem = `Saved planner data could not be opened safely: ${error.message}. Storage is read-only; export/recover the original data before continuing.`;
  }
  function prepare(next) {
    if (!writable) fail(problem);
    const candidate = structuredClone(next);
    if (state.revision >= Number.MAX_SAFE_INTEGER) fail('Planner revision limit reached. Export before continuing.');
    if (!Number.isSafeInteger(candidate?.revision) || candidate.revision < 0) fail('Invalid planner revision.');
    candidate.revision = state.revision + 1;
    validateState(candidate, catalogue);
    return candidate;
  }
  return {
    get state() { return structuredClone(state); },
    get writable() { return writable; },
    newItem(targetId, minutes) { return newPlanItem(targetId, minutes, catalogue); },
    get problem() { return problem; },
    original() { return raw; },
    prepare,
    save(next) {
      const candidate = prepare(next);
      const encoded = JSON.stringify(portablePlanState(candidate));
      try {
        if (storage.getItem(STORAGE_KEY) !== raw) fail('Planner changed in another tab. Reload before editing; no data was overwritten.');
        // Individual localStorage writes are atomic. Backup failure prevents replacement.
        if (raw !== null) storage.setItem(BACKUP_KEY, raw);
        storage.setItem(STORAGE_KEY, encoded);
      } catch (error) {
        writable = false; problem = `Local save failed: ${error.message}. Previous saved state retained.`; fail(problem);
      }
      state = candidate; raw = encoded;
      return structuredClone(state);
    },
  };
}

// Compact library identity manifest; planner schema and old target IDs are unchanged.
export function validateLibraryManifest(data) {
  if (data?.schema_version !== 1 || !list(data.target_ids, 50000) || !data.target_ids.length
      || !data.target_ids.every(id => string(id, 100, true))
      || new Set(data.target_ids).size !== data.target_ids.length) fail('Invalid library identity manifest.');
  const ranges = data.hyg_id_ranges ?? [];
  if (!Array.isArray(ranges) || ranges.length > 10000 || ranges.some((r, i) =>
      !Array.isArray(r) || r.length !== 2 || !r.every(Number.isSafeInteger) ||
      r[0] <= (ranges[i-1]?.[1] ?? 0) || r[1] < r[0])) fail('Invalid stellar identity ranges.');
  const targets = data.target_ids.map(id => ({id}));
  targets.total = Number.isSafeInteger(data.total) ? data.total : targets.length;
  const previous=data.previous_centre_ids??[];
  if(!list(previous,1000)||previous.some(id=>!data.target_ids.includes(id)))fail('Invalid previous acquisition references.');
  targets.previousCentreIds=new Set(previous);
  const preserved=data.preserved_centre_ids??[];
  if(!list(preserved,1000)||preserved.some(id=>!targets.previousCentreIds.has(id)))fail('Invalid preserved acquisition references.');
  targets.preservedCentreIds=new Set(preserved);
  const fields = data.field_ids ?? [];
  if (!list(fields, 2000) || !fields.every(id => typeof id === 'string' && /^FIELD:[a-f0-9]{32}$/.test(id))
      || new Set(fields).size !== fields.length) fail('Invalid saved field references.');
  const savedFields = new Set(fields);
  targets.hasPackedTarget = id => {
    if (savedFields.has(id)) return true;
    const match = typeof id === 'string' && /^HYG:([1-9][0-9]*)$/.exec(id);
    return !!match && ranges.some(([start, end]) => Number(match[1]) >= start && Number(match[1]) <= end);
  };
  return targets;
}

// Presentation only. Stored durations and exposure precision are unchanged.
export function formatDuration(seconds){
 if(!Number.isFinite(seconds)||seconds<0)return 'Unavailable';
 const milliseconds=Math.round(seconds*1000);
 const h=Math.floor(milliseconds/3600000),m=Math.floor(milliseconds/60000)%60,s=(milliseconds%60000)/1000;
 return [h?`${h} h`:'',m?`${m} min`:'',s||!h&&!m?`${s} s`:''].filter(Boolean).join(' ');
}

export function configuredPlanningSite(config) {
  return config?.sites.find(site=>site.id===config.active_site_id)??null;
}

export function planningSiteSelection(plan, sites, configured, virtual=null) {
  if(virtual)return {source:'holodeck',site:virtual};
  if(plan?.site_id)return {source:'alternative',site:sites.find(site=>site.id===plan.site_id)??null};
  return {source:'configured',site:configured};
}

export function planningSiteIdentity(site) {
  return site ? [site.id,site.latitude,site.longitude,site.elevation_m??0,site.timezone,site.simulation_site??null] : null;
}

export function planningSiteLabel(site,source) {
  const kind=source==='configured'?'Configured default':source==='alternative'?'Saved alternative':'Holodeck';
  return `${kind} · ${site.name} · ${site.timezone} · ${site.latitude}°, ${site.longitude}° · ${site.elevation_m??0} m`;
}

// Browser-local planning context only. Never execution permission or device state.
export const WINDOW_KEY='openseestar.observing-windows.v1';
export const windowIntentKey=(id,site)=>id&&site?.simulation_site?id+'@holodeck:'+site.simulation_site:id;
const signature=site=>JSON.stringify(planningSiteIdentity(site));
function windows(){try{const raw=localStorage.getItem(WINDOW_KEY);if(raw?.length>200000)return {};const v=JSON.parse(raw);return v?.version===1&&v.plans&&typeof v.plans==='object'?v.plans:{};}catch{return {};}}
export const hasWindowIntent=planId=>Object.hasOwn(windows(),planId);
function windowRecord(planId,site){
 const value=windows()[planId];
 if(!value)return null;
 // Older saves serialized the complete site. Compare its physical identity.
 try{
  const stored=JSON.parse(value.site);
  return (Array.isArray(stored)?JSON.stringify(stored):signature(stored))===signature(site)?value:null;
 }catch{return null;}
}
export function readWindowIntent(planId,site){
 const intent=windowRecord(planId,site)?.intent;
 return intent&&typeof intent==='object'?intent:null;
}
export const OBSERVING_DIRECTIONS=Object.freeze(['N','NE','E','SE','S','SW','W','NW']);
export const DEFAULT_OBSERVING_CONSTRAINTS=Object.freeze({minimum_altitude:30,sectors:OBSERVING_DIRECTIONS});
export function readWindowConstraints(planId,site){
 const value=windowRecord(planId,site)?.constraints;
 if(!value||!Number.isFinite(value.minimum_altitude)||value.minimum_altitude<0||value.minimum_altitude>90||
    !Array.isArray(value.sectors)||new Set(value.sectors).size!==value.sectors.length||
    !value.sectors.every(s=>OBSERVING_DIRECTIONS.includes(s)))return null;
 return value;
}
export function saveWindowIntent(planId,site,intent,constraints=readWindowConstraints(planId,site)){
 if(!planId)return false;
 try{
  const plans=windows();
  const next={site:signature(site),intent,...(constraints?{constraints}:{})};
  if(JSON.stringify(plans[planId])===JSON.stringify(next))return true;
  plans[planId]=next;
  localStorage.setItem(WINDOW_KEY,JSON.stringify({version:1,plans:Object.fromEntries(Object.entries(plans).slice(-30))}));
  return true;
 }catch{return false;}
}
export function captureHref(plan,item){return '/imaging?plan='+encodeURIComponent(plan.id)+'&entry='+encodeURIComponent(item.id)+'&target='+encodeURIComponent(item.target_id)+'#capture';}
export function windowSummary(window,minutes){
 if(!window||!Number.isFinite(window.duration_minutes))return 'Observing window unavailable. Set a site and window in the originating plan; no target time was shortened.';
 return `${formatDuration(window.duration_minutes*60)} elapsed observing window · ${window.timezone}. ${minutes>window.duration_minutes?'Advisory: target integration exceeds this window. Your goal is unchanged.':'Integration is exposure-only; settling, downloads, darkness and obstruction constraints need separate review.'}`;
}
export async function loadPlanContext(api,params,{resolveWindow=true}={}){
 const catalogue=validateLibraryManifest(await api('/api/catalogue/v1/manifest'));
 const store=createStore(localStorage,catalogue);
 const state=store.state,plan=state.plans.find(p=>p.id===params.get('plan')),item=plan?.items.find(i=>i.id===params.get('entry'));
 if(!item||params.get('target')&&params.get('target')!==item.target_id)throw Error('The exact plan entry is missing or changed. Return to the plan and choose it again');
 if(missingPreviousCentre(catalogue,item))throw Error(MISSING_PREVIOUS_CENTRE);
 if(!resolveWindow)return {plan,item};
 let site=state.sites.find(s=>s.id===plan.site_id)||null;
 if(!site)try{const data=await api('/api/settings/v1');site=data.config?.sites?.find(s=>s.id===data.config.active_site_id)||null;}catch{}
 const intent=readWindowIntent(plan.id,site);let window=null;
 if(intent&&site)try{
  const response=await fetch('/api/visibility/v1/window',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({site:{latitude:site.latitude,longitude:site.longitude,timezone:site.timezone,...(site.elevation_m===undefined?{}:{elevation_m:site.elevation_m})},window:intent}),signal:AbortSignal.timeout(10000)});
  const data=await response.json();if(response.ok&&data.source==='calculated'&&data.physical_control===false)window=data;
 }catch{/* Missing calculation never implies a usable observing window. */}
 return {plan,item,window,allocation:plan.schedule?.blocks.find(b=>b.entry_id===item.id)||null};
}


export function scheduleContext(site,start,end,constraints){
 const iso=value=>new Date(value).toISOString();
 return {site:{latitude:site.latitude,longitude:site.longitude,timezone:site.timezone,
   ...(site.elevation_m===undefined?{}:{elevation_m:site.elevation_m})},
   start_utc:iso(start),end_utc:iso(end),minimum_altitude:constraints.minimum_altitude,sectors:constraints.sectors};
}

// The chart belongs to the resolved window. Existing blocks keep their own
// site until the observer reviews and shifts them to that window.
export function scheduleZones(windowContext, allocationContext){
 const allocation=allocationContext?.site?.timezone??'UTC';
 return {axis:windowContext?.site?.timezone??allocation,allocation};
}

// Schedule blocks are proposals. They do not issue telescope commands.
export function validateSchedule(schedule,items){
 const iso=value=>typeof value==='string'&&/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,3})?Z$/.test(value)&&Number.isFinite(Date.parse(value));
 const c=schedule?.context;
 if(!exact(schedule,['version','context','blocks'])||schedule.version!==1||!exact(c,['site','start_utc','end_utc','minimum_altitude','sectors'])||!iso(c.start_utc)||!iso(c.end_utc)||Date.parse(c.end_utc)<=Date.parse(c.start_utc)||Date.parse(c.end_utc)-Date.parse(c.start_utc)>2880*60000||!Number.isFinite(c.minimum_altitude)||c.minimum_altitude<0||c.minimum_altitude>90||!list(c.sectors,8)||new Set(c.sectors).size!==c.sectors.length||c.sectors.some(s=>!['N','NE','E','SE','S','SW','W','NW'].includes(s))||!list(schedule.blocks,100))fail('Invalid proposed schedule context.');
 if(c.site!==null){if(!object(c.site)||Object.keys(c.site).some(k=>!['latitude','longitude','timezone','elevation_m'].includes(k))||!Number.isFinite(c.site.latitude)||Math.abs(c.site.latitude)>90||!Number.isFinite(c.site.longitude)||Math.abs(c.site.longitude)>180||!string(c.site.timezone,80,true)||('elevation_m'in c.site&&(!Number.isFinite(c.site.elevation_m)||c.site.elevation_m< -500||c.site.elevation_m>9000)))fail('Invalid schedule site binding.');if(!hasSiteZone(c.site.timezone))fail('Invalid schedule timezone.');}
 const ids=new Set(items.map(i=>i.id)),used=new Set();
 for(const b of schedule.blocks){if(!exact(b,['entry_id','start_utc','end_utc'])||!ids.has(b.entry_id)||used.has(b.entry_id)||!iso(b.start_utc)||!iso(b.end_utc)||Date.parse(b.end_utc)-Date.parse(b.start_utc)<60000||Date.parse(b.end_utc)-Date.parse(b.start_utc)>2880*60000)fail('Invalid schedule block or plan-entry reference.');used.add(b.entry_id);}
 const problems=scheduleConflicts(schedule);
 if(problems.length)fail('Proposed schedule has overlapping or out-of-window blocks.');
 return schedule;
}
export function scheduleConflicts(schedule){
 const blocks=[...schedule.blocks].sort((a,b)=>Date.parse(a.start_utc)-Date.parse(b.start_utc)),errors=[];
 for(let i=0;i<blocks.length;i++){const a=blocks[i],start=Date.parse(a.start_utc),end=Date.parse(a.end_utc);
  if(start<Date.parse(schedule.context.start_utc)||end>Date.parse(schedule.context.end_utc))errors.push({kind:'outside_window',entries:[a.entry_id]});
  for(let j=i+1;j<blocks.length&&Date.parse(blocks[j].start_utc)<end;j++)errors.push({kind:'overlap',entries:[a.entry_id,blocks[j].entry_id]});
 }return errors;
}
export function scheduleGaps(schedule){
 const start=Date.parse(schedule.context.start_utc),end=Date.parse(schedule.context.end_utc),gaps=[];let cursor=start;
 for(const b of [...schedule.blocks].sort((a,b)=>Date.parse(a.start_utc)-Date.parse(b.start_utc))){const a=Math.max(start,Date.parse(b.start_utc)),z=Math.min(end,Date.parse(b.end_utc));if(z<=a)continue;if(a>cursor)gaps.push([cursor,a]);cursor=Math.max(cursor,z);}
 if(cursor<end)gaps.push([cursor,end]);return gaps;
}
export function intersectIntervals(a,b){const out=[];for(const x of a)for(const y of b){const start=Math.max(x[0],y[0]),end=Math.min(x[1],y[1]);if(end>start)out.push([start,end]);}return out;}
export function continuousIntervals(intervals) {
 const merged=[];
 for(const [start,end] of [...intervals].sort((a,b)=>a[0]-b[0])){
  const prior=merged.at(-1);
  if(prior&&start<=prior[1])prior[1]=Math.max(prior[1],end);
  else merged.push([start,end]);
 }
 return merged;
}

function scheduleMicroseconds(stamp) {
 const millis=Date.parse(stamp);
 const fraction=stamp?.match(/\.(\d{1,6})(?:Z|\+00:00)$/)?.[1]||'';
 const value=millis*1000+Number(fraction.padEnd(6,'0').slice(3));
 if(!Number.isSafeInteger(value)||!/(?:Z|\+00:00)$/.test(stamp))fail('invalid_boundary');
 return value;
}

// A schedule may start on or after the original instant.
export function scheduleStart(stamp) {
 return Math.ceil(scheduleMicroseconds(stamp)/1000);
}

// The calculator emits microseconds, but schedules can store only milliseconds.
// Merge touching intervals at full precision before rounding either boundary.
export function scheduleIntervals(rows) {
 if(!Array.isArray(rows))fail('missing_intervals');
 const spans=rows.map(row=>[scheduleMicroseconds(row.start.utc),scheduleMicroseconds(row.end.utc)]);
 if(spans.some(([a,b])=>a>b))fail('reversed_interval');
 return continuousIntervals(spans).map(([a,b])=>[Math.ceil(a/1000),Math.floor(b/1000)]).filter(([a,b])=>b>a);
}

// These inputs are the qualified calculator's UTC boundaries in milliseconds.
export function reviewAcquisitionWindow(schedule, entry, start, end, {opportunity, darkness, visibility, skyline, weather}) {
 const window=[Date.parse(schedule.context.start_utc),Date.parse(schedule.context.end_utc)];
 const otherBlocks=schedule.blocks.filter(block=>block.entry_id!==entry);
 const overlap=otherBlocks.filter(block=>Date.parse(block.start_utc)<end&&Date.parse(block.end_utc)>start);
 const contains=rows=>continuousIntervals(rows).some(([a,b])=>a<=start&&end<=b);
 const checks=[
  ['window',[window]],['darkness',darkness],['altitude',visibility],['skyline',skyline],['opportunity',opportunity],['weather',weather],
 ];
 const issues=checks.filter(([,rows])=>rows&&!contains(rows)).map(([kind,rows])=>({kind,rows:continuousIntervals(rows)}));
 if(overlap.length)issues.unshift({kind:'overlap',blocks:overlap});
 if(!opportunity||!darkness)return {issues,unavailable:true,correction:null};
 if(!issues.length)return {issues,correction:null};

 const gaps=scheduleGaps({...schedule,blocks:otherBlocks});
 const allowed=[opportunity,darkness,visibility,skyline,weather].filter(Boolean);
 const usable=continuousIntervals(allowed.reduce(intersectIntervals,gaps));
 const requested=end-start;
 // Compare by retained duration first, then distance from the requested start.
 let correction=null;
 for(const [a,b] of usable){
  const duration=Math.min(requested,b-a);
  if(duration<60000)continue;
  const candidateStart=Math.min(Math.max(start,a),b-duration);
  const distance=Math.abs(candidateStart-start);
  if(!correction||duration>correction.duration||duration===correction.duration&&distance<Math.abs(correction.start-start)){
   correction={start:candidateStart,end:candidateStart+duration,duration};
  }
 }
 return {issues,correction,usable};
}
export function longestClearDarkSeconds(visibility, observing) {
 if(visibility?.opportunity)return visibility.opportunity.clearance==='unknown'?null:visibility.opportunity.longest_interval_seconds;
 const {resolved,solar}=observing;
 if(visibility?.obstruction?.profile_state!=='measured'||!resolved||solar?.status!=='calculated')return null;
 const start=Date.parse(resolved.start.utc),end=Date.parse(resolved.end.utc);
 if(start<Date.parse(solar.range_start.utc)||end>Date.parse(solar.range_end.utc))return null;
 const intervals=rows=>rows.map(i=>[Date.parse(i.start.utc),Date.parse(i.end.utc)]);
 const clear=intervals(visibility.obstruction.intervals.filter(i=>i.state==='clear'));
 const dark=intervals(solar.thresholds.astronomical.below_intervals);
 const opportunities=intersectIntervals(intersectIntervals(clear,dark),[[start,end]]);
 return Math.max(0,...opportunities.map(([a,b])=>(b-a)/1000));
}
export function repackSchedule(schedule,order){
 const copy=structuredClone(schedule),map=new Map(copy.blocks.map(b=>[b.entry_id,b]));let cursor=Math.min(...copy.blocks.map(b=>Date.parse(b.start_utc)));
 for(const id of order){const b=map.get(id);if(!b)continue;const duration=Date.parse(b.end_utc)-Date.parse(b.start_utc);b.start_utc=new Date(cursor).toISOString();cursor+=duration;b.end_utc=new Date(cursor).toISOString();}return copy;
}
