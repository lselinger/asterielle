// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Decorative presentation only: no data requests, timers, persistence or device actions.
import {instrumentIcon} from '/instrument.js';

function decorate() {
  const ns='http://www.w3.org/2000/svg';
  const filterRoot=document.createElementNS(ns,'svg');
  filterRoot.classList.add('visual-filters');filterRoot.setAttribute('aria-hidden','true');
  const defs=document.createElementNS(ns,'defs'),filter=document.createElementNS(ns,'filter'),matrix=document.createElementNS(ns,'feColorMatrix');
  filter.id='night-technical-ink';filter.setAttribute('color-interpolation-filters','sRGB');
  matrix.setAttribute('type','matrix');matrix.setAttribute('values','.24 .30 .08 0 .04 .07 .08 .02 0 .012 .07 .08 .02 0 .012 0 0 0 1 0');
  filter.append(matrix);defs.append(filter);filterRoot.append(defs);document.body.append(filterRoot);
  document.querySelectorAll('.brand-mark').forEach(mark=>mark.replaceChildren(instrumentIcon('galaxy')));
  document.querySelectorAll('.nav-item:not([data-shell-view])').forEach(link=>{
    const label=link.textContent.toLowerCase(),name=label.includes('planner')?'plan':label.includes('equipment')?'telescope':label.includes('alignment')?'alignment':label.includes('settings')||label.includes('diagnostic')?'settings':'home';
    let icon=link.querySelector(':scope > span');
    if(!icon){icon=document.createElement('span');link.prepend(icon);}
    icon.setAttribute('aria-hidden','true');icon.replaceChildren(instrumentIcon(name));
    for(const child of link.childNodes)if(child.nodeType===Node.TEXT_NODE)child.textContent=child.textContent.replace(/^[\s◈◉⌖⚙☷✧]+/,' ');
  });
  const headings={'.eq-details':'layers','.eq-live':'sessions','.eq-health':'connection','.eq-environment':'weather','.eq-capabilities':'layers'};
  Object.entries(headings).forEach(([selector,name])=>{
    const icon=document.querySelector(selector+' > h3 > span');if(icon)icon.replaceChildren(instrumentIcon(name));
  });
  const status=document.querySelector('.eq-status > span');if(status)status.replaceChildren(instrumentIcon('connection'));
  const actions={'eq-picture':'imaging','eq-inspect':'layers'};
  Object.entries(actions).forEach(([id,name])=>{
    const button=document.getElementById(id);if(!button)return;
    // Keep the original accessible label and the existing event target.
    if(id==='eq-picture')button.textContent=button.textContent.replace('▣ ','');
    const icon=instrumentIcon(name);icon.classList.add('eq-action-icon');button.prepend(icon);
  });
  document.querySelectorAll('.eq-actions a').forEach(link=>{
    const name=link.getAttribute('href').includes('welcome')?'settings':link.getAttribute('href').includes('#')?'explore':'plan';
    const icon=instrumentIcon(name);icon.classList.add('eq-action-icon');link.prepend(icon);
  });
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',decorate,{once:true});else decorate();
