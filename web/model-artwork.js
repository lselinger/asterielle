// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Existing project illustrations, referenced from the Phase 1AI provenance record.
// One mapping for all themes. Published specifications never establish live support.
export const modelArtwork=Object.freeze(Object.fromEntries(['s30','s30-pro','s50','s50-pro'].map(key=>[key,Object.freeze({raster:`/visual/${key}.webp`,fallback:`/seestar-models.svg#${key}`,provenance:'docs/design/phase-1ai-assets.md',kind:'existing illustrative render; not a photograph or measured pose'})])));
export function identifiedModel(profile){
 return profile?.identity_confidence==='advertised_model'&&Object.hasOwn(modelArtwork,profile.model_key)?profile.model_key:'unknown';
}
export function paintModelArt({image,use,figure,caption},key,name,synthetic=false){
 image.classList.add('operational-media');
 const asset=modelArtwork[key],known=!!asset;figure.dataset.model=known?key:'unknown';
 const fallback=asset?.fallback||'/seestar-models.svg#unknown';if(use.getAttribute('href')!==fallback)use.setAttribute('href',fallback);
 if(!known){image.hidden=true;image.removeAttribute('src');figure.classList.remove('model-ready');}
 else if(image.getAttribute('src')!==asset.raster){figure.classList.remove('model-ready');image.hidden=true;image.src=asset.raster;}
 image.alt=`${synthetic?'Synthetic model selection · ':''}${name||'Unidentified telescope'} project illustration; pose is not live telemetry`;
 if(caption)caption.textContent=`${synthetic?'SIMULATED · ':''}${name||'Unidentified model'} · illustrative pose`;
}
export function installModelArt({image,figure}){
 image.addEventListener('load',()=>{const asset=modelArtwork[figure.dataset.model];if(!asset||image.getAttribute('src')!==asset.raster||image.currentSrc!==new URL(asset.raster,location.href).href||!image.naturalWidth)return;image.hidden=false;figure.classList.add('model-ready');});
 image.addEventListener('error',()=>{image.hidden=true;figure.classList.remove('model-ready');});
}
