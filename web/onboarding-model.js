// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
export function numericIP(value) {
  if (typeof value !== 'string' || value.length > 64 || value.includes('%') || value.trim() !== value) return null;
  if (/^(\d{1,3}\.){3}\d{1,3}$/.test(value)) {
    const parts=value.split('.');
    if(parts.some(v=>Number(v)>255||String(Number(v))!==v))return null;
    if(Number(parts[0])===0||Number(parts[0])>=224||value==='255.255.255.255')return null;
    return value;
  }
  if(!/^[0-9a-fA-F:]+$/.test(value)||!value.includes(':'))return null;
  try {const normalized=new URL(`http://[${value}]/`).hostname.slice(1,-1);if(normalized==='::'||normalized.startsWith('ff')||normalized.startsWith('::ffff:'))return null;return normalized;}catch{return null;}
}
export function discoveryView(result) {
  const states={searching:'Searching only when authorized…',discovered:'Choose a verified telescope.',none_found:'No verified telescope found. Manual IP entry remains available.',blocked:'Discovery blocked: live Station Mode discovery is not yet qualified. Enter an IP manually.',error:'Discovery unavailable. No connection was attempted; enter an IP manually.'};
  const state=Object.hasOwn(states,result?.state)?result.state:'error';
  // An IP packet source is not sufficient to identify a telescope.
  const devices=Array.isArray(result?.devices)&&result?.source==='qualified_native' ? result.devices.filter(d=>d?.telescope_verified===true&&numericIP(d.ip)).slice(0,32):[];
  const effective=state==='discovered'&&!devices.length?'none_found':state;
  return {state:effective,devices,message:states[effective]};
}
export async function validateCredential(bytes,subtle) {
  if(!(bytes instanceof Uint8Array)||bytes.length===0||bytes.length>65536)return {valid:false,message:'Choose one PEM file no larger than 64 KiB.'};
  let der;
  try {
    const text=new TextDecoder('utf-8',{fatal:true}).decode(bytes);
    const match=text.match(/^-----BEGIN (PRIVATE KEY|ENCRYPTED PRIVATE KEY|RSA PRIVATE KEY)-----\r?\n([A-Za-z0-9+/=\r\n]+)-----END \1-----[\r\n\t ]*$/);
    if(!match)return {valid:false,message:'Not a single supported PEM private-key block.'};
    if(match[1]!=='PRIVATE KEY')return {valid:false,message:'This format needs explicit standalone validation. Encrypted keys and PKCS#1 are never uploaded or decrypted here.'};
    if(!subtle)return {valid:false,message:'Local browser cryptography unavailable. Use an existing secure localhost browser or standalone validation.'};
    der=Uint8Array.from(atob(match[2].replace(/[\r\n]/g,'')),c=>c.charCodeAt(0));
    const key=await subtle.importKey('pkcs8',der,{name:'RSASSA-PKCS1-v1_5',hash:'SHA-1'},false,['sign']);
    const size=key.algorithm.modulusLength,exponent=Array.from(key.algorithm.publicExponent);
    if(size<2048||size>8192||size%256||exponent.join(',')!=='1,0,1')return {valid:false,message:'RSA parameters do not meet the supported local key policy.'};
    return {valid:true,message:`RSA ${size}-bit PEM validated in this browser only. Device trust and authorization remain unverified.`};
  } catch {return {valid:false,message:'PEM validation failed. No file contents were uploaded or saved.'};}
  finally {der?.fill(0);bytes.fill(0);}
}
