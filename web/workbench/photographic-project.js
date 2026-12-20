// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {formatDuration} from '/planner-model.js';
import {projectContinueReason,rememberDisclosure} from '/observatory-preferences.js';
import {coverageRangeText} from '/photographic-projects.js';

const KEY='asterielle.workbench.photographic-project.v1';
const ID=/^[a-f0-9]{32}$/;
const names={ircut:'IR/CUT',lp:'LP'};
const field=panel=>panel?'Panel '+panel:'Single field';
const count=(n,singular,plural=singular+'s')=>n+' '+(n===1?singular:plural);
const el=(tag,text,klass)=>{
  const item=document.createElement(tag);
  if(text!==undefined)item.textContent=text;
  if(klass)item.className=klass;
  return item;
};
const href=(path,params)=>path+'?'+new URLSearchParams(params);
const link=(label,url,primary=false)=>{
  const item=el('a',label,primary?'app-action app-primary':'app-action');
  item.href=url;
  return item;
};
const range=values=>coverageRangeText(values);

export function createPhotographicProject(root,request) {
  let chosen='';
  try{const id=localStorage.getItem(KEY);if(ID.test(id))chosen=id;}catch{}
  const select=el('select');
  select.setAttribute('aria-label','Select photographic project');
  select.append(new Option('Loading projects…',chosen,true,true));
  const session=el('p',undefined,'wb-project-session');
  session.hidden=true;
  const warning=el('p',undefined,'wb-project-status');
  warning.setAttribute('role','status');
  warning.hidden=true;
  const summary=el('div',undefined,'wb-project-summary');
  const heading=el('div',undefined,'wb-project-heading');
  const intro=el('div',undefined,'wb-project-intro');
  const image=el('img',undefined,'wb-project-preview');
  image.alt='Private photograph registered to this project';
  image.loading='lazy';
  image.decoding='async';
  image.hidden=true;
  const photo=el('div',undefined,'wb-project-photo');
  photo.append(image);
  heading.append(intro);
  const body=el('div',undefined,'wb-project-progress'),actions=el('div',undefined,'wb-project-actions');
  const objectives=el('details');
  rememberDisclosure(objectives,'workbench-project-objectives');
  summary.append(heading,photo,body,actions,objectives);
  summary.hidden=true;
  root.classList.add('wb-photographic-project');
  root.append(select,session,warning,summary);

  let data,entries=[],loadedFor,readback=null,mode=null,active=null,lastPreview=null,error=false;
  let inFlight=false,due=0,snapshotKey='',painted='',optionsKey='';
  let photoAttempt=0,photoRetry;
  image.onerror=()=>{
    image.hidden=true;
    const reference=lastPreview;
    if(reference&&photoAttempt<2){
      const delay=++photoAttempt*1000;
      photoRetry=setTimeout(()=>{
        if(!root.isConnected||document.hidden||reference!==lastPreview)return;
        image.hidden=false;
        image.src='/api/framing/v1/personal/'+reference+'/preview';
      },delay);
    }
  };

  function paintPicker(){
    const activeEntries=entries.filter(item=>!item.archived);
    const selected=entries.find(item=>item.id===chosen);
    const options=[['',activeEntries.length?'Choose an active project':data?'No active projects':'Loading projects…'],
      ...activeEntries.map(item=>[item.id,item.name+(item.mode==='simulator'?' · Holodeck':'')])];
    if(chosen&&(!selected||selected.archived))options.push([chosen,selected?selected.name+' · Archived':
      data?'Saved project unavailable':'Loading saved project…']);
    const key=JSON.stringify(options);
    if(key!==optionsKey){
      optionsKey=key;
      select.replaceChildren(...options.map(([value,label])=>new Option(label,value)));
    }
    select.value=chosen;
  }

  function paintSession(){
    const association=active&&data?.active?.session===active.id?data.active:null;
    session.hidden=!association;
    if(!association)return;
    const stats=active.stats;
    const valid=Number.isFinite(stats?.integration_seconds)&&stats.integration_seconds>=0;
    const text='Acquiring in Holodeck · '+association.name+' · '+field(association.panel)+' · '+
      names[association.filter]+(valid?' · '+formatDuration(stats.integration_seconds)+' live accepted':' · Accepted duration unavailable')+
      (association.id===chosen?'':' · Another project');
    if(session.textContent!==text)session.textContent=text;
  }

  function paintProject(){
    paintPicker();
    paintSession();
    const project=data?.selected?.id===chosen?data.selected:null;
    const key=JSON.stringify([chosen,project,mode,error,!!data,loadedFor]);
    if(key===painted)return;
    painted=key;
    warning.textContent=error?(project?'Project refresh failed. Showing the last saved summary.':'Project information is unavailable. Retrying shortly.'):
      !project?(chosen?(loadedFor===chosen?'This project is unavailable. Choose another project.':'Loading project…'):
        data&&!entries.some(item=>!item.archived)?'Create a project from a saved composition in Picture Perfect.':''):'';
    warning.hidden=!warning.textContent;
    summary.hidden=!project;
    if(!project){
      clearTimeout(photoRetry);
      lastPreview=null;
      image.removeAttribute('src');image.hidden=true;
      return;
    }
    const simulated=project.mode==='simulator';
    const requested=project.goals.reduce((sum,goal)=>sum+goal.requested,0);
    const remaining=project.goals.reduce((sum,goal)=>sum+goal.remaining,0);
    intro.replaceChildren(el('h3',project.name),el('small',(simulated?'Holodeck · simulated':'Real observatory')+
      ' · Pinned R'+project.number+(project.archived?' · Archived':'')));
    if(project.reference!==lastPreview){
      clearTimeout(photoRetry);
      photoAttempt=0;
      lastPreview=project.reference;
      image.hidden=!lastPreview;
      if(lastPreview)image.src='/api/framing/v1/personal/'+lastPreview+'/preview';
      else image.removeAttribute('src');
    }
    const metrics=el('strong',simulated?formatDuration(requested-remaining)+' of '+formatDuration(requested)+' simulated goal time met':
      formatDuration(requested-remaining)+' finalized physical integration · '+formatDuration(remaining)+' remaining','wb-project-metric');
    body.replaceChildren(metrics);
    if(simulated){
      const progress=el('progress');
      progress.max=requested;progress.value=requested-remaining;
      progress.setAttribute('aria-label','Simulated integration goals');
      const fulfilled=project.goals.filter(goal=>goal.remaining===0).length;
      body.append(progress,el('small',fulfilled+' of '+count(project.goals.length,'objective')+' fulfilled'+
        (remaining?' · '+formatDuration(remaining)+' remaining':'')+' · Finalized sessions'));
    }else{
      const evidence=project.goals.map(goal=>project.historical_exposures[goal.id]).filter(Boolean);
      const accepted=evidence.reduce((sum,row)=>sum+row.accepted,0);
      const unknown=evidence.reduce((sum,row)=>sum+row.accepted_unknown_time,0);
      const seconds=evidence.reduce((sum,row)=>sum+row.accepted_us,0)/1e6;
      body.append(el('small',accepted?count(accepted,'accepted historical exposure')+
        (unknown?' · '+count(unknown,'unknown duration','unknown durations'):'')+
        (seconds?' · '+formatDuration(seconds)+' measured time':'')+' · Goal credit pending qualification':
        'Historical integration unassessed for goal credit'));
    }
    const coverage=project.coverage;
    const bands=Object.entries(coverage?.filters??{}).filter(([,row])=>row.acquired);
    const panels=new Set(project.goals.map(goal=>goal.field));
    const byFilter=new Map();
    for(const goal of project.goals)byFilter.set(goal.filter,(byFilter.get(goal.filter)??0)+goal.remaining);
    body.append(el('p',count(panels.size,panels.size===1&&!project.goals[0]?.panel?'field':'panel')+' · '+
      [...byFilter].map(([filter,time])=>names[filter]+' '+formatDuration(time)+' remaining').join(' · '),'wb-project-rollup'));
    const cover=el('p',undefined,'wb-project-coverage');
    cover.append(el('strong','Measured coverage'),document.createTextNode(' · '+
      (bands.length?bands.map(([band,row])=>names[band]+' '+range(row.acquired)).join(' · '):'Exposures unassessed')+
      (coverage?.reference?' · Reference only '+range(coverage.reference):'')));
    body.append(cover);
    if(coverage&&coverage.total&&coverage.total>bands.reduce((sum,[,row])=>sum+row.sources,0)){
      const assessed=bands.reduce((sum,[,row])=>sum+row.sources,0);
      body.append(el('small',assessed+' of '+count(coverage.total,'archived exposure')+' with assessed coverage'));
    }

    const context={field:project.root,project:project.id,from:'workbench'};
    actions.replaceChildren(
      link('Project details',href('/framing',context)),
      link('Open framing',href('/framing',{...context,open:'framing'})));
    const reason=error?'Refresh the project summary before continuing.':projectContinueReason(project,mode,remaining);
    if(reason){
      const disabled=el('button','Continue project');
      disabled.className='app-action app-primary';
      disabled.type='button';disabled.disabled=true;
      const explanation=el('small',reason);
      explanation.id='wb-project-continue-reason';
      disabled.setAttribute('aria-describedby',explanation.id);
      actions.prepend(disabled);actions.append(explanation);
    }else{
      actions.prepend(link('Continue project',href('/planner',{
        project:project.id,from:'workbench',
      })+'#plan',true));
    }

    const savedCoverage=new Map((coverage?.panels??[]).map(row=>[row.field+'|'+row.filter,row.acquired]));
    const reference=new Map((coverage?.reference_panels??[]).map(row=>[row.panel,row.acquired]));
    const list=el('ul',undefined,'wb-project-goals');
    const visibleGoals=project.goals.slice(0,16);
    for(const goal of visibleGoals){
      const row=el('li');
      row.append(el('strong',field(goal.panel)+' · '+names[goal.filter]+' · '+goal.seconds+' s per frame'));
      const evidence=project.historical_exposures[goal.id];
      const text=formatDuration(goal.requested)+' requested · '+(goal.remaining?
        formatDuration(goal.remaining)+' remaining':simulated?'Simulated time goal met':'Physical integration goal met');
      row.append(el('span',text));
      if(simulated)row.append(el('small',formatDuration(goal.simulated)+' simulated accepted'+
        (goal.surplus?' · '+formatDuration(goal.surplus)+' surplus':'')));
      else {
        let historical='Historical integration unassessed';
        if(evidence){
          historical=count(evidence.accepted,'accepted','accepted')+
            (evidence.accepted_unknown_time?' · '+count(evidence.accepted_unknown_time,'unknown duration','unknown durations'):'')+
            (evidence.accepted_us?' · '+formatDuration(evidence.accepted_us/1e6)+' measured time':'')+
            (evidence.disputed?' · '+count(evidence.disputed,'disputed','disputed'):'')+' · Goal credit pending';
        }
        row.append(el('small',formatDuration(goal.physical||0)+' finalized physical integration'),
          el('small',historical),el('small','Exposure coverage '+range(savedCoverage.get(goal.field+'|'+goal.filter))+
          (reference.has(goal.panel)?' · Reference '+range(reference.get(goal.panel)):'')));
      }
      list.append(row);
    }
    const summaryLabel=el('summary','Panel and filter objectives · '+project.goals.length);
    objectives.replaceChildren(summaryLabel,list);
    if(project.goals.length>visibleGoals.length)objectives.append(link('See all objectives in Project details',href('/framing',context)));
  }

  function retry(){
    if(!root.isConnected||document.hidden)return;
    due=0;
    update(readback,mode);
  }

  function update(observe,realm){
    readback=observe;
    mode=realm;
    // Observe supplies plan_visit only after it verifies the acquired field,
    // requested filter and session. Mount display state is a separate readback.
    const verified=observe?.source==='simulator'&&observe.operating_context?.mode==='simulator'&&
      observe.phase==='imaging'&&observe.plan_visit?.session===observe.id&&ID.test(observe.id);
    active=verified?{id:observe.id,stats:observe.stats}:null;
    const current=JSON.stringify([chosen,active?.id,observe?.recorded_outcome,mode]);
    if(current!==snapshotKey){snapshotKey=current;due=0;}
    paintSession();
    if(inFlight||!root.isConnected||document.hidden||Date.now()<due)return;
    inFlight=true;
    due=Date.now()+20000;
    const args={widget:'1',...(chosen?{id:chosen}:{}),...(active?{session:active.id}:{})};
    void request(href('/api/projects/v1',args)).then(result=>{
      if(current!==snapshotKey)return;
      entries=result.projects;
      data=result;loadedFor=chosen;error=false;
      paintProject();
    }).catch(()=>{
      if(current!==snapshotKey)return;
      error=true;
      due=Date.now()+6000;
      paintProject();
    }).finally(()=>{
      inFlight=false;
      if(current!==snapshotKey)retry();
    });
  }

  select.onchange=()=>{
    chosen=ID.test(select.value)?select.value:'';
    error=false;
    try{if(chosen)localStorage.setItem(KEY,chosen);else localStorage.removeItem(KEY);}catch{}
    paintProject();
    retry();
  };
  window.addEventListener('storage',event=>{
    if(event.key!==KEY)return;
    chosen=ID.test(event.newValue)?event.newValue:'';
    error=false;
    paintProject();
    retry();
  });
  return {update,retry};
}
