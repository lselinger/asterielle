// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {libraryFrame,pictureFrame} from '/picture-frame.js';
import {datasetPath,nativePicture,recordedPicture,exposurePicture,sessionPath,imageProvenance} from '/picture-sources.js';
import {finishSession} from '/photographic-finish.js';
import {formatDuration} from '/planner-model.js';
import {sessionFetch} from '/browser-session.js';

const node=(tag,text)=>{const element=document.createElement(tag);element.textContent=text??'';return element;};
const button=(label,onclick)=>{const element=node('button',label);element.type='button';element.onclick=onclick;return element;};
const link=(label,href)=>{const element=node('a',label);element.href=href;element.className='app-action';return element;};
const date=stamp=>stamp?new Date(stamp).toLocaleDateString():null;

function sessionLabel(row) {
  const {accepted,integration_seconds,nominal_integration_seconds}=row.stats;
  const status=row.derived_from?'Recovered integration':{completed:'Completed',stopped:'Stopped · partial',failed:'Failed',interrupted:'Interrupted'}[row.outcome];
  return [status,imageProvenance(row).label,row.filter,
    row.exposure_seconds?row.exposure_seconds+' s subs':null,
    accepted!=null?accepted+' accepted':null,integration_seconds?formatDuration(integration_seconds)+(row.source==='synthetic_fixture'?' simulated integration':' integrated'):null,
    row.provisional_stack_accepted?row.provisional_stack_accepted+' in provisional stack':null,
    Number.isFinite(nominal_integration_seconds)?formatDuration(nominal_integration_seconds)+' nominal accepted':null,
    row.ended_at?new Date(row.ended_at).toLocaleString():null,
    row.qualification?'Engineering run':null].filter(Boolean).join(' · ');
}

function selectOriginals(url,onSelect) {
  const disclosure=node('details');
  const summary=node('summary','Original exposures');
  const results=node('div');
  disclosure.append(summary,results);
  disclosure.addEventListener('toggle',async()=>{
    if(!disclosure.open||results.dataset.loaded) return;
    results.dataset.loaded='true';
    results.textContent='Reading original exposures…';
    try {
      const response=await fetch(url,{cache:'no-store',signal:AbortSignal.timeout(6000)});
      if(!response.ok)throw Error();
      const {originals}=await response.json();
      summary.textContent='Original exposures · '+originals.length;
      if(!originals.length){results.textContent='No original exposures found.';return;}
      const select=node('select');select.setAttribute('aria-label','Original exposure');
      select.append(...originals.map(file=>new Option(file,file)));
      const view=button('View exposure',()=>onSelect(select.value));
      results.replaceChildren(select,view);
    }catch{
      delete results.dataset.loaded;
      results.textContent='Originals unavailable. Reopen this section to retry.';
    }
  });
  return disclosure;
}

export async function installObservingLibrary(host) {
  host.textContent='Checking saved observations…';
  let state;
  try {
    const response=await fetch('/api/observe/v1/library',{cache:'no-store',signal:AbortSignal.timeout(6000)});
    if(!response.ok)throw Error();
    state=await response.json();
  }catch{
    host.replaceChildren(node('p','Observation library unavailable. Reload to try again.'));
    return;
  }
  const archivesRequest=fetch('/api/projects/v1?history=archives',{signal:AbortSignal.timeout(5000)})
    .then(response=>response.ok?response.json():null)
    .then(data=>new Set((data?.archives??[]).map(item=>item.id))).catch(()=>new Set());
  const groups=new Map();
  for(const dataset of state.recorded_datasets||[])groups.set(dataset.id,{id:dataset.id,name:dataset.name,dataset,sessions:[]});
  for(const row of state.recorded_history||[]){
    const {dataset}=row;
    if(!groups.has(dataset.id))groups.set(dataset.id,{id:dataset.id,name:dataset.name,sessions:[]});
    groups.get(dataset.id).sessions.push(row);
  }
  if(!groups.size){host.replaceChildren(node('p','No recorded collections or sessions are available.'),link('Native preservation and storage','/settings#storage'));return;}

  const layout=node('div');layout.className='library-browser';
  const targets=node('aside'), search=node('input'), choices=node('div'), filter=node('label',' Show engineering runs');
  const checkbox=node('input');checkbox.type='checkbox';filter.prepend(checkbox);
  search.type='search'; search.placeholder='Target, catalogue ID or session';
  search.setAttribute('aria-label','Search Image Library');
  targets.append(search,choices,filter);
  const detail=node('section'), title=node('h3'), session=node('select'), metadata=node('p');
  session.setAttribute('aria-label','Imaging session');
  const controls=node('div'), exposures=node('div'), empty=node('p','Choose a session with an image.');
  controls.className='imaging-actions';
  const stage=node('div');stage.className='library-picture';
  const finishLauncher=button('Finish photograph',()=>frame.finishPhoto());
  finishLauncher.className='library-finish';
  const frame=pictureFrame(stage,{preview:libraryFrame,finishTrigger:finishLauncher});
  detail.append(title,session,metadata,controls,exposures,empty,stage);
  layout.append(targets,detail);host.replaceChildren(link('Native preservation and storage','/settings#storage'),layout);
  let group, selected=null, savedSession=null;
  try{
    selected=sessionStorage.getItem('asterielle.library.target');
    savedSession=JSON.parse(sessionStorage.getItem('asterielle.library.session'));
  }catch{}
  const visible=g=>g.sessions.filter(row=>checkbox.checked||!row.qualification);
  function refreshChoices(){
    const q=search.value.trim().toLocaleLowerCase();
    const found=[...groups.values()].filter(g=>[g.name,g.id,...visible(g).map(sessionLabel)]
      .some(value=>value.toLocaleLowerCase().includes(q)));
    choices.replaceChildren(...found.map(g=>{
      const choice=button(g.name,()=>select(g));
      choice.setAttribute('aria-pressed',String(g===group));
      return choice;
    }));
    detail.hidden=!found.length;
    if(!found.length)choices.append(node('p','No matching targets or sessions.'));
    else if(!group||!found.includes(group))select(found.find(g=>g.id===selected)||found[0]);
  }
  function show(next,description){
    const display=Boolean(next&&(next.display||next.recorded_products?.includes('preview')));
    stage.hidden=!display;empty.hidden=display;
    empty.textContent=next?'A display preview is unavailable for this product.':'Choose a session with an image.';
    metadata.textContent=description||next?.description||'';
    frame.update(next||{});
    controls.querySelector('.library-open-frame')?.remove();
    finishLauncher.remove();
    controls.querySelector('.library-export')?.remove();
    if(display){
      const open=button('Open in Picture Frame',()=>frame.detach());open.className='library-open-frame';
      controls.append(open);
      if(finishSession(next))controls.append(finishLauncher);
    }
    const items=(next?.downloads||[]).map(file=>{const a=link(file.label,file.url);a.download='';return a;});
    if(display)items.unshift(button('JPEG — Share Image',()=>frame.savePresentation('jpeg')),
      button('PNG — Lossless Image',()=>frame.savePresentation('png')));
    if(next?.metadata)items.push(button('Metadata',()=>frame.saveMetadata()));
    if(items.length){
      const menu=node('details');menu.className='library-export';
      menu.append(node('summary','Export'),...items);controls.append(menu);
    }
  }
  function select(next){
    group=next;
    try{sessionStorage.setItem('asterielle.library.target',next.id);}catch{}
    title.textContent=next.name;
    const rows=visible(next);
    const ranked=[...rows].sort((a,b)=>(b.outcome==='completed')-(a.outcome==='completed')
      || Number(b.stats.integration_seconds||0)-Number(a.stats.integration_seconds||0)
      || a.ended_at.localeCompare(b.ended_at));
    session.replaceChildren();
    const native=next.dataset?.native_products||[];
    if(native.length)session.append(new Option(next.dataset.preserved_native?'Native telescope stack':'First Light · native telescope stack','native'));
    for(const row of ranked)session.append(new Option(sessionLabel(row),row.id));
    if(!session.options.length)session.append(new Option('No integrated product yet',''));
    const best=ranked.find(row=>row.products.includes('preview'));
    session.value=savedSession?.target===next.id&&Array.from(session.options).some(option=>option.value===savedSession.id)
      ?savedSession.id:native.includes('preview')?'native':best?.id||session.options[0].value;
    controls.replaceChildren();
    if(next.dataset&&next.dataset.available!==false&&next.dataset.replayable!==false){
      const replay=link('Replay Acquisition','/observe?'+new URLSearchParams({dataset:next.id}));
      replay.className='button primary-button';controls.append(replay);
    }else if(next.dataset)controls.append(node('p',next.dataset.available===false?'Reconnect the original storage to replay this collection.':'Replay is unavailable because a complete original set could not be associated with this stack.'));
    if(next.dataset?.available!==false&&next.dataset){
      void archivesRequest.then(archives=>{
        if(group!==next||!archives.has(next.id))return;
        const options=new URLSearchParams({view:'projects',archive:next.id,from:'images'});
        if(next.dataset.original_count!==0)
          controls.append(link('Review exposures for a project','/framing?'+options));
        if(native.includes('fits')){
          controls.append(link('Use FITS as a framing reference','/framing?'+
            new URLSearchParams({photoArchive:next.id,from:'images'})));
        }
      });
    }
    const paint=()=>{
      exposures.replaceChildren();
      if(next.dataset?.available!==false&&next.dataset&&next.dataset.original_count!==0){
        exposures.append(selectOriginals(datasetPath(next.id,'originals'),file=>show(exposurePicture(next.dataset,file))));
      }
      if(session.value==='native'){
        const product=nativePicture(next.dataset),m=next.dataset.native_metadata||{};
        show(product,['Archived observation · native telescope stack',date(m.observed_at),m.subframes&&m.exposure_seconds?m.subframes+' × '+m.exposure_seconds+' s':null,
          m.filter,m.mount_mode].filter(Boolean).join(' · '));
        return;
      }
      const row=rows.find(candidate=>candidate.id===session.value);
      if(row?.recoverable&&!next.sessions.some(item=>item.derived_from===row.id)){
        const progress=node('p');
        const refine=button('Refine retained exposures',async()=>{
          refine.disabled=true;progress.textContent='Refining the accepted exposures…';
          try{
            const settings=await sessionFetch('/api/settings/v1',{cache:'no-store'});
            if(!settings.ok)throw Error('Could not check the observatory connection.');
            const {csrf_token}=await settings.json();
            const response=await sessionFetch('/api/recorded-finalization/v1',{
              method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':csrf_token},
              body:JSON.stringify({session:row.id})
            });
            const result=await response.json();
            if(!response.ok)throw Error(result.error||'The integration could not be refined.');
            if(!next.sessions.some(item=>item.id===result.id))next.sessions.push(result);
            if(group===next&&session.value===row.id){
              savedSession={target:next.id,id:result.id};
              try{sessionStorage.setItem('asterielle.library.session',JSON.stringify(savedSession));}catch{}
              select(next);
            }
          }catch(error){progress.textContent=error.message;refine.disabled=false;}
        });
        exposures.append(refine,progress);
      }
      if(['alpaca','synthetic_fixture'].includes(row?.source)&&row.has_originals){
        if (row.error) exposures.append(node('p', 'Download the saved originals to process them offline after storage is available.'));
        exposures.append(selectOriginals(sessionPath(row.id,'originals'),file=>show(exposurePicture({id:row.id,name:next.name,source:row.source},file,true))));
      }
      show(row?recordedPicture(row):null,row?[sessionLabel(row),row.observed_at?'Captured '+date(row.observed_at):null,row.error].filter(Boolean).join(' · '):'Choose an original exposure or replay this collection.');
    };
    session.onchange=()=>{
      savedSession={target:next.id,id:session.value};
      try{sessionStorage.setItem('asterielle.library.session',JSON.stringify(savedSession));}catch{}
      paint();
    };
    paint();
    for(const choice of choices.querySelectorAll('button'))choice.setAttribute('aria-pressed',String(choice.textContent===next.name));
  }
  search.oninput=refreshChoices;
  checkbox.onchange=()=>{refreshChoices();if(group)select(group);};
  refreshChoices();
}
