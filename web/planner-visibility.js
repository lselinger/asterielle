import {createSkyDome} from '/sky-dome.js';
// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
const {createWholeNight}=await import('/whole-night.js').catch(()=>({createWholeNight:()=>({sync(){}})}));
// A running older backend may not register the new optional assets until activation.
// Preserve the working planner during that interval rather than failing its imports.
const {createNightTimeline}=await import('/night-timeline.js').catch(()=>({createNightTimeline:()=>({sync(){},open(){const host=document.getElementById('target-night-timeline');host.hidden=false;host.textContent='Night timeline is unavailable in this running application. Reload after application activation; existing planning and capture configuration remain available.';host.scrollIntoView({block:'center'});}})}));
import {formatDuration,longestClearDarkSeconds,MISSING_PREVIOUS_CENTRE,readWindowConstraints,windowIntentKey,DEFAULT_OBSERVING_CONSTRAINTS,planningSiteIdentity} from '/planner-model.js';
import {createObservingWindow,requestVisibility} from '/planner-window.js';
import {createHorizon,skyDome} from '/planner-horizon.js';
import {createSurvey} from '/clear-horizon.js';
import {createPlannerWeather} from '/planner-weather.js';
// Presentation/controller only. Python supplies every astronomical quantity.
export function createVisibility({getSite, getSiteIdentity=()=>planningSiteIdentity(getSite()), refreshSite=()=>Promise.resolve(), getPlanId, getTargets, redraw, canSaveWindow=()=>true, getPlanWriteState, getPageState=()=>'ready',getRequestedMinutes=()=>null,getPlan=()=>null,getTarget=()=>null,saveSchedule=()=>false}) {
  const $ = id => document.getElementById(id);
  let darkness=null, darknessIntervals=null, planProjection=null;
  let results = new Map(), resultKey = '', generation = 0, busy = false, contextKey = '';
  let pending = null,autoTimer=null,lastAttempt='',calculationError='',constraintPlan=null;
  // Share the existing bounded astronomy worker; obsolete results are discarded, not raced.
  let astronomyTail=Promise.resolve();const queueAstronomy=job=>{const next=astronomyTail.catch(()=>{}).then(job);astronomyTail=next.catch(()=>{});return next;};
  const horizonUI=createHorizon({getSite,onChange:()=>invalidate()});
  const surveyUI=createSurvey({getSite,onChange:invalidate});
  const environmentalProfile=()=>surveyUI.profile()||horizonUI.profile();
  const surveyRequest=()=>({horizon:horizonUI.profile(),survey_revision:surveyUI.revision(),survey_scope:surveyUI.scope()});
  async function verifySite(){
    const expected=JSON.stringify(getSiteIdentity());
    await refreshSite();
    if(JSON.stringify(getSiteIdentity())!==expected)throw Error('Observing site changed. Review the site and calculate again.');
  }
  async function verifySurvey(){
    const expected=key();
    await verifySite();
    await surveyUI.verify(surveyUI.revision());
    if(key()!==expected)throw Error('Plan inputs changed. Refresh observing windows and review the plan again.');
  }
  const windowUI=createObservingWindow({getSite,getSiteIdentity,verifySite,getPlanId,canSave:canSaveWindow,queueAstronomy,onChange:()=>{redraw();controls();}});
  const weather=createPlannerWeather({getSite,getTarget,getGeometry:()=>planned()?.results,
    getWindow:()=>windowUI.snapshot().resolved,csrf:surveyUI.csrf,onChange:()=>{whole.sync();dome.sync();}});
  async function verifyPlanning(){
    const expected=JSON.stringify(weather.mode());
    await verifySurvey();
    await weather.verify();
    if(JSON.stringify(weather.mode())!==expected)throw Error('Weather inputs changed. Review Weather outlook and the draft again.');
  }
  const getConstraints=()=>({minimum_altitude:$('minimum-altitude').valueAsNumber,sectors:[...document.querySelectorAll('.compass input:checked')].map(n=>n.value)});
  const timeline=createNightTimeline({getSite,getSiteIdentity,getPlanId,verifySite,windowUI,queueAstronomy,getConstraints:()=>({minimum_altitude:$('minimum-altitude').valueAsNumber,sectors:[...document.querySelectorAll('.compass input:checked')].map(n=>n.value)}),surveyRequest,verifySurvey,refreshSurvey:surveyUI.refresh,rejectSurvey:surveyUI.rejectEvidence,openDome:link=>dome.open(link)});
  const whole=createWholeNight({
    getPlan,getSite,getTarget,saveSchedule,windowUI,getConstraints,getPlanWriteState,verifyPlanning,weather,
    getOptimizationProjection:()=>({projection:planned(),inputs:inputKey(plannedTargets())}),
    getGeometry:()=>planned()?.results??null,
    getCalculationState:()=>{
      const data=planned();
      return {ready:planScope()&&getPageState()==='ready'&&!$('refresh-solar').disabled,
        busy:planScope()&&busy,current:!!data,darkness:data?.darkness??null,
        darknessIntervals:data?.darknessIntervals??null,count:plannedTargets().length,
        evaluated:data?.results.size??0,calculated:data?[...data.results.values()].filter(row=>row.status==='calculated').length:0,
        error:planScope()&&lastAttempt===key()?calculationError:''};
    },
    calculate:refreshGeometry,openTarget:(...args)=>timeline.open(...args),
  });
  const dome=createSkyDome({
    context:()=>{
      const site=getSite(), window=windowUI.snapshot().resolved, plan=getPlan();
      const saved=plan?.schedule;
      const schedule=saved&&scheduleMatchesSite(saved.context,site)&&
        Date.parse(saved.context.start_utc)===Date.parse(window?.start?.utc)&&
        Date.parse(saved.context.end_utc)===Date.parse(window?.end?.utc)?saved:null;
      return {
        site, siteIdentity:getSiteIdentity(), scope:surveyUI.scope(), revision:surveyUI.revision(), csrf:surveyUI.csrf(),
        window, darkness:planned()?.darknessIntervals??(current()?darknessIntervals:null), schedule, visits:plan?.items,
        weatherAt:weather.statusAt,
        tracks:getTargets().map(target=>({target,data:(planScope()?planned()?.results:current()?results:null)?.get(target.id)}))
          .filter(row=>row.data?.status==='calculated'),
      };
    },
    refresh:refreshGeometry,verifySite,checkAuthority:async()=>{await refreshSite();await surveyUI.refresh();},rejectEvidence:surveyUI.rejectEvidence,openFrame:surveyUI.reviewFrame,
  });

  function session() {
    return {...windowUI.intent(),minimum_altitude:$('minimum-altitude').valueAsNumber,
      sectors:[...document.querySelectorAll('.compass input:checked')].map(n=>n.value)};
  }
  const plannedTargets=()=>[...new Set(getPlan()?.items.map(item=>item.target_id)||[])].map(getTarget).filter(Boolean);
  const inputKey = targets => JSON.stringify([getPlanId(),getSiteIdentity(),session(),[surveyUI.revision(),surveyUI.scope(),environmentalProfile()],
    targets.map(t=>[t.id,t.ra_hours,t.dec_degrees,t.frame]).sort()]);
  const key = () => JSON.stringify([planScope(),getPageState(),inputKey(getTargets())]);
  const planned=()=>surveyUI.revision()!==null&&windowUI.valid()&&planProjection?.inputs===inputKey(plannedTargets())?planProjection:null;
  const current = () => surveyUI.revision()!==null&&(resultKey === key() || planScope() && !!planned());
  function compassPaint() {
    document.querySelectorAll('.compass input').forEach(input=>{
      const sector=document.querySelector(`.radial-compass [data-direction="${input.value}"]`);
      if(sector){sector.dataset.checked=String(input.checked);sector.classList.toggle('keyboard-focus',input.matches(':focus-visible'));}
    });
  }
  function installCompass() {
    const svg=document.querySelector('.radial-compass'),ns=svg.namespaceURI;
    const point=(angle,r)=>{const a=(angle-90)*Math.PI/180;return [150+Math.cos(a)*r,150+Math.sin(a)*r];};
    const shape=(tag,attrs)=>{const e=document.createElementNS(ns,tag);for(const [k,v]of Object.entries(attrs))e.setAttribute(k,v);return e;};
    document.querySelectorAll('.compass input').forEach((input,i)=>{
      const angle=i*45,a=angle-21.7,b=angle+21.7,sector=shape('g',{'class':'compass-sector','data-direction':input.value});
      sector.append(shape('path',{d:`M${point(a,132)}A132 132 0 0 1 ${point(b,132)}L${point(b,45)}A45 45 0 0 0 ${point(a,45)}Z`}));
      const [x,y]=point(angle,94),label=shape('text',{x,y});label.textContent=input.value;sector.append(label);
      const [cx,cy]=point(angle,119);sector.append(shape('circle',{class:'compass-selection',cx,cy,r:2}));
      sector.addEventListener('click',()=>{input.focus({preventScroll:true});input.click();});svg.append(sector);
      input.addEventListener('focus',compassPaint);input.addEventListener('blur',compassPaint);
      input.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();input.click();}});
    });
    compassPaint();
  }
  function scheduleMatchesSite(context,site){
    return site&&context?.site&&JSON.stringify(planningSiteIdentity(site))===
      JSON.stringify(planningSiteIdentity({id:site.id,simulation_site:site.simulation_site,...context.site}));
  }
  const planScope=()=>document.body.dataset.task==='plan';
  function controls() {
    // Restore the selected saved plan's own constraints once, never overwrite edits.
    const binding=JSON.stringify([getPlanId(),getSiteIdentity()]);
    if(constraintPlan!==binding){
      constraintPlan=binding;
      const site=getSite(), schedule=getPlan()?.schedule?.context;
      const saved=(scheduleMatchesSite(schedule,site)?schedule:readWindowConstraints(windowIntentKey(getPlanId(),site),site))??DEFAULT_OBSERVING_CONSTRAINTS;
      $('minimum-altitude').value=saved.minimum_altitude;
      document.querySelectorAll('.compass input').forEach(input=>{input.checked=saved.sectors.includes(input.value);});
    }
    horizonUI.controls();
    surveyUI.controls();
    const warning=$('survey-planning-status');
    warning.hidden=surveyUI.revision()!==null;
    warning.textContent=surveyUI.problem()||'Checking the observatory obstruction survey…';
    compassPaint();
    windowUI.sync();weather.sync();timeline.sync();whole.sync();dome.sync();
    const site = getSite();
    for(const b of document.querySelectorAll('[data-calculate-visibility]'))b.textContent=planScope()?'Refresh observing windows':'Calculate visibility for this page';
    const context = key();
    if (contextKey && contextKey !== context) {
      if(busy)pending?.abort();else generation++;
      darkness=null;darknessIntervals=null;planProjection=null;
      results = new Map(); resultKey = '';
      $('visibility-status').textContent = 'Site, plan or targets changed. Calculate again; old results have been cleared.';
    }
    contextKey = context;
    $('visibility-site').textContent = site ? `${site.name} · ${site.timezone} · ${site.latitude.toFixed(3)}°, ${site.longitude.toFixed(3)}° · ${site.simulation_site?'virtual planning site':'configured coordinates'}` : 'Select or save an observing site for this plan.';
    document.querySelectorAll('[data-calculate-visibility]').forEach(button=>{button.disabled=getPageState()!=='ready'||busy||!windowUI.valid()||!getTargets().length;button.setAttribute('aria-busy',String(busy));});
    const available=getPageState()==='ready'&&windowUI.valid()&&current()&&[...results.values()].some(r=>r.status==='calculated');
    $('opportunity-sort').disabled = !available; $('opportunities-only').disabled = !available;
    $('clear-skyline-only').disabled=!available;
    if(!available){$('skyline-exclusions').textContent=$('clear-skyline-only').checked?'Calculate this page before filtering by confirmed environmental clearance.':'';$('skyline-excluded-details').hidden=true;}
    $('opportunity-filter-label').classList.toggle('is-disabled',!available);
    let help;
    if(getPageState()!=='ready')help=getPageState()==='unavailable'?'Catalogue page unavailable. Change the search to retry before calculating or ranking.':'Wait for this catalogue page to finish loading before calculating or ranking.';
    else if(!windowUI.valid())help='Sorting and qualifying-opportunity filtering are unavailable until a valid site/window is resolved and this target page is calculated.';
    else if(!getTargets().length)help='No targets on this page. Change the catalogue search or filters before calculating opportunities.';
    else if(available)help='Calculated: use Rank calculated targets to order this page, or show only qualifying windows. Other pages remain uncalculated. Clear + dark ranking requires a skyline or angular survey and known solar boundaries. Unknown intervals rank last. Geometry does not rate imaging quality or safety.';
    else if(busy)help='Calculating this page. Opportunity sorting and filtering will unlock when usable results arrive.';
    else if(current())help='No target on this page has a usable calculation. Check coordinate status and offline data limits.';
    else help='Ready to calculate. Choose Calculate visibility for this page beside the ranking controls to unlock ranking/filtering; other pages remain uncalculated.';
    if(planScope())help=busy?'Calculating the observing list locally…':!windowUI.valid()?'Choose a site and resolve the observing window; plan curves then calculate automatically.':available?'Calculated for this observing list. Review each target below; unknown obstruction clearance remains unknown.':'Plan curves calculate automatically. Refresh observing windows retries or updates geometry only; it never assigns telescope time.';
    if(planScope()&&getPageState()==='historical-unavailable'){
      help=MISSING_PREVIOUS_CENTRE;
      $('visibility-status').textContent=help;
    }
    if($('opportunity-help').textContent!==help)$('opportunity-help').textContent=help;
    if(surveyUI.revision()!==null&&planScope()&&getPageState()==='ready'&&windowUI.valid()&&!$('refresh-solar').disabled&&getTargets().length&&!busy&&!current()&&lastAttempt!==key()){
      const expected=key();clearTimeout(autoTimer);autoTimer=setTimeout(()=>{if(planScope()&&key()===expected&&!busy&&!current()&&lastAttempt!==expected)calculate();},250);
    }else if(!planScope()||busy||current()){clearTimeout(autoTimer);}
    document.dispatchEvent(new Event('asterielle:visibility-status'));

  }
  function invalidate() {
    if(busy)pending?.abort();else generation++;lastAttempt='';clearTimeout(autoTimer);calculationError=''; results = new Map(); resultKey = ''; planProjection=null;
    $('visibility-status').textContent = 'Inputs changed. Calculate again; old results have been cleared.';
    redraw(); controls();
  }
  const node = (tag,text,className) => {const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(className)n.className=className;return n;};
  const minutes = seconds => formatDuration(seconds);
  const local = value => value.local.slice(0,16).replace('T',' ')+' '+value.local.slice(-6);
  function summary(target,requestedMinutes=null) {
    if (!current()) return null;
    const r=(planScope()?planned()?.results:results)?.get(target.id); if (!r) return null;
    const box=node('div',undefined,'target-visibility');
    if (r.status !== 'calculated') {
      const labels={missing_coordinates:'Coordinates missing',uncertain_coordinates:'Coordinates / identification uncertain',frame_unverified:'Coordinate frame unverified',invalid_coordinates:'Coordinates invalid',offline_data_out_of_range:'Offline astronomy data unavailable for this date'};
      box.append(node('p',labels[r.status]??'Calculation unavailable','warning'));return box;
    }
    box.append(node('p',`${minutes(r.visibility_seconds)} qualifying · peak ${r.peak_altitude_degrees.toFixed(1)}° over session`),
      node('p',`Peak: ${local(r.peak_time)}`, 'small muted'),
      node('p',r.position_quality==='approximate_catalogue_position'?'Calculated · approximate catalogue centre':'Calculated · source position','small muted'));
    const obstruction=r.obstruction, opportunity=r.opportunity;
    if(opportunity){
      const context={unknown:'geometric estimate · skyline clearance unknown',simulated:'modelled Holodeck skyline',measured:'entered skyline',survey:obstruction?.survey_provenance==='controlled_fixture'?'controlled angular survey fixture':'entered angular survey'}[opportunity.clearance];
      box.append(node('p',`${getSite().name} · ${minutes(opportunity.integration_ceiling_seconds)} dark opportunity · ${minutes(opportunity.longest_interval_seconds)} longest continuous · ${context}`));
      if(opportunity.clearance==='survey'){
        const breakdown=node('details');breakdown.append(node('summary','Survey intervals and reasons'));
        const reasons=node('ul');
        for(const interval of obstruction.intervals) reasons.append(node('li',`${local(interval.start)} → ${local(interval.end)} · ${interval.state.replaceAll('_',' ')} · ${interval.reason.replaceAll('_',' ')}`));
        breakdown.append(reasons);box.append(breakdown);
      }
      const dark=node('details');dark.append(node('summary','Usable dark windows'));
      const rows=node('ul');
      for(const interval of opportunity.intervals)rows.append(node('li',`${local(interval.start)} → ${local(interval.end)} · ${minutes(interval.duration_seconds)}`));
      dark.append(opportunity.intervals.length?rows:node('p','No dark window meets the selected limits.'),node('p','Exposure-time ceiling before overhead or rejected frames. Weather and sky quality are unknown.','small muted'));
      box.append(dark);
    }
    if(!opportunity)box.append(node('p',obstruction&&obstruction.clear_seconds!==null?`${minutes(obstruction.clear_seconds)} above entered skyline · longest continuous ${minutes(obstruction.longest_clear_seconds)} · ${obstruction.profile_state.replaceAll('_',' ')}`:obstruction?`Physical obstruction clearance unknown · ${obstruction.profile_state.replaceAll('_',' ')}.`:'Physical obstruction clearance unknown · no skyline profile.','small'));
    const requested=requestedMinutes??getRequestedMinutes(target.id);
    const clearDark=longestClearDarkSeconds(r,windowUI.snapshot());
    if(!opportunity&&clearDark!==null)box.append(node('p',clearDark>0?
      `Longest continuous interval above the skyline in astronomical darkness: ${minutes(clearDark)}.`:
      'No continuous dark interval is established above the skyline.','small'));
    if(requested&&clearDark!==null)box.append(node('p',clearDark>=requested*60?
      'Integration goal fits this interval before overheads and rejected frames.':
      'Integration goal exceeds the confirmed clear, dark interval.','small'));

    if(requested&&obstruction&&clearDark===null)box.append(node('p',`${formatDuration(requested*60)} requested: ${obstruction.longest_clear_seconds>=requested*60?'fits one continuous calculated clear interval':'no sufficiently long continuous clear interval established'}. Exposure-only intent; overhead, darkness and device safety require separate review.`,'small'));
    const dome=node('details');dome.append(node('summary','Sky dome & obstruction clearance'));let drawn=false;
    dome.addEventListener('toggle',()=>{if(dome.open&&!drawn){drawn=true;dome.append(skyDome(r));
      if(obstruction){const intervals=node('ul');obstruction.intervals.forEach(i=>intervals.append(node('li',`${local(i.start)} → ${local(i.end)} · ${i.state.replaceAll('_',' ')} · ${minutes(i.duration_seconds)}`)));dome.append(intervals);}
    }});box.append(dome);
    const details=node('details');details.append(node('summary','Visibility intervals & sampled track'));
    if (!r.intervals.length) details.append(node('p','No interval satisfies both altitude and selected directions.','small muted'));
    const events=r.track_events||r.horizon_events||[];
    details.append(node('p',({above_throughout:'Above geometric horizon throughout this window.',below_throughout:'Below geometric horizon throughout this window.',crosses_horizon:'Crosses the geometric horizon.'})[r.horizon_state],'small muted'));
    const crossings=node('ul');
    for(const event of events)crossings.append(node('li',`${{rise:'Rise',set:'Set',transit:'Upper transit'}[event.kind]} · ${local(event)}`));
    if(events.length)details.append(crossings);
    const list=node('ul');r.intervals.forEach(i=>list.append(node('li',`${local(i.start)} → ${local(i.end)} · ${minutes(i.duration_seconds)}`)));details.append(list);
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');svg.setAttribute('viewBox','0 0 360 100');svg.setAttribute('role','img');svg.setAttribute('aria-label','Calculated altitude track from session start to end; horizontal line marks the geometric horizon.');svg.classList.add('altitude-track');
    const horizon=document.createElementNS(svg.namespaceURI,'line');for(const [k,v] of Object.entries({x1:0,x2:360,y1:50,y2:50,stroke:'currentColor'}))horizon.setAttribute(k,v);svg.append(horizon);
    const path=document.createElementNS(svg.namespaceURI,'polyline');path.setAttribute('points',r.samples.map((s,i)=>`${i/(r.samples.length-1)*360},${(90-s.altitude_degrees)/180*100}`).join(' '));path.setAttribute('fill','none');path.setAttribute('stroke','var(--accent)');path.setAttribute('stroke-width','2');svg.append(path);details.append(svg);
    const lunar=r.samples.length>0&&r.samples.every(s=>Number.isFinite(s.moon_altitude_degrees)&&Number.isFinite(s.moon_separation_degrees));
    if(lunar)details.append(node('p','Moon altitude and separation are calculated at the sample times. Separation is the angle between the target and the Moon.','small muted'));
    const scroller=node('div');scroller.style.overflowX='auto';scroller.tabIndex=0;scroller.setAttribute('role','region');scroller.setAttribute('aria-label','Visibility track samples');
    const table=node('table',undefined,'track-samples');const header=node('tr');
    ['Local time / offset','Alt °','Az °',...(lunar?['Moon alt °','Moon az °','Moon separation °','Moon lit %']:[])].forEach(t=>header.append(node('th',t)));table.append(header);
    const stride=Math.max(1,Math.ceil((r.samples.length-1)/8));r.samples.filter((s,i)=>i%stride===0||i===r.samples.length-1).forEach(s=>{
      const row=node('tr');[local(s),s.altitude_degrees.toFixed(1),s.azimuth_degrees===null?'Undefined (zenith)':s.azimuth_degrees.toFixed(1),
        ...(lunar?[s.moon_altitude_degrees.toFixed(1),s.moon_azimuth_degrees.toFixed(1),s.moon_separation_degrees.toFixed(1),(s.moon_illumination_fraction*100).toFixed(0)]:[])].forEach(t=>row.append(node('td',t)));table.append(row);
    });scroller.append(table);details.append(scroller);box.append(details);return box;
  }
  function order(targets) {
    controls(); if (!current()) return targets;
    const field=$('opportunity-sort').value;
    let selected=targets.filter(t=>(!$('opportunities-only').checked||(results.get(t.id)?.opportunity?.integration_ceiling_seconds??0)>0)&&(!$('clear-skyline-only').checked||(results.get(t.id)?.obstruction?.clear_seconds??0)>0));
    $('skyline-exclusions').textContent=$('clear-skyline-only').checked?`${targets.length-selected.length} targets excluded: no calculated interval above a valid measured skyline; unmeasured, invalid or obstructed targets do not pass.`:'';
    const excluded=$('clear-skyline-only').checked?targets.filter(t=>!selected.includes(t)):[];
    $('skyline-excluded-details').hidden=!excluded.length;$('skyline-excluded-targets').replaceChildren(...excluded.map(t=>{const r=results.get(t.id),o=r?.obstruction;return node('li',`${t.name}: ${!r?'not calculated':r.status!=='calculated'?r.status.replaceAll('_',' '):!o?'skyline unmeasured':o.profile_state!=='measured'?o.profile_state.replaceAll('_',' '):[...new Set(o.intervals.map(i=>i.state.replaceAll('_',' ')))].join(', ')}. No positive clear interval was established.`);}));
    if(field!=='catalogue'){
      const observing=windowUI.snapshot();
      const scores=new Map(selected.map(t=>{const r=results.get(t.id);return [t.id,field==='clear_dark'?longestClearDarkSeconds(r,observing):field==='dark_total'?r?.opportunity?.integration_ceiling_seconds:r?.[field]];}));
      selected=[...selected].sort((a,b)=>(scores.get(b.id)??-Infinity)-(scores.get(a.id)??-Infinity)||0);
    }
    return selected;
  }
  function requestGeometry(ids, site, observing, constraints, survey, signal, onBusy) {
    return requestVisibility('calculate',{site:{latitude:site.latitude,longitude:site.longitude,timezone:site.timezone,
      ...(site.elevation_m===undefined?{}:{elevation_m:site.elevation_m})},session:{...observing,
      minimum_altitude:constraints.minimum_altitude,sectors:constraints.sectors},...survey,target_ids:ids},signal,onBusy).catch(error=>{
      if(error.code==='survey_changed')surveyUI.rejectEvidence(survey.survey_revision,error,true);
      throw error;
    });
  }
  async function previewFields(ids) {
    const site=getSite();
    if(surveyUI.revision()===null)throw Error(surveyUI.problem()||'Check the observatory survey before calculating.');
    if(!site||!windowUI.valid())throw Error('Set an observing site and night window to check visibility.');
    const plan=getPlanId(), submitted=key(), constraints=session(), observing=windowUI.session(), horizon=surveyRequest();
    const fields=new Map(), signal=AbortSignal.timeout(60000);
    for(let offset=0;offset<ids.length;offset+=20){
      const value=await queueAstronomy(()=>requestGeometry(ids.slice(offset,offset+20),site,observing,constraints,horizon,signal));
      await verifySite();
      if(plan!==getPlanId()||key()!==submitted)throw Error('This night’s inputs changed. Check visibility again.');
      for(const target of value.targets)fields.set(target.id,target);
    }
    return fields;
  }
  async function calculate() {
    const site=getSite();if(getPageState()!=='ready'||busy||!site||!windowUI.valid()||surveyUI.revision()===null)return;
    controls();
    const submitted=key(), computingPlan=planScope(), inputs=inputKey(getTargets()), token=++generation;lastAttempt=submitted;calculationError='';clearTimeout(autoTimer);busy=true;pending=new AbortController();
    const controller=pending;const timeout=setTimeout(()=>controller.abort(),60000);controls();
    $('visibility-status').textContent='Calculating this page locally…';
    try {
      const all=[];let data;const ids=getTargets().map(t=>t.id);
      for(let offset=0;offset<ids.length;offset+=20){
      data=await queueAstronomy(async()=>{if(token!==generation||submitted!==key())return null;return requestGeometry(ids.slice(offset,offset+20),site,windowUI.session(),session(),surveyRequest(),controller.signal,()=>{
        if(token===generation&&submitted===key())$('visibility-status').textContent='Calculations are busy. Waiting to calculate target trajectories…';
      });});if(!data)return;
      await verifySite();
      if(controller.signal.aborted||token!==generation||submitted!==key())return;
      darknessIntervals=data.astronomical_darkness;
      darkness=darknessIntervals?.reduce((total,interval)=>total+(Date.parse(interval.end.utc)-Date.parse(interval.start.utc))/1000,0)??null;
      if(data.source!=='calculated'||data.physical_control!==false)throw new Error('Invalid calculation source');
      all.push(...data.targets);}
      results=new Map(all.map(t=>[t.id,t]));resultKey=submitted;
      if(computingPlan)planProjection={inputs,results,darkness,darknessIntervals};
      $('visibility-status').textContent=`Calculated geometry · IERS ${data.data_status} · data valid until ${data.data_valid_until_utc.slice(0,10)} UTC (exclusive). Catalogue centres are approximate. ${planScope()?'Results apply to this observing list; no execution.':'Sorting applies only to this catalogue page.'}`;
      redraw();
    }catch(error){if(token===generation&&submitted===key()){results=new Map();resultKey='';planProjection=null;calculationError=error.message;$('visibility-status').textContent=`Visibility unavailable: ${error.message}`;redraw();}}
    finally{clearTimeout(timeout);if(token===generation){busy=false;pending=null;controls();}}
  }
  async function refreshGeometry(){
    await refreshSite();
    await surveyUI.refresh();
    invalidate();
    await calculate();
  }
  function init() {
    installCompass();
    windowUI.init();
    void surveyUI.refresh();
    window.addEventListener('pagehide',()=>pending?.abort());
    $('refresh-solar').addEventListener('click',()=>{lastAttempt='';controls();});
    ['minimum-altitude'].forEach(id=>$(id).addEventListener('change',invalidate));
    document.querySelectorAll('.compass input').forEach(n=>n.addEventListener('change',invalidate));
    const directions=[...document.querySelectorAll('.compass input')];
    directions.forEach((n,index)=>n.addEventListener('keydown',event=>{
      if(!['ArrowUp','ArrowRight','ArrowDown','ArrowLeft'].includes(event.key))return;
      event.preventDefault();directions[(index+(['ArrowUp','ArrowRight'].includes(event.key)?1:7))%directions.length].focus();
    }));
    for(const [id,checked] of [['all-directions',true],['no-directions',false]])$(id).addEventListener('click',()=>{document.querySelectorAll('.compass input').forEach(n=>{n.checked=checked;});invalidate();});
    document.querySelectorAll('[data-calculate-visibility]').forEach(button=>button.addEventListener('click',refreshGeometry));
    ['opportunity-sort','opportunities-only','clear-skyline-only'].forEach(id=>$(id).addEventListener('change',redraw));controls();
  }
  return {wishInputs:()=>({...getConstraints(),horizon:horizonUI.profile(),limits:weather.preferences(),planWindow:windowUI.intent()}),
    surveyRevision:surveyUI.revision,wishCsrf:surveyUI.csrf,adoptWishWeather:weather.adopt,advisoryWeather:weather.advisory,selectEntry:id=>whole.selectEntry?.(id),syncSelection:id=>whole.syncSelection?.(id),focusTarget:id=>whole.focusTarget?.(id),
    hasDraft:()=>whole.hasDraft?.()??false,sharedChanged:()=>whole.sharedChanged?.(),
    // A visit-only edit can leave the complete geometry input key unchanged.
    // Keep that projection available. planned() rejects it when any input differs.
    reloadShared:()=>{constraintPlan=null;whole.reset?.();windowUI.reload();controls();},
    init,summary,order,controls,calculate,previewFields,progress:()=>({busy,valid:windowUI.valid(),current:current(),error:lastAttempt===key()?calculationError:''}),saveDraft:()=>whole.persistDraft(),discardDraft:()=>whole.discardDraft(),openTimeline:(...args)=>timeline.open(...args),windowMinutes:()=>windowUI.minutes()};
}
