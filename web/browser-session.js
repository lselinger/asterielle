// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Fail closed after an authentication rejection. Never retry a rejected command. */
let expired=false;
export const sessionExpired=()=>expired;
export async function sessionFetch(url,options){
 if(expired)throw new Error('Sign in again before continuing. No operation was replayed.');
 const response=await fetch(url,options);
 if(response.status!==401)return response;
 if(!expired){
  expired=true;document.dispatchEvent(new Event('openseestar:access-required'));
  // Preserve only page/hash navigation: no query parameters, tokens or actions.
  const page=['/','/planner','/imaging','/telescope-setup','/settings'].includes(location.pathname)?location.pathname:'/';
  const hash=/^#[a-z][a-z0-9-]{0,63}$/.test(location.hash)?location.hash:'';
  location.replace('/access?return='+encodeURIComponent(page+hash));
 }
 throw new Error('Browser sign-in is no longer accepted. Sign in again; no operation was replayed.');
}
