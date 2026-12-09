// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {modelSpecs} from '/model-specs.js';
import {modelArtwork,paintModelArt,installModelArt} from '/model-artwork.js';

// Read-only model/specification simulator. Never imports live dashboard or dispatch.
export async function installDeveloperModels(){
 const host=document.getElementById('simulator-controls');if(!host)return;
 try{
  const response=await fetch('/api/developer/models/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});
  if(!response.ok)return;const config=await response.json();
  if(config.source!=='synthetic_fixture'||config.physical_commands!==false||config.device_discovery!==false||JSON.stringify(config.models)!==JSON.stringify(['s30','s30-pro','s50','s50-pro','unknown']))return;
  const node=(tag,text)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;return e;};
  const lab=node('details');lab.id='developer-model-lab';lab.className='developer-model-lab';lab.setAttribute('aria-label','Developer-only model simulator');
  lab.append(node('summary','Developer model simulator'),node('p','DEVELOPER ONLY · SYNTHETIC MODEL SELECTION · NO DEVICE CONNECTION'),node('p','This isolated model bench is independent of the generic telemetry fixture below. Published specifications are not device readings.'));
  const label=node('label','Simulated model'),select=node('select');select.id='developer-model-select';
  for(const key of config.models)select.append(new Option(modelSpecs[key]?.name||'Unknown / disconnected model',key));label.append(select);lab.append(label);
  const grid=node('div');grid.className='developer-model-grid';const figure=node('figure'),image=node('img');image.className='model-illustration';image.hidden=true;
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),use=document.createElementNS(svg.namespaceURI,'use');svg.setAttribute('viewBox','0 0 500 510');svg.setAttribute('role','img');svg.setAttribute('aria-label','Synthetic model illustration, not a live telescope');svg.append(use);
  const caption=node('figcaption');figure.append(image,svg,caption);const facts=node('div'),specs=node('dl'),capabilities=node('dl'),source=node('a','Existing published specification source');source.rel='noreferrer';
  facts.append(node('h3','Published reference · not an observation'),specs,source,node('h3','Isolated simulation capabilities'),capabilities,node('p','Model identity cannot establish an Alpaca interface or hardware permission. Synthetic previews and published sensor geometry are templates only. No motion, exposure, tracking or discovery is dispatched.'));
  grid.append(figure,facts);lab.append(grid);lab.dataset.workspace='observatory';document.getElementById('simulator-connect').before(lab);
  const renderMode=()=>{lab.hidden=document.body.dataset.mode!=='simulator'||document.body.dataset.workspace!=='observatory';};
  new MutationObserver(renderMode).observe(document.body,{attributes:true,attributeFilter:['data-mode','data-workspace']});renderMode();
  installModelArt({image,figure:lab});
  function rows(target,items){target.replaceChildren(...items.map(([name,value])=>{const row=node('div');row.append(node('dt',name),node('dd',value));return row;}));}
  function paint(){
   const key=select.value,spec=modelSpecs[key],known=!!modelArtwork[key];
   paintModelArt({image,use,figure:lab,caption},key,spec?.name,true);
   rows(specs,known?[['Model',spec.name],['Aperture',spec.aperture],['Focal length',spec.focal],['Sensor',spec.sensor],['Sensor geometry',spec.resolution],['Pixel pitch',spec.pixel_source?spec.pixel:'Not independently sourced']]:[['Model identity','Unknown'],['Specifications','Unavailable · no model assumed']]);
   source.hidden=!known;if(known)source.href=spec.url;
   rows(capabilities,[['Fixture state',known?'Known model template · simulated':'Disconnected · model unknown'],['Illustration',known?'Available · existing illustrative asset':'Neutral unidentified-model placeholder'],['Synthetic sensor template',known?spec.resolution+' · published, not read from a camera':'Unavailable'],['Physical Alpaca capabilities','Unknown · not inferred from model'],['Secondary camera interface','Unknown · requires independent interface evidence'],['Physical commands','Unavailable · this simulator has no dispatch path']]);
  }
  select.onchange=paint;paint();
 }catch{/* Developer facility is absent on normal/LAN deployments. */}
}
