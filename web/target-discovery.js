// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Explicit identity review only. No telescope/pointing or acquisition endpoints.
export function installTargetDiscovery({onAdd,onSelect,canAdd=()=>false,onFrame,typeLabel,scope=document}){
 const input=scope.querySelector('[id="target-search"], [data-identity="target-search"]'),list=scope.querySelector('[id="identity-suggestions"], [data-identity="identity-suggestions"]'),message=scope.querySelector('[id="identity-message"], [data-identity="identity-message"]'),review=scope.querySelector('[id="identity-review"], [data-identity="identity-review"]');
 let generation=0,choiceGeneration=0,timer=null,matches=[],active=-1,selected=null,controller=null;
 const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
 const prefix=list.id||'catalogue-suggestions';list.id=prefix;
 input.setAttribute('role','combobox');input.setAttribute('aria-autocomplete','list');input.setAttribute('aria-controls',list.id);input.setAttribute('aria-expanded','false');
 function close(){list.hidden=true;active=-1;input.setAttribute('aria-expanded','false');input.removeAttribute('aria-activedescendant');}
 function highlight(index){active=index;for(const [i,n]of [...list.children].entries())n.setAttribute('aria-selected',String(i===active));input.setAttribute('aria-activedescendant',list.children[active].id);list.children[active].scrollIntoView({block:'nearest'});}
 function describe(m){const relation={contains:'contained in',part_of:'contains',associated_with:'associated with',overlaps:'overlaps',same_object:'same object as'};const ngc=m.target.identifiers.filter(v=>/^NGC\s/i.test(v));return `${m.target.name} · ${ngc.length>1?ngc.join(' / '):m.target.identifiers[0]||m.target.id} · ${typeLabel(m.target.type)} · ${m.match_kind==='related'?'related: '+relation[m.via.relation]+' '+m.via.name:m.match_kind==='designation'?'designation match':m.match_kind==='common_name'?'common name':'name fragment'}${m.planning_available?'':' · position unresolved; discovery only'}`;}
 function showSuggestions(){if(!matches.length)return;list.hidden=false;input.setAttribute('aria-expanded','true');}
 async function request(query,signal=controller?.signal){const r=await fetch('/api/catalogue/v1/discover?'+new URLSearchParams({q:query,limit:'8'}),{signal});const data=await r.json();if(!r.ok)throw new Error(data.error||'Identity discovery unavailable');return data;}
 async function browse(id){const token=++choiceGeneration;try{const data=await request(id,AbortSignal.timeout(5000)),m=data.matches.find(m=>m.target.id===id);if(token!==choiceGeneration)return;if(!m)throw new Error('Related identity unavailable');select(m);}catch(e){if(token===choiceGeneration)message.textContent=e.message;}}
 function select(m){
  choiceGeneration++;selected=m;close();
  if(onSelect?.(m)){
   review.hidden=true;
   review.dispatchEvent(new CustomEvent('openseestar:target-reviewed',{bubbles:true,detail:m.target}));
   return;
  }
  review.hidden=false;review.replaceChildren();const t=m.target,title=node('h3',t.name);title.tabIndex=-1;
  review.append(title,node('p',`${t.id} · ${typeLabel(t.type)} · ${m.match_kind==='related'?'Related identity, not an alias':'Explicitly selected identity'}`));
  review.append(node('p',m.planning_available?`Planning position: RA ${t.ra_hours.toFixed(5)} h · Dec ${t.dec_degrees.toFixed(5)}° · ${t.frame} · this record only`:'Planning unavailable: no coordinate admitted for this identity. No other object’s position will be substituted.'));
  if(t.identity_note)review.append(node('p',t.identity_note));
  const actions=node('div');actions.className='target-actions';
  if(m.planning_available)for(const [label,intent] of [['GoTo','goto'],['Image Now','image']]){
   const link=node('a',label);link.className='button';
   link.href='/observe?'+new URLSearchParams({target:t.id,intent});
   actions.append(link);
  }
  if(onAdd){
   const add=node('button','Add to Plan');add.type='button';add.dataset.identity='identity-add';if(input.id==='target-search')add.id='identity-add';
   add.dataset.guideId='target.add';add.dataset.guideTarget=t.id;
   add.disabled=!m.planning_available||!canAdd();add.onclick=()=>onAdd(t);actions.append(add);
  }
  if(onFrame&&m.planning_available){
   const frame=node('button','Create photographic framing');frame.type='button';frame.onclick=()=>onFrame(t);actions.append(frame);
  }
  review.append(actions);
  const details=node('details'),summary=node('summary','Identity evidence & related objects');details.append(summary);
  if(t.position_role)details.append(node('p','Position role · '+t.position_role.replaceAll('_',' ')));
  details.append(node('p','Source designations: '+t.identifiers.join(' · ')));
  for(const p of t.provenance||[]){const line=node('p',`${p.dataset} · ${p.source_id} · ${p.version} · ${p.licence} · `);if(/^https:\/\//.test(p.url||'')){const a=node('a','Source');a.href=p.url;a.target='_blank';a.rel='noopener noreferrer';line.append(a);}details.append(line);}
  for(const e of t.assertion_evidence||[])details.append(node('p',e.claim+' · '+e.status));
  for(const edge of m.relationships||[]){const button=node('button',`${edge.relation.replaceAll('_',' ')}: ${edge.name} · review identity`);button.type='button';button.onclick=()=>browse(edge.id);details.append(button);for(const e of edge.evidence){const p=node('p',`${e.claim} · ${e.status} · `),a=node('a','Source');a.href=e.url;a.target='_blank';a.rel='noopener noreferrer';p.append(a);details.append(p);}}
  if(!(m.relationships||[]).length)details.append(node('p','No reviewed relationship is attached here; spatial proximity is not an identity assertion.'));
  review.append(details);review.dispatchEvent(new CustomEvent('openseestar:target-reviewed',{bubbles:true,detail:t}));title.focus();
 }
 async function search(){
  const q=input.value.trim(),token=++generation;controller?.abort();close();matches=[];if(!q){message.textContent='Search a designation or name. Selection is explicit; related objects keep their own identities.';return;}
  controller=new AbortController();message.textContent='Checking the offline identity index…';
  try{const data=await request(q);if(token!==generation)return;matches=data.matches;message.textContent=data.message;
   if(data.direct_total>8){
    const link=node('a','See all matching targets');link.href='/planner?'+new URLSearchParams({q})+'#explore';
    if(location.pathname!=='/planner'||document.body.dataset.task==='plan')message.append(' ',link);
    else message.append(' Browse the paginated catalogue results below.');
   }
   list.replaceChildren(...matches.map((m,i)=>{const n=node('div',describe(m));n.id=prefix+'-option-'+i;n.setAttribute('role','option');n.setAttribute('aria-selected','false');n.onpointerdown=e=>e.preventDefault();n.onclick=()=>select(m);return n;}));if(document.activeElement===input)showSuggestions();}
  catch(e){if(token===generation&&e.name!=='AbortError')message.textContent='Identity discovery unavailable. Existing catalogue cards and saved plans are unchanged.';}
 }
 function reset(){generation++;choiceGeneration++;selected=null;review.hidden=true;controller?.abort();close();matches=[];clearTimeout(timer);timer=setTimeout(search,180);}
 input.addEventListener('input',reset);
 input.addEventListener('focus',showSuggestions);input.addEventListener('blur',close);
 input.addEventListener('keydown',e=>{if(e.key==='Escape'){e.preventDefault();close();return;}if(e.key==='Tab'){close();return;}if(e.key==='Enter'){if(!list.hidden&&active>=0){e.preventDefault();select(matches[active]);}return;}if(['ArrowDown','ArrowUp'].includes(e.key)&&matches.length){e.preventDefault();showSuggestions();highlight(active<0?(e.key==='ArrowDown'?0:matches.length-1):(active+(e.key==='ArrowDown'?1:matches.length-1))%matches.length);}});
 if(input.value.trim())search();
 return {reset,refresh(){const b=scope.querySelector('[id="identity-add"], [data-identity="identity-add"]');if(b)b.disabled=!selected?.planning_available||!canAdd();}};
}
