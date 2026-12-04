// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Blocking head script: apply local theme before stylesheet paint, with no fetch.
(() => {
  const key='openseestar.theme', names={'deep-space':'Deep Space',holodeck:'Holodeck',starship:'Starship','mission-control':'Mission Control','red-night-vision':'Red Night Vision'};
  let selected='deep-space',problem='';
  try {const value=JSON.parse(localStorage.getItem(key));if(value?.schema_version===1&&Object.hasOwn(names,value.theme))selected=value.theme;else if(value)problem='Stored theme version/value is unsupported; Deep Space applied without replacing it.';}
  catch {problem='Theme storage unavailable or invalid; defaults used.';}
  const apply=theme=>{document.documentElement.dataset.theme=theme;selected=theme;};
  apply(selected);
  try{const p=JSON.parse(localStorage.getItem('openseestar.shell.v1'));if(p?.schema_version===1&&['auto','compact','expanded'].includes(p.sidebar)&&['atmosphere','quiet'].includes(p.chrome)&&typeof p.artwork==='boolean'){document.documentElement.dataset.shellSidebar=p.sidebar;document.documentElement.dataset.shellChrome=p.chrome;document.documentElement.dataset.shellArtwork=p.artwork?'on':'off';}}catch{}
  window.addEventListener('storage',event=>{
    if(event.key!==key)return;
    try{const value=JSON.parse(event.newValue);if(value?.schema_version===1&&Object.hasOwn(names,value.theme)){apply(value.theme);const picker=document.getElementById('theme-select');if(picker)picker.value=value.theme;}}catch{}
  });
  window.OpenSeestarTheme={names,get:()=>selected,problem:()=>problem,set(theme){
    if(!Object.hasOwn(names,theme))throw new Error('Unknown theme');apply(theme);
    try{const old=localStorage.getItem(key);if(old)localStorage.setItem(key+'.backup',old);localStorage.setItem(key,JSON.stringify({schema_version:1,theme}));problem='';}
    catch{problem='Theme applied for this page only; browser storage is unavailable.';}return problem;
  }};
})();
