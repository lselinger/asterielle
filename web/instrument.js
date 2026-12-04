// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Original decorative line-art. No sensor scales, pointing or hardware state.
const names=new Set(['telescope','camera','alignment','filter','power','storage','thermal','plan','sky','home','explore','imaging','gallery','sessions','settings','weather','connection','mount','galaxy','layers','workbench','targets','follow','info','pulse']);
const SVG_NS='http://www.w3.org/2000/svg';
let sprite;
function loadSprite(){
  sprite ||= fetch('/instrument-symbols.svg').then(response=>{
    if(!response.ok) throw new Error('Instrument artwork unavailable');
    return response.text();
  }).then(markup=>new DOMParser().parseFromString(markup,'image/svg+xml')).catch(()=>null);
  return sprite;
}

export function instrumentIcon(name,{tile=false}={}){
  const svg=document.createElementNS(SVG_NS,'svg'),use=document.createElementNS(SVG_NS,'use');
  svg.setAttribute('viewBox','0 0 64 64');svg.setAttribute('aria-hidden','true');svg.setAttribute('focusable','false');svg.classList.add('instrument-icon');
  const nameInSprite=names.has(name)?name:'sky';
  use.setAttribute('href','/instrument-symbols.svg#'+nameInSprite);
  svg.append(use);
  if(tile){
    svg.classList.add('observatory-tile');
    use.setAttribute('transform','translate(9 9) scale(.72)');
    // Inline the local symbol so the theme palette resolves on each stroke,
    // including browsers that don't inherit CSS variables across external use.
    loadSprite().then(source=>{
      const symbol=source?.getElementById(nameInSprite);
      if(!symbol)return;
      const glyph=document.createElementNS(SVG_NS,'g');
      glyph.setAttribute('transform','translate(9 9) scale(.72)');
      glyph.setAttribute('stroke-width',symbol.getAttribute('stroke-width')||'3');
      for(const element of symbol.children)glyph.append(document.importNode(element,true));
      for(const accent of glyph.querySelectorAll('[stroke^="var(--instrument-accent"]')){
        accent.removeAttribute('stroke');
        accent.classList.add('instrument-accent');
      }
      use.replaceWith(glyph);
    });
  }
  return svg;
}
