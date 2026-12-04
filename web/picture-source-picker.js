// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {activePicture,capturePicture,datasetPath,sessionPath,exposureSource,nativePicture,parsePictureSource,recordedPicture} from '/picture-sources.js';

const node=(tag,text)=>{const element=document.createElement(tag);if(text)element.textContent=text;return element;};
const choice=(label,value)=>new Option(label,value);

export function pictureSourcePicker({label,binding,change}){
 const root=node('div');
 root.className='picture-source-picker';
 const filter=node('input');
 filter.type='search';filter.placeholder='Filter image sources';filter.setAttribute('aria-label','Search image sources');
 const select=node('select');select.setAttribute('aria-label',label);
 const originalGroup=node('div');originalGroup.hidden=true;
 const originalFilter=node('input');
 originalFilter.type='search';originalFilter.placeholder='Filter original filenames';originalFilter.setAttribute('aria-label','Search original exposures');
 const original=node('select');original.setAttribute('aria-label','Original exposure');
 const open=node('button','Show original');open.type='button';
 const status=node('small');status.setAttribute('role','status');
 originalGroup.append(originalFilter,original,open,status);
 root.append(filter,select,originalGroup);
 let groups=[], key, browse=null, files=[], pending=null;
 function add(parent,label,value){
  const term=filter.value.trim().toLowerCase();
  if(!term||value==='follow'||value===key||parent.label?.toLowerCase().includes(term)||label.toLowerCase().includes(term)){
   parent.append(choice(label,value));
  }
 }
 function render(){
  select.replaceChildren();
  add(select,'Follow Observe','follow');
  for(const [name,rows] of groups){
   const group=node('optgroup');group.label=name;
   for(const [label,value] of rows)add(group,label,value);
   if(group.childElementCount)select.append(group);
  }
  if(key&&!Array.from(select.options).some(option=>option.value===key))select.add(choice(['exposure','session-exposure'].includes(parsePictureSource(key)?.kind)?parsePictureSource(key).file:'Selected source unavailable',key));
  select.value=browse?'originals:'+browse:(key||'follow');
 }
 function renderOriginals(){
  const old=original.value,term=originalFilter.value.trim().toLowerCase();
  original.replaceChildren(...files.filter(file=>file.toLowerCase().includes(term)).map(file=>choice(file,file)));
  if(files.includes(old))original.value=old;
  open.disabled=!original.value;
 }
 async function originals(id){
  const [scope,key]=id.split(':');
  if(browse!==id){
   browse=id;files=[];originalFilter.value='';renderOriginals();
  }
  originalGroup.hidden=false;
  if(pending===id||files.length)return;
  pending=id;status.textContent='Reading original exposures…';
  try{
   const response=await fetch((scope==='session'?sessionPath:datasetPath)(key,'originals'),{cache:'no-store',signal:AbortSignal.timeout(6000)});
   if(!response.ok)throw Error();
   const data=await response.json();
   if(browse!==id)return;
   files=data.originals||[];
   status.textContent=files.length?files.length+' originals':'No available originals.';
   renderOriginals();
  }catch{
   if(browse===id)status.textContent='Originals unavailable. Re-select the collection to retry.';
  }finally{if(pending===id)pending=null;}
 }
 filter.addEventListener('input',render);
 originalFilter.addEventListener('input',renderOriginals);
 original.addEventListener('change',()=>{open.disabled=!original.value;});
 open.addEventListener('click',()=>{
  if(!browse||!original.value)return;
  const [scope,id]=browse.split(':');
  change(exposureSource(id,original.value,scope==='session'));
 });
 select.addEventListener('change',()=>{
  if(select.value.startsWith('originals:'))void originals(select.value.slice(10));
  else {
   browse=null;originalGroup.hidden=true;
   const value=select.value;
   change(value==='follow'||value.includes(':')?value:'capture:'+value);
  }
 });
 return {root, update(library,captures,active){
  key=binding()||'follow';
  const next=new Map();
  const add=(name,label,value)=>{
   if(!next.has(name))next.set(name,[]);
   next.get(name).push([label,value]);
  };
  const live=active?.source==='recorded'&&active.busy&&activePicture(active,true);
  if(live)add('Current replay','Follow this replay · '+(live.name||'Recorded Sky'),live.archive);
  for(const collection of library?.recorded_datasets||[]){
   const native=nativePicture(collection);
   if(native.display)add(collection.name,native.description,native.archive);
   if(collection.available!==false&&collection.original_count!==0)add(collection.name,'Browse original exposures','originals:collection:'+collection.id);
  }
  for(const row of library?.recorded_history||[]){
   if(row.qualification&&key!=='recorded:'+row.id)continue;
   const entry=recordedPicture(row);
   if(row.products?.includes('preview'))add(entry.name,entry.description+(row.outcome==='stopped'?' · partial':''),entry.archive);
   if(row.source==='alpaca'&&row.has_originals){
    const stamp=row.ended_at?new Date(row.ended_at).toLocaleString():null;
    add(entry.name,['Browse camera exposures',stamp].filter(Boolean).join(' · '),'originals:session:'+row.id);
   }
  }
  for(const capture of captures||[]){
   if(capture.state!=='available'||!capture.preview_available)continue;
   const entry=capturePicture(capture);
   add('Other saved captures',entry.description,entry.id);
  }
  // Retain the legacy capture option values used by saved Workbench layouts.
  const source=parsePictureSource(key);
  if(source?.kind==='capture')key=source.id;
  const entries=[...next];
  if(JSON.stringify(entries)!==JSON.stringify(groups)||select.dataset.binding!==key){
   groups=entries;select.dataset.binding=key;render();
  }
 }};
}
