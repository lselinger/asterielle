// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
export const capturePreferencesKey='openseestar.observe.capture-settings.v1';
export function rememberFilterChoice(name){
  const filter=({'IR/CUT':'ircut',IR:'ircut',LP:'lp',ircut:'ircut',lp:'lp'})[name];
  if(!filter)return;
  try{
    const stored=JSON.parse(localStorage.getItem(capturePreferencesKey)||'null');
    const settings=stored&&typeof stored==='object'&&!Array.isArray(stored)?stored:
      {seconds:10,minutes:null,focus:true,save_subs:true};
    localStorage.setItem(capturePreferencesKey,JSON.stringify({...settings,filter}));
  }catch{/* State remains visible when browser storage is unavailable. */}
}
