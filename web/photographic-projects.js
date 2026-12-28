// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {projectContinueReason} from '/observatory-preferences.js';
import {formatDuration, newId, visitGoalSeconds, withPlanWrite} from '/planner-model.js';

const route = '/api/projects/v1';
const bands = {lp:'LP', ircut:'IR/CUT'};
const identifier = () => newId().replaceAll('-','');
const fieldLabel = goal => goal.panel ? 'Panel '+goal.panel : 'Single field';

function node(tag, text, className) {
  const result = document.createElement(tag);
  if (text !== undefined) result.textContent = text;
  if (className) result.className = className;
  return result;
}
function button(title, action) {
  const result = node('button',title);
  result.type = 'button';
  result.onclick = action;
  return result;
}
function link(title, url, params) {
  const item = node('a',title,'app-action');
  item.href = url+'?'+new URLSearchParams(params);
  return item;
}
function number(value, max, label, min=1) {
  const input = node('input');
  Object.assign(input,{type:'number',min,max,step:1,value});
  input.setAttribute('aria-label',label);
  return input;
}
function select(options, value) {
  const input = node('select');
  input.replaceChildren(...options.map(([key,label])=>new Option(label,key,key===value,key===value)));
  return input;
}
function labelled(title, input) {
  const label = node('label');
  label.append(title,input);
  return label;
}
function table(headings) {
  const result = node('table'), header=result.createTHead().insertRow();
  for (const heading of headings) {
    const cell=node('th',heading);
    cell.scope='col';
    header.append(cell);
  }
  return {table:result, body:result.createTBody()};
}
function cells(body, ...values) {
  const row=body.insertRow();
  const headings=[...body.parentElement.tHead.rows[0].cells];
  values.forEach((value,index)=>{
    const cell=row.insertCell();
    cell.dataset.label=headings[index].textContent;
    cell.append(value);
  });
  return row;
}
async function read(url, options) {
  let response;
  try{
    response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(12000),...options});
  }catch(error){
    if(error.name==='AbortError')throw error;
    throw Error(error.name==='TimeoutError'?'The observatory response timed out. Check the connection and retry.':
      'The browser could not reach this observatory. Check the connection or review certificate, then retry.');
  }
  if (!response.ok) {
    const error=await response.json().catch(()=>null);
    if(response.status===401)throw Error('Your session expired. Sign in again, then reopen the project to resume.');
    throw Object.assign(Error(error?.error||'Project service returned HTTP '+response.status+'. Retry when it is available.'),
      {code:error?.code});
  }
  return response.json();
}
export function getProject(params={}) {
  return read(route+'?'+new URLSearchParams(params));
}
export async function projectWrite(action,value,request=identifier(),admit) {
  const settings = await read('/api/settings/v1');
  admit?.(settings);
  return read(route,{...(/^(history|coverage)-/.test(action)?{signal:AbortSignal.timeout(120000)}:{}),method:'POST',headers:{'Content-Type':'application/json',
    'X-OpenSeestar-CSRF':settings.csrf_token},body:JSON.stringify({action,request,value})});
}

function dialog(title) {
  const modal=node('dialog',undefined,'photographic-project-dialog');
  const heading=node('h2',title), body=node('div'), status=node('p',undefined,'project-status');
  heading.id='project-heading-'+identifier();
  modal.setAttribute('aria-labelledby',heading.id);
  status.setAttribute('role','status');
  const close=button('Close',()=>modal.close());
  const top=node('header',undefined,'project-dialog-heading');
  top.append(heading,close);
  const trigger=document.activeElement;
  modal.append(top,body,status);
  document.body.append(modal);
  modal.onclose=()=>{modal.remove();if(trigger?.isConnected)trigger.focus();};
  modal.showModal();
  return {modal,heading,body,status,close};
}
function processing(ui, action, disabled=()=>false) {
  return async event=>{
    if (disabled()||ui.modal.getAttribute('aria-busy')==='true') return;
    const trigger=event.currentTarget;
    trigger.disabled=true;
    ui.modal.setAttribute('aria-busy','true');
    ui.status.textContent='Working…';
    try { await action();ui.status.textContent=''; }
    catch (error) { ui.status.textContent=error.message; }
    finally { trigger.disabled=disabled();ui.modal.removeAttribute('aria-busy'); }
  };
}

function goalEditor(ui, record, project, action, getReference, mode, show) {
  ui.heading.textContent={create:'Create project',edit:'Edit objectives',adopt:'Adopt saved revision'}[action];
  const name=node('input');
  name.value=project?.name??record.name;
  name.maxLength=100;
  name.required=true;
  const reference=getReference();
  const effectiveMode=project?.mode??mode;
  const referenceToggle=node('input');
  referenceToggle.type='checkbox';
  const bulkMinutes=number(60,600000,'Apply minutes per field and filter');
  const bulkSeconds=select([10,20,30,60].map(s=>[String(s),s+' s subs']),'30');
  bulkSeconds.setAttribute('aria-label','Sub duration to apply');
  const bulkBand=select([['lp','LP'],['ircut','IR/CUT']],'lp');
  bulkBand.setAttribute('aria-label','Filter for bulk goal');
  const grid=table(['Field','Filter','Requested minutes','Sub length']);
  const selection=[];
  for (const f of record.mosaic?.panels??[record]) {
    for (const [band,label] of Object.entries(bands)) {
      const existing=action==='edit'&&project.goals.find(g=>g.field===f.field_id&&g.filter===band);
      const minutes=number(existing?existing.requested/60:0,600000,fieldLabel({panel:f.number})+' '+label+' minutes',0);
      const seconds=select([10,20,30,60].map(s=>[String(s),s+' s']),String(existing?.seconds??30));
      seconds.setAttribute('aria-label',fieldLabel({panel:f.number})+' '+label+' sub length');
      selection.push({field:f.field_id,band,minutes,seconds});
      cells(grid.body,fieldLabel({panel:f.number}),label,minutes,seconds);
    }
  }
  const preview=node('p');
  const summarize=()=>{
    const selected=selection.filter(row=>row.minutes.valueAsNumber>0);
    const seconds=selected.reduce((total,row)=>total+row.minutes.valueAsNumber*60,0);
    preview.textContent=selected.length+' objectives · '+formatDuration(seconds)+' requested. Enter 0 to omit a row.';
  };
  grid.table.oninput=summarize;
  summarize();
  const bulk=button('Set this goal on every field',()=>{
    if(!bulkMinutes.reportValidity())return;
    for(const row of selection.filter(g=>g.band===bulkBand.value)){
      row.minutes.value=bulkMinutes.value;row.seconds.value=bulkSeconds.value;
    }
    summarize();
  });
  let request, lastPayload;
  const save=button('Save project',processing(ui,async()=>{
    if(!name.reportValidity()||selection.some(row=>!row.minutes.reportValidity()))return;
    const goals=selection.filter(r=>r.minutes.valueAsNumber>0).map(r=>({
      field:r.field,filter:r.band,minutes:r.minutes.valueAsNumber,seconds:Number(r.seconds.value),
    }));
    const value={name:name.value,goals};
    if(action==='create')Object.assign(value,{field:record.field_id,mode:effectiveMode,reference:referenceToggle.checked?reference:null});
    else Object.assign(value,{project:project.id,version:project.version,...(action==='adopt'?{field:record.field_id}:{})});
    const payload=JSON.stringify(value);
    if(payload!==lastPayload){request=identifier();lastPayload=payload;}
    const result=await projectWrite(action,value,request);
    await show(result.id);
  }));
  const control=node('div',undefined,'project-actions');
  control.append(bulkBand,bulkMinutes,bulkSeconds,bulk);
  ui.body.replaceChildren(labelled('Project name',name),
    node('p',record.name+' · Composition revision '+record.revision+' · '+(effectiveMode==='simulator'?'Holodeck simulation':'Physical project')),
    node('p',action==='adopt'?'This revision has new acquisition fields. Earlier objectives and receipts stay in project history. New goals start with zero credit.':
      'Set a goal for each filter you intend to use. Tonight’s visits will request a share of these goals.'),
    control,grid.table,preview);
  if(action==='create'&&reference)ui.body.append(labelled('Use the selected Personal FITS photograph as a reference',referenceToggle));
  ui.body.append(save);
}

function exposureTime(microseconds) {
  return microseconds==null?'Unknown':formatDuration(microseconds/1000000);
}

function archiveExplanation(row) {
  if(row.status==='conflict'){
    if(row.receipt_conflict)return 'Verified receipts disagree about this exposure. Confirming this review will suspend its recorded totals and coverage until resolved.';
    if(row.disputes)return 'Files claiming the same original exposure contain different sensor samples. Review the originals and their acquisition receipts.';
    return 'These samples are already linked to a project goal or need review. Check existing project evidence before trying again.';
  }
  if(row.status==='duplicate')return 'These sensor samples are already recorded. This copy adds no exposure.';
  if(row.status==='incompatible')return 'The recorded filter or verified exposure length differs from this goal. Choose the matching goal.';
  return row.reason;
}

function archiveRows(rows) {
  const grid=table(['Archive file','Finding','Acceptance','Requested','Verified actual']);
  for(const row of rows){
    const detail=node('details');
    detail.append(node('summary','Technical evidence · '+row.status),node('p',row.reason));
    if(row.metadata)detail.append(node('pre',JSON.stringify({
      dimensions:row.dimensions, FITS:row.metadata, acquisition:row.source,
    },null,2),'project-exposure-meta'));
    const finding=node('div');finding.append(node('p',archiveExplanation(row)),detail);
    cells(grid.body,row.file,finding,row.accepted===true?'Accepted by acquisition':row.accepted===false?'Rejected by acquisition':'Unknown',
      exposureTime(row.requested_us),exposureTime(row.actual_us));
  }
  return grid.table;
}

async function historicalImport(ui, project, show, archiveHint) {
  ui.heading.textContent='Review archived exposures';
  const revision={project:project.id,version:project.version,generation:project.generation};
  const back=()=>button('Back to project',processing(ui,()=>show(project.id)));
  const action=(name,job,extra={})=>projectWrite('history-job-'+name,{project:project.id,job:job.id,...extra});
  async function choose() {
    ui.heading.textContent='Review archived exposures';
    const {archives}=await getProject({history:'archives'});
    if(!archives.length){
      ui.body.replaceChildren(node('p','No exposure archives are registered for this observatory.'),back());
      return;
    }
    const goal=select(project.goals.map(g=>[g.id,fieldLabel(g)+' · '+bands[g.filter]+' · '+g.seconds+' s objective']),project.goals[0].id);
    const archive=select(archives.map(a=>[a.id,a.name]),archives.some(a=>a.id===archiveHint)?archiveHint:archives[0].id);
    const files=node('fieldset');
    const tools=node('div',undefined,'project-actions');
    const count=node('p');
    count.setAttribute('role','status');
    let offset=0,total=0,names=[],listing,whole=false,currentRequest,loaded=false;
    const picked=new Set();
    const selected=name=>whole?!picked.has(name):picked.has(name);
    const update=()=>{
      for(const input of files.querySelectorAll('input'))input.checked=selected(Number(input.value));
      const size=whole?total-picked.size:picked.size;
      count.textContent=size+' of '+total+' files selected'+(whole?' · Whole archive, with any unchecked files excluded':'');
      submit.disabled=!loaded||!size;
    };
    const all=button('Select all on this page',()=>{
      for(const [i] of names.entries())whole?picked.delete(offset+i):picked.add(offset+i);
      update();
    });
    const none=button('Select none',()=>{whole=false;picked.clear();update();});
    const entire=button('Select whole archive',()=>{whole=true;picked.clear();update();});
    const prev=button('Previous files',()=>load(offset-200));
    const next=button('Next files',()=>load(offset+200));
    const retry=button('Retry file listing',()=>load(offset));
    retry.hidden=true;
    tools.append(all,none,entire,prev,next,retry);
    let attempt,payload;
    const submit=button('Inspect selected FITS',processing(ui,async()=>{
      // Each listed position uses 3 bytes regardless of filename length.
      // The server validates the same listing before translating positions.
      if(picked.size>20000)throw Error('Choose at most 20,000 selected files or exclusions for this review.');
      let positions='';
      for(const i of [...picked].sort((a,b)=>a-b))
        positions+=String.fromCharCode(i>>>16,i>>>8&255,i&255);
      const selection={...revision,goal:goal.value,archive:archive.value,scope:whole?'archive':'selected',
        listing,positions:btoa(positions)};
      const signature=JSON.stringify(selection);
      if(signature!==payload){attempt=identifier();payload=signature;}
      const job=await projectWrite('history-job-start',selection,attempt);
      await resume(job);
    }));
    async function load(page) {
      currentRequest?.abort();
      const controller=new AbortController();
      currentRequest=controller;
      offset=page;loaded=false;
      for(const button of [all,none,entire,prev,next,submit])button.disabled=true;
      retry.hidden=true;
      files.replaceChildren(node('legend','Files in archive'),node('p','Reading archive names…'));
      try{
        const query=new URLSearchParams({archive:archive.value,offset:page});
        const response=await read(route+'?'+query,{signal:AbortSignal.any([controller.signal,AbortSignal.timeout(12000)])});
        if(controller!==currentRequest||!ui.modal.open)return;
        if(listing&&listing!==response.listing){
          picked.clear();whole=false;
          ui.status.textContent='The archive listing changed. Your earlier selection was cleared. Review the current files.';
        }
        ({files:names,total,listing}=response);
        files.replaceChildren(node('legend','Files in archive'));
        if(!names.length)files.append(node('p','No FITS files on this page.'));
        for(const [i,name] of names.entries()){
          const position=offset+i;
          const input=node('input');input.type='checkbox';input.value=String(position);
          input.onchange=()=>{
            if(input.checked===whole)picked.delete(position);else picked.add(position);
            update();
          };
          files.append(labelled(name==='native-stack'?'Registered stack':name,input));
        }
        prev.disabled=!offset;next.disabled=!response.more;
        all.disabled=!names.length;none.disabled=entire.disabled=!total;
        loaded=true;update();
      }catch(error){
        if(controller!==currentRequest||error.name==='AbortError')return;
        files.replaceChildren(node('legend','Could not list archive files'),node('p',error.message));
        retry.hidden=false;
      }
    }
    archive.onchange=()=>{picked.clear();whole=false;listing=undefined;count.textContent='';void load(0);};
    ui.body.replaceChildren(node('p','Choose an objective and a registered archive. The review links FITS in place.'),
      labelled('Project objective',goal),labelled('Registered archive',archive),tools,count,files,submit,back());
    await load(0);
  }

  async function resume(job) {
    if(job.phase==='review'||job.phase==='saved'){render(job);return;}
    const verify=job.phase==='verify';
    ui.heading.textContent=verify?'Rechecking archive before saving':'Inspecting archive exposures';
    const progress=node('progress');progress.max=job.total;
    progress.setAttribute('aria-label',ui.heading.textContent);
    const label=node('p');label.setAttribute('role','status');
    const retry=button('Retry and resume',()=>void resume(job));retry.hidden=true;
    const discard=button('Discard review',async()=>{
      try{await action('discard',job);await choose();}
      catch(error){label.textContent=error.message;}
    });
    discard.hidden=true;
    ui.body.replaceChildren(progress,label,node('p','You can close this dialog and reopen the project to resume.'),retry,discard,back());
    const update=()=>{
      progress.value=job.cursor;
      label.textContent=job.cursor+' of '+job.total+' files '+(verify?'rechecked':'inspected');
    };
    update();
    while(ui.modal.open&&progress.isConnected&&(job.phase==='inspect'||job.phase==='verify')){
      try{job=await action('next',job,{phase:job.phase,cursor:job.cursor});update();}
      catch(error){label.textContent+= ' · '+error.message;retry.hidden=discard.hidden=false;return;}
    }
    if(ui.modal.open&&progress.isConnected)render(job);
  }

  function render(job,offset=0) {
    const saved=job.phase==='saved';
    ui.heading.textContent=saved?'Archive review saved':'Confirm archive attribution';
    const controls=node('div',undefined,'project-actions');
    const page=step=>async()=>{
      const {job:next}=await getProject({history_project:project.id,job:job.id,offset:offset+step});
      render(next,offset+step);
    };
    if(offset)controls.append(button('Previous findings',processing(ui,page(-50))));
    if(job.more)controls.append(button('More findings',processing(ui,page(50))));
    const evidence=node('div',undefined,'project-findings');
    evidence.append(archiveRows(job.rows),controls);
    const buttons=node('div',undefined,'project-actions');
    if(!saved)buttons.append(button('Save reviewed evidence',processing(ui,async()=>resume(await action('confirm',job)))));
    buttons.append(back(),button(saved?'Review another archive':'Discard review and choose again',processing(ui,async()=>{
      await action('discard',job);
      if(saved){await historicalImport(ui,await getProject({id:project.id}),show);return;}
      await choose();
    })));
    ui.body.replaceChildren(node('p',fieldLabel(job.goal)+' · '+bands[job.goal.filter]+' · Goals v'+job.selection.version),
      node('p',job.total+' files · '+Object.entries(job.counts).map(([status,count])=>count+' '+status).join(' · ')),
      node('p',saved?job.receipt.saved+' new sample identities · '+job.receipt.aliases+' new archive evidence records · 0 s added to goal progress.':
        'Confirm once for this entire review. Scientific compatibility and coverage still require assessment before goal credit.'),
      buttons,evidence);
  }

  let job;
  try{({job}=await getProject({history_project:project.id}));}
  catch(error){
    ui.body.replaceChildren(node('p',error.message),button('Retry archive import',processing(ui,()=>historicalImport(ui,project,show))),back());
    return;
  }
  if(job){await resume(job);return;}
  const {review}=await projectWrite('history-pending',{project:project.id});
  if(review){
    ui.body.replaceChildren(node('p','A review from the earlier importer is waiting for confirmation.'),
      button('Save earlier review',processing(ui,async()=>{
        await projectWrite('history-commit',{project:project.id,review:review.id},review.id);
        await show(project.id);
      })),archiveRows(review.rows),back());
    return;
  }
  try{await choose();}
  catch(error){ui.body.replaceChildren(node('p',error.message),button('Retry archive list',processing(ui,()=>historicalImport(ui,project,show))),back());}
}

async function historicalEvidence(ui, project, show) {
  ui.heading.textContent='Historical exposure evidence';
  const grid=table(['Archive file','Attribution','Acceptance','Requested','Verified actual']);
  let offset=0;
  const append=async()=>{
    const {exposures,more}=await projectWrite('history-evidence',{project:project.id,offset});
    for(const row of exposures){
      const e=row.evidence,d=node('details');
      const summary=row.disputed?'Disputed identity':e.source?'Acquisition receipt verified':'Acquisition unverified';
      d.append(node('summary',summary),node('pre',JSON.stringify(e,null,2),'project-exposure-meta'));
      cells(grid.body,row.file,fieldLabel(row.attribution)+' · '+bands[row.attribution.filter]+' · Goals v'+row.version,d,
        exposureTime(e.requested_us),exposureTime(e.actual_us));
    }
    offset+=exposures.length;
    next.hidden=!more;
  };
  const next=button('More evidence',processing(ui,append));
  ui.body.replaceChildren(node('p','Archive records can include several file references for the same samples. Summary totals count each verified original once.'),
    grid.table,next,button('Back to project',processing(ui,()=>show(project.id))));
  await append();
}

export function coverageRangeText(range) {
  if(!range)return 'Unassessed';
  const lower=Math.floor(range[0]*1000+1e-9)/10;
  const upper=Math.ceil(range[1]*1000-1e-9)/10;
  return lower===upper?lower+'%':lower+'–'+upper+'%';
}

export function coverageSources(data) {
  if(!data)return [];
  return [...Object.entries(data.filters).map(([key,item])=>[key,bands[key],item]),
    ['reference','Registered reference',data.reference]].filter(([, ,item])=>item?.sources);
}

function projectFraming(project, options={}) {
  return {project:project.id,field:project.root,projectVersion:project.viewed_version??project.version,
    from:'projects',returnProject:project.id,open:'framing',...options};
}

async function coverageView(ui, project, show, hooks, initial) {
  const version=project.viewed_version??project.version;
  const request=(action,more={})=>projectWrite('coverage-'+action,{project:project.id,version,...more});
  const data=initial??await request('status');
  const retry=next=>coverageView(ui,project,show,hooks,next);
  ui.heading.textContent='Photographic coverage';
  const grid=table(['Evidence','Acquired area','Common area','Mosaic seams']);
  const sections=Object.entries(data.filters).map(([key,item])=>[key,bands[key],item]);
  if(data.reference_available)sections.push(['reference','Registered reference',data.reference]);
  for(const [,label,item] of sections)
    cells(grid.body,label,coverageRangeText(item.acquired),coverageRangeText(item.common),item.seam?coverageRangeText(item.seam):'—');
  const panels=table(['Field','Filter','Acquired area','Common area']);
  for(const item of data.panels)
    cells(panels.body,fieldLabel(item),bands[item.filter],coverageRangeText(item.acquired),coverageRangeText(item.common));
  for(const item of data.reference_panels)
    cells(panels.body,fieldLabel(item),'Registered reference',coverageRangeText(item.acquired),'—');
  const detail=node('details');
  detail.append(node('summary','Coverage by panel and filter'),panels.table);
  const actions=node('div',undefined,'project-actions');
  if(data.total&&version===project.version)actions.append(button('Assess archived exposures',processing(ui,async()=>{
    let after='',done=0;
    do{
      ui.status.textContent='Assessing exposures · '+done+' of '+data.total;
      const step=await request('scan',{version:data.version,generation:data.generation,after});
      done+=step.processed;after=step.more?step.after:'';
    }while(after&&ui.modal.open);
    if(ui.modal.open)await retry();
  })));
  if(data.reference_available&&!data.reference.sources)
    actions.append(button('Assess registered reference',processing(ui,async()=>retry(await request('reference')))));
  actions.append(button('Back to project',processing(ui,()=>show(project.id,version))));
  if(version!==project.version)actions.append(node('p','Only assessments saved for these objectives are available here. Archived exposures can be reassessed from the current objectives.'));
  const available=coverageSources(data);
  const overlay=node('div',undefined,'project-actions');
  if(available.length){
    const evidence=select(available.map(([key,label])=>[key,label]),available[0][0]);
    const method=select([['acquired','Assessed footprints'],['common','Common overlap']],'acquired');
    evidence.setAttribute('aria-label','Coverage evidence');
    method.setAttribute('aria-label','Coverage comparison');
    const open=link('Show coverage','/framing',projectFraming(project));
    const update=()=>{open.href='/framing?'+new URLSearchParams(projectFraming(project,{
      show:'coverage',coverageGeneration:data.generation,evidence:evidence.value,method:method.value,
    }));};
    evidence.onchange=method.onchange=update;
    update();
    overlay.append(evidence,method,open);
  }
  const notes=node('details'), reasons=node('ul');
  for(const [why,count] of Object.entries(data.reasons))reasons.append(node('li',count+' · '+why));
  notes.append(node('summary','How to read these results'),
    node('p','Acquired area is the union of assessed footprints. Common area is their intersection. Mosaic seams report cells wholly inside overlapping planned panel coverage. Thin overlaps may be unresolved.'),
    node('p','Ranges reflect resolution at image boundaries and missing pixels. Embedded WCS does not establish an absolute error bound. Coverage is geometric and does not add integration credit. A registered reference shows its own measured footprint without assigning any filter credit.'),reasons);
  if(data.measurements.length){
    const examples=node('ul');
    for(const row of data.measurements){
      const m=row.geometry;
      const uncertainty=m.error_sample_px===null?'Absolute registration error unreported':
        'Registration residual sample '+m.error_sample_px.toFixed(2)+' px';
      examples.append(node('li',(row.reference_name??row.filename)+' · '+m.registration.kind+' · '+
        m.ra_hours.toFixed(6)+' h, '+m.dec_degrees.toFixed(6)+'° · '+
        m.spans_deg.map(v=>v.toFixed(3)+'°').join(' × ')+' · Top '+m.pa_deg.toFixed(2)+'° east of north · '+
        (m.parity===-1?'Reflected raster':'Standard raster')+' · '+uncertainty+
        (row.exposure_duration_known===false?' · Actual duration unknown':'')));
    }
    notes.append(node('p','Registration examples'),examples);
  }
  ui.body.replaceChildren(node('p',project.name+' · Pinned composition R'+project.number),
    node('p','Geometric coverage · Integration and completion require separate evidence.','project-mode'),
    node('p',(data.total-data.scanned)+' awaiting inspection · '+Object.values(data.reasons).reduce((a,b)=>a+b,0)+
      ' inspected and unassessed · '+data.total+' archived exposure identities'),
    actions,grid.table,overlay,detail,notes);
}

function showBalance(ui, project, show, hooks) {
  ui.heading.textContent=project.name;
  const historical=project.viewed_version!==project.version;
  const requested=project.goals.reduce((sum,g)=>sum+g.requested,0);
  const remaining=project.goals.reduce((sum,g)=>sum+g.remaining,0);
  const progress=node('progress');
  progress.max=requested;progress.value=requested-remaining;
  progress.setAttribute('aria-label',project.mode==='simulator'?'Simulated project goal progress':'Device-verified project goal progress');
  const pinned=link('Open framing','/framing',projectFraming(project,{field:project.root}));
  const banner=node('p',project.mode==='simulator'?'Holodeck simulation':'Real observatory project · historical imports retain separate evidence','project-mode');
  const metrics=node('p',project.mode==='simulator'?(`${formatDuration(requested-remaining)} of ${formatDuration(requested)} simulated goal work · ${formatDuration(remaining)} left`+
    (!remaining?' · Simulated time met':'')):`${formatDuration(requested-remaining)} device-verified integration · ${formatDuration(remaining)} remaining`);
  const grid=table(['Field','Filter','Goal',project.mode==='simulator'?'Simulated accepted':'Device-verified',
    'Remaining',...(project.mode==='physical'?['Nominal accepted']:[])]);
  for(const goal of project.goals)
    cells(grid.body,fieldLabel(goal),bands[goal.filter]+' · '+goal.seconds+' s',formatDuration(goal.requested),
      project.mode==='simulator'?formatDuration(goal.simulated)+(historical&&goal.at_close!==null?' · '+formatDuration(goal.at_close)+' when superseded':'')+(goal.surplus?' · '+formatDuration(goal.surplus)+' extra':''):formatDuration(goal.physical||0),
      goal.remaining?formatDuration(goal.remaining):project.mode==='simulator'?'Simulated time met':'Verified time met',
      ...(project.mode==='physical'?[formatDuration(goal.nominal??goal.physical)]:[]));
  if(project.mode==='physical')metrics.append(node('small',
    ' · Nominal time uses requested durations of unique, accepted, attributed exposures. It can inform manual planning.'));
  const history=node('details'), historyList=node('ul');
  const defaultView=project.sessions.length?null:node('li','No linked finalized sessions yet.');
  const loadSessions=rows=>{
    for(const s of rows) {
      const status=s.status==='final'?`${fieldLabel(s)} · ${bands[s.filter]} · ${s.accepted} accepted / ${s.frames??s.accepted+s.rejected} captured · ${formatDuration(s.physical||s.simulated)} ${s.source==='Live Observatory'?'physical':'simulated'} accepted · ${s.outcome} · ${new Date(s.ended_at).toLocaleString()}${s.site?' · '+s.site:''} · Goals v${s.version}`:
        s.status==='pending'?'Pending finalized acquisition receipt':'Acquisition receipt needs review';
      historyList.append(node('li',status));
    }
  };
  loadSessions(project.sessions);
  if(defaultView)historyList.append(defaultView);
  history.append(node('summary','Observing sessions'),historyList);
  let offset=project.sessions.length;
  if(offset===20)history.append(button('More sessions',processing(ui,async()=>{
    const response=await getProject({id:project.id,offset});
    loadSessions(response.sessions);offset+=response.sessions.length;
    if(response.sessions.length<20)history.querySelector('button').hidden=true;
  })));
  const buttons=node('div',undefined,'project-actions'), issues=node('p',undefined,'project-action-reason');
  const reason=historical?'Return to the current goals to continue.':projectContinueReason(project,hooks.mode,remaining);
  if(reason){
    const disabled=button('Continue project');disabled.disabled=true;
    buttons.append(disabled);issues.textContent=reason;
  }else{
    const next=link('Continue project','/planner',{project:project.id,from:'projects',returnProject:project.id});
    next.hash='plan';buttons.append(next);
  }
  if(!historical&&!project.archived) {
    buttons.append(button('Edit objectives',processing(ui,async()=>{
      const response=await read('/api/framing/v1?'+new URLSearchParams({field:project.root}));
      goalEditor(ui,response.field,project,'edit',hooks.getReference,project.mode,show);
    })));
    const field=hooks.saved();
    if(field&&field.composition_id===project.composition&&field.field_id!==project.root)
      buttons.append(button('Adopt the open revision',()=>goalEditor(ui,field,project,'adopt',hooks.getReference,project.mode,show)));
  }
  if(!historical&&!project.archived){
    buttons.append(button('Project outlook',processing(ui,async()=>{
      const {showProjectOutlook}=await import('/project-outlook.js');
      await showProjectOutlook(ui,project,()=>getProject({id:project.id}),()=>show(project.id).catch(error=>{
        ui.status.textContent=error.message;
      }));
    })));
  }
  buttons.append(pinned);
  if(project.mode==='physical'){
    buttons.append(link('Show coverage','/framing',projectFraming(project,{show:'coverage'})));
    buttons.append(button('Photographic coverage',processing(ui,()=>coverageView(ui,project,show,hooks))));
  }
  if(!historical&&!project.archived&&project.mode==='physical')
    buttons.append(button('Import historical exposures',processing(ui,()=>historicalImport(ui,project,show,hooks.archive))));
  ui.body.replaceChildren(banner,node('p',project.composition_name+' · Composition R'+project.number+
    ' · Goals v'+project.viewed_version+(historical?' · Historical objectives':project.archived?' · Archived':'')),
    metrics);
  if(project.mode==='simulator'){
    const fields=new Set(project.goals.map(g=>g.field));
    const met=[...fields].filter(id=>project.goals.filter(g=>g.field===id).every(g=>g.remaining===0)).length;
    ui.body.append(progress,node('small',met+' of '+fields.size+' fields with simulated time met'));
  }
  if(project.reference){
    const figure=node('figure',undefined,'project-reference'), image=node('img');
    image.src='/api/framing/v1/personal/'+project.reference+'/preview';
    image.alt='Private registered photographic reference';
    image.onerror=()=>{image.hidden=true;figure.lastElementChild.textContent='Photographic reference unavailable';};
    figure.append(image,node('figcaption','Private photographic reference · contributes no historical integration'));
    ui.body.append(figure);
  }
  ui.body.append(buttons,...(reason?[issues]:[]),grid.table,history);
  const exposureGroups=Object.entries(project.historical_exposures??{});
  if(exposureGroups.length){
    const ledger=node('details'), list=node('ul');
    for(const [id,evidence] of exposureGroups){
      const goal=project.goals.find(g=>g.id===id);
      if(!goal)continue;
      const captured=evidence.verified>0&&evidence.unknown_time===evidence.verified?'captured duration unknown':
        exposureTime(evidence.captured_us)+' known captured';
      const accepted=evidence.accepted>0&&evidence.accepted_unknown_time===evidence.accepted?'accepted duration unknown':
        exposureTime(evidence.accepted_us)+' known accepted';
      list.append(node('li',fieldLabel(goal)+' · '+bands[goal.filter]+' · '+evidence.samples+' unique sample identities · '+
        evidence.verified+' verified originals · '+evidence.accepted+' accepted ('+evidence.accepted_unknown_time+' with unknown duration) · '+
        evidence.rejected+' rejected · '+evidence.disputed+' disputed · '+captured+' · '+accepted));
    }
    ledger.append(node('summary','Historical exposures · no goal credit'),list,
      button('View archive evidence',processing(ui,()=>historicalEvidence(ui,project,show))));
    ui.body.append(ledger);
  }
  const secondary=node('div',undefined,'project-actions');
  if(!historical){
    secondary.append(button(project.archived?'Restore project':'Archive project',processing(ui,async()=>{
      await projectWrite('archive',{project:project.id,version:project.version,archived:!project.archived});
      await show(project.id);
    })));
    secondary.append(button('Refresh progress',processing(ui,async()=>{await projectWrite('recover',{project:project.id});await show(project.id);})));
  }
  if(project.previous_versions){
    const revisions=select(Array.from({length:project.version},(_,i)=>[String(project.version-i),'Goals v'+(project.version-i)]),String(project.viewed_version));
    revisions.setAttribute('aria-label','Historical objective version');
    secondary.append(revisions,button('View goals',processing(ui,()=>show(project.id,Number(revisions.value)))));
  }
  secondary.append(button('All projects',processing(ui,hooks.list)));
  ui.body.append(secondary);
}

export async function openProjects({saved,getReference,projectId=null,projectVersion=null,action=null,archive=null}) {
  const ui=dialog('Photographic projects');
  const show=async(id,version)=>{
    const project=await getProject({id,...(version?{version}:{})});
    const intent=action;action=null;
    const hud=await read('/api/observatory/v1/hud').catch(()=>null);
    const mode=hud?.operating_context?.mode;
    const hooks={list,saved,getReference,archive,mode:mode==='simulator'?'simulator':mode==='live'?'physical':null};
    if(intent==='coverage'&&project.mode==='physical')await coverageView(ui,project,show,hooks);
    else if(archive&&intent==='import'&&project.mode==='physical'&&!project.archived)await historicalImport(ui,project,show,archive);
    else showBalance(ui,project,show,hooks);
  };
  const list=async()=>{
    const response=await getProject();
    ui.heading.textContent='Photographic projects';
    const rows=node('ul',undefined,'project-list');
    for(const project of response.projects){
      const row=node('li');
      row.append(button(project.name,processing(ui,()=>{if(archive)action='import';return show(project.id);})),
        node('small',(project.mode==='simulator'?'Holodeck':'Real observatory')+
          (project.revision?' · '+project.composition_name+' R'+project.revision:'')+
          (project.last_session?' · '+new Date(project.last_session).toLocaleDateString():'')+(project.archived?' · Archived':'')));
      rows.append(row);
    }
    ui.body.replaceChildren(...(response.projects.length?[rows]:[node('p','No projects saved yet.')]));
    const field=saved();
    if(field)ui.body.append(button('Create from saved composition',processing(ui,async()=>{
      const hud=await read('/api/observatory/v1/hud');
      const mode=hud.operating_context?.mode;
      if(!mode)throw Error('Current observatory mode is unavailable.');
      goalEditor(ui,field,null,'create',getReference,mode==='simulator'?'simulator':'physical',show);
    })));
    else ui.body.append(node('p','Save the current composition to create a project from it.'));
  };
  try {if(projectId)await show(projectId,projectVersion);else await list();}
  catch(error){ui.status.textContent=error.message;}
}

function sameVisit(a,b) {
  return a && a.id===b.id && a.target_id===b.target_id && a.duration_minutes===b.duration_minutes &&
    a.notes===b.notes && a.wall_budget===b.wall_budget && a.integration_goal_seconds===b.integration_goal_seconds && a.assignment===null && a.capture?.filter===b.capture.filter &&
    a.capture?.seconds===b.capture.seconds && !a.visit_revision;
}

export async function reviewProjectVisits(projectId, hooks) {
  const ui=dialog('Continue project');
  ui.modal.classList.add('continue-project-dialog');
  ui.body.classList.add('continue-project-body');
  ui.body.tabIndex=0;
  ui.body.setAttribute('role','region');
  ui.body.setAttribute('aria-label','Objectives and pending handoffs');
  try{
    const project=await projectWrite('recover',{project:projectId});
    const plan=hooks.plan();
    if(!plan)throw Error('Create or select a Mission Control plan first.');
    const revision={version:project.version,generation:project.generation};
    const lookup=await projectWrite('links',{plan:plan.id,items:plan.items.map(i=>({id:i.id,revision:i.visit_revision??null}))});
    const {pending}=await getProject({id:projectId,plan:plan.id});
    ui.heading.textContent='Continue '+project.name;
    const validMode=project.mode===hooks.mode()&&!project.archived;
    const grid=table(['Select','Field and filter',project.mode==='physical'?'Verified goal remaining':'Remaining',
      'Already in this plan','Request tonight']);
    const inputs=[];
    const nominalReview=new Map();
    const wished=hooks.wish?.rows;
    const outlook=hooks.wish?.context ? hooks.wish : null;
    const boundActions=[];
    const notice=node('p',undefined,'project-outlook-review-status');
    notice.hidden=true;notice.setAttribute('role','status');
    let obsolete=false;
    function retire(error){
      obsolete=true;
      for(const row of inputs)row.opportunity.textContent=' · Prior visibility cleared';
      for(const action of boundActions)action.disabled=true;
      notice.textContent=error.message;
      notice.hidden=false;
    }
    function checkReview(settings){
      if(obsolete)throw Object.assign(Error(notice.textContent),{code:'outlook_changed'});
      outlook?.verifyCurrent(settings);
    }
    function reviewButton(title,action){
      const control=button(title,processing(ui,async()=>{
        try {await action();}
        catch(error){if(error.code==='outlook_changed')retire(error);throw error;}
      },()=>obsolete));
      boundActions.push(control);
      return control;
    }
    function reviewWrite(action,value,request,recheck){
      if(!outlook)return projectWrite(action,value,request);
      return projectWrite(action,{...value,outlook:outlook.binding},request,settings=>{
        checkReview(settings);
        recheck?.();
      });
    }
    for(const goal of project.goals.filter(g=>g.remaining&&(!wished||wished.has(g.id)))){
      const matching=plan.items.filter(item=>lookup[item.id]?.project===project.id&&
        lookup[item.id].goal===goal.id&&lookup[item.id].confirmed&&item.target_id===goal.field&&
        item.capture?.filter===goal.filter&&item.capture?.seconds===goal.seconds);
      const isScheduled=item=>plan.schedule?.blocks.some(b=>b.entry_id===item.id);
      const allocated=matching.filter(isScheduled), unscheduled=matching.filter(i=>!isScheduled(i));
      const sum=rows=>formatDuration(rows.reduce((n,item)=>n+visitGoalSeconds(item),0));
      const label=fieldLabel(goal)+' · '+bands[goal.filter]+' · '+goal.seconds+' s subs';
      const pick=node('input');
      pick.type='checkbox';
      pick.setAttribute('aria-label','Select '+label);
      const maximum=Math.max(1,Math.min(wished?.get(goal.id)??720,Math.floor(goal.remaining/60)));
      const minutes=number(wished&&!hooks.wish?.context?maximum:Math.min(maximum,30),maximum,label+' minutes tonight');
      if(wished)pick.checked=!outlook||!matching.length;
      const excess=node('input');
      excess.type='checkbox';
      const cell=node('div');
      cell.append(minutes);
      if(goal.remaining<60)cell.append(labelled('Allow whole-minute request above remaining time',excess));
      if(Number.isFinite(goal.nominal_remaining)&&goal.nominal_remaining<goal.remaining){
        cell.append(node('small',formatDuration(goal.nominal_remaining)+' remaining on nominal evidence'));
        cell.append(button(goal.nominal_remaining ? 'Use nominal estimate' : 'Leave out on nominal estimate',()=>{
          nominalReview.set(goal.id,goal.nominal);
          pick.checked=goal.nominal_remaining>0;
          if(pick.checked)minutes.value=Math.min(maximum,Math.ceil(goal.nominal_remaining/60));
        }));
      }
      const rowLabel=node('div');
      rowLabel.append(label);
      const opportunity=node('small',' · Visibility awaits calculation');
      rowLabel.append(opportunity);
      const wall=allocated.reduce((total,item)=>{
        const block=plan.schedule.blocks.find(b=>b.entry_id===item.id);
        return total+(Date.parse(block.end_utc)-Date.parse(block.start_utc))/1000;
      },0);
      const planCell=node('div',matching.length?`${sum(matching)} requested · ${sum(unscheduled)} unallocated goal · ${formatDuration(wall)} scheduled wall time`:'No linked visits');
      if(matching.length)planCell.append(' ',button('Open matching visit',()=>{
        ui.modal.close();hooks.focus((unscheduled[0]??matching[0]).id);
      }));
      cells(grid.body,pick,rowLabel,formatDuration(goal.remaining),planCell,cell);
      inputs.push({goal,pick,minutes,excess,opportunity});
    }
    ui.body.replaceChildren(node('p',`${plan.name} · ${project.mode==='simulator'?'Holodeck simulation':'Physical project'} · Composition R${project.number}`),
      node('p','Review unfinished objectives and choose what to add. New visits start unscheduled. Existing requests remain in this browser’s plan.'),
      grid.table,notice);
    if(wished)ui.body.append(node('p',hooks.wish.context?
      'Selected in Project outlook. Review the exposure request and project association before scheduling.':
      'Reviewed WISH objectives. Confirm the visit requests and project association here before SMART allocation.'));
    if(!validMode)ui.body.append(node('p',project.archived?'Restore this project to continue.':'Switch observing mode to match this project.'));
    const matchingVisits=batch=>batch.visits.map(expected=>{
      const actual=hooks.plan()?.items.find(item=>item.id===expected.id);
      if(!sameVisit(actual,expected))throw Error('The saved visits changed. The pending project link needs review.');
      return actual;
    });
    const confirm=async batch=>{
      const commit=async()=>{
        if(outlook)await outlook.verify();
        await reviewWrite('confirm',{batch:batch.batch,plan:plan.id,visits:matchingVisits(batch),...revision},
          undefined,()=>matchingVisits(batch));
      };
      // Plan site and night writes use this same browser lock. The server
      // checks its own site and survey under its configuration lock.
      if(outlook)await withPlanWrite(commit);else await commit();
      await hooks.refreshLinks();
      hooks.wish?.finish?.();
      ui.modal.close();
      hooks.focus(batch.visits[0].id);
    };
    const saveBatch=async batch=>{
      if(!validMode||hooks.mode()!==project.mode)throw Error('The project and current observing mode must match.');
      await hooks.write(plan,batch.visits);
      await confirm(batch);
    };
    for(const batch of pending){
      const present=batch.visits.filter(v=>plan.items.some(i=>i.id===v.id)).length;
      const message=node('p','Pending project handoff · '+batch.visits.length+' visits. ');
      if(batch.outlook&&!outlook)message.append('Return to the original Project outlook review to confirm this link. Any saved visits remain here.');
      else if(present===batch.visits.length)message.append(reviewButton('Confirm saved project link',()=>confirm(batch)));
      else if(!present) {
        const excess=node('input');excess.type='checkbox';
        message.append(batch.visits.map(v=>v.duration_minutes+' min '+bands[v.capture.filter]).join(' · '),' ',
          labelled('Allow a whole minute when less remains',excess),
          reviewButton('Review and resume unsaved handoff',async()=>{
            if(!validMode)throw Error('The project and current observing mode must match.');
            await hooks.wish?.verify();
            const resumed=await reviewWrite('resume',{batch:batch.batch,plan:plan.id,...revision,mode:project.mode,excess:excess.checked});
            await saveBatch(resumed);
          }));
      }
      else message.append('Some visits changed or were removed. The original handoff remains unconfirmed.');
      ui.body.append(message);
    }
    const actions=node('div',undefined,'project-actions');
    let attempt, fingerprint;
    const submit=reviewButton('Add selected unscheduled visits',async()=>{
      if(!validMode||hooks.mode()!==project.mode)throw Error('The project and current observing mode must match.');
      const rows=inputs.filter(row=>row.pick.checked);
      if(!rows.length)throw Error('Select at least one objective.');
      if(!rows.every(row=>row.minutes.reportValidity()))return;
      const selected=rows.map(row=>({goal:row.goal.id,minutes:row.minutes.valueAsNumber,excess:row.excess.checked}));
      if(selected.some((r,i)=>r.minutes*60>rows[i].goal.remaining&&!r.excess))
        throw Error('Confirm the whole-minute request for the objective with less than one minute left.');
      const nominal=Object.fromEntries(nominalReview);
      const signature=JSON.stringify([selected,nominal]);
      const retry=attempt&&signature===fingerprint;
      if(!retry&&hooks.plan()?.items.length+selected.length>100)throw Error('Choose fewer objectives. A plan can hold up to 100 visits.');
      if(!retry){attempt=identifier();fingerprint=signature;}
      await hooks.wish?.verify();
      // The server rechecks pending nominal assumptions before returning an
      // earlier prepare result. Keep the request ID, even after a failed save.
      const batch=await reviewWrite('prepare',{project:project.id,plan:plan.id,rows:selected,mode:project.mode,...revision,
        ...(nominalReview.size?{nominal_review:nominal}:{})},attempt);
      await saveBatch(batch);
    });
    submit.disabled=!validMode||!inputs.length;
    actions.append(submit);
    if(inputs.length)actions.append(reviewButton('Check this night’s visibility',async()=>{
      checkReview();
      if(outlook)await outlook.verify();
      for(const row of inputs)row.opportunity.textContent=' · Calculating…';
      let result;
      try {
        result=await hooks.visibility([...new Set(inputs.map(r=>r.goal.field))]);
        if(outlook)await outlook.verify();
        checkReview();
      }
      catch(error){
        if(!obsolete)for(const row of inputs)row.opportunity.textContent=' · Visibility unavailable';
        throw error;
      }
      for(const row of inputs){
        const target=result.get(row.goal.field);
        const seconds=target?.opportunity?.integration_ceiling_seconds;
        row.opportunity.textContent=Number.isFinite(seconds)?' · '+formatDuration(seconds)+' calculated opportunity':
          ' · Visibility unavailable';
      }
    }));
    const open=link('Open project in Picture Perfect','/framing',{field:project.root,project:project.id});
    actions.append(open);
    ui.body.append(actions);
    if(outlook){
      // The planner already consumes Settings, surveys and shared storage.
      // Retire the dialog's own rendering when those inputs change.
      const check=()=>{
        if(obsolete)return;
        try {checkReview();}
        catch(error){retire(error);}
      };
      const settingsEvent='asterielle:visibility-status';
      document.addEventListener(settingsEvent,check);
      window.addEventListener('storage',check);
      ui.modal.addEventListener('close',()=>{
        document.removeEventListener(settingsEvent,check);
        window.removeEventListener('storage',check);
      },{once:true});
      check();
    }
  }catch(error){ui.status.textContent=error.message;}
}
