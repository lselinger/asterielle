// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
const $=id=>document.getElementById(id);
let state,working=false,draftCertificate=null,draftBaseline,reviewed;
const message=value=>{$('network-status').textContent=value;};
const securityMessage=value=>{$('security-operation').textContent=value;};
const review=$('network-review');
function trackDraft(){
 if(!draftBaseline)return;
 const pending=JSON.stringify(proposed())!==draftBaseline;
 $('network-draft').hidden=!pending;
 document.dispatchEvent(new CustomEvent('asterielle:settings-draft',{detail:{name:'Network access',dirty:pending}}));
}
async function read(){const r=await fetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});if(!r.ok)throw new Error('Settings are unavailable. Reload before trying again.');return r.json();}
function selectedAddresses(){
 if($('listener-mode').value==='all')return (state?.network?.interfaces||[]).filter(i=>i.address!=='127.0.0.1').map(i=>i.address);
 return [$('listener-interface').value].filter(Boolean);
}
function proposed(){
 const mode=$('network-mode').value,scope=mode==='local'?'loopback':$('listener-mode').value;
 return {mode:scope,address:scope==='loopback'?'127.0.0.1':scope==='all'?'0.0.0.0':$('listener-interface').value,
  port:$('listener-port').valueAsNumber,all_confirmed:scope==='all'&&$('listener-all-confirm').checked,
  protocol:mode==='lan-https'?'https':'http',http_acknowledged:mode==='lan-http'&&$('listener-http-confirm').checked,
  certificate_id:draftCertificate?.id||state?.config?.listener?.certificate_id||null};
}
function certificatePaint(){
 const n=state?.network;if(!n)return;
 const c=draftCertificate||n.certificate,ips=selectedAddresses(),covered=c?.valid&&ips.every(ip=>c.addresses?.includes(ip));
 $('certificate-state').textContent=c?.id?`${covered?'HTTPS certificate ready':c.state==='expired'?'Certificate expired':!covered?'Certificate needs renewal for this address':c.state} · ${c.source==='generated'?'Local Asterielle authority':'Imported certificate'}`:'No managed HTTPS certificate yet. Generate one here; no certificate commands are needed.';
 $('certificate-validity').textContent=c?.expires_at?`Valid from ${new Date(c.valid_from).toLocaleDateString()} until ${new Date(c.expires_at).toLocaleDateString()} · ${c.days_remaining} days remaining. This does not establish whether your phone trusts it.`:'';
 $('certificate-addresses').textContent=c?.addresses?.length?`Covered addresses: ${c.addresses.join(', ')}`:'';
 $('certificate-trust-state').textContent=c?.source==='imported'&&!c.ca_available?'This import has no public CA attached. Use your certificate issuer’s trust instructions; a server certificate is not a CA.':'Only the public CA is downloadable. Keep private keys on the observatory computer.';
 $('certificate-fingerprint').textContent=c?.ca_fingerprint_sha256?`Public CA SHA-256 fingerprint: ${c.ca_fingerprint_sha256}`:'';
 const download=$('download-public-ca');download.hidden=!c?.ca_available||(!n.certificate_admin&&!n.tls);
 if(c?.id)download.href=`/api/network/v1/ca?id=${encodeURIComponent(c.id)}`;
 $('generate-certificate').textContent=c?.id?'Renew certificate for selected address':'Generate local HTTPS certificate';
 $('generate-certificate').disabled=working||!n.certificate_admin||!n.generation_available||!ips.length;
 $('import-certificate').disabled=working||!n.certificate_admin||!n.generation_available||!ips.length;
 $('new-certificate-authority').disabled=working||!n.certificate_admin;
 for(const id of ['certificate-file','certificate-key-file'])$(id).disabled=working||!n.certificate_admin;
 $('certificate-local-help').textContent=!n.generation_available?'Certificate generation needs the complete Asterielle package with its reviewed cryptography runtime. No manual OpenSSL setup is required.':!n.certificate_admin?'Certificate changes are made on the observatory computer in Local Only mode. Choose Local Only in Network access, save, restart Asterielle, then return here. Existing certificates and telescope settings are kept.':'Private keys stay in your user data outside the application folder. Only the public CA certificate can be downloaded. Generating or importing does not restart anything.';
}
function form(){
 if(!state)return;const mode=$('network-mode').value,lan=mode!=='local',all=$('listener-mode').value==='all';
 $('network-lan-fields').hidden=!lan;$('listener-interface-field').hidden=!lan||all;$('listener-all-field').hidden=!lan||!all;
 $('network-http-warning').hidden=mode!=='lan-http';$('network-https-choice').hidden=mode!=='lan-https';
 $('listener-http-confirm').required=mode==='lan-http';$('listener-all-confirm').required=lan&&all;
 const p=proposed(),ips=p.mode==='loopback'?['127.0.0.1']:all?selectedAddresses():[p.address].filter(Boolean);
 $('network-proposed').textContent=Number.isInteger(p.port)&&ips.length?'Proposed URL after save & restart: '+ips.map(ip=>`${p.protocol}://${ip}:${p.port}`).join(' · '):'Choose an available interface and port to see your next URL.';
 $('network-browser-url').textContent=`This browser: ${location.origin}`;
 certificatePaint();
 trackDraft();
}
function draw(data){
 state=data;const n=data.network,c=data.config?.listener;if(!n||!c)return;
 $('network-current').textContent=`${n.current.address}:${n.current.port} · ${n.tls?'HTTPS':'HTTP'} · ${n.authentication?'Authentication required':'This computer only'}`;
 $('network-saved').textContent=`${c.address}:${c.port} · ${c.protocol.toUpperCase()} · ${c.mode==='loopback'?'Local only':c.mode==='all'?'All IPv4 networks':'Selected interface'}`;
 $('network-access-state').textContent=n.authentication?'This browser is authenticated.':'This listener serves the observatory computer only.';
 $('network-urls').replaceChildren(...n.urls.map(url=>{const a=document.createElement('a');a.href=url;a.textContent=url;const p=document.createElement('p');p.append(a);return p;}));
 $('listener-interface').replaceChildren(...n.interfaces.filter(i=>i.address!=='127.0.0.1').map(i=>new Option(`${i.address} · ${i.name}`,i.address)));
 if(c.mode==='interface'&&![...$('listener-interface').options].some(o=>o.value===c.address))$('listener-interface').append(new Option(`${c.address} · currently unavailable`,c.address));
 $('listener-interface').value=c.mode==='interface'?c.address:($('listener-interface').options[0]?.value||'');
 $('network-mode').value=c.mode==='loopback'?'local':c.protocol==='https'?'lan-https':'lan-http';
 $('listener-mode').value=c.mode==='all'?'all':'interface';$('listener-port').value=c.port;
 $('listener-all-confirm').checked=c.all_confirmed;$('listener-http-confirm').checked=c.http_acknowledged;
 $('network-logout').hidden=!n.authentication;draftBaseline=JSON.stringify(proposed());form();
 $('network-restart').hidden=!n.restart_required;
 message(n.restart_required?'Saved choices are not active yet. Finish hardware operations, disconnect owned equipment, then restart Asterielle. Your telescope does not need restarting.':'Your saved network choices match the running server.');
}
async function provision(action){
 if(working)return;working=true;form();$('save-network').disabled=true;
 try{
  const ips=selectedAddresses();if(!ips.length)throw new Error('Connect this computer to your local network and choose an interface.');
  let body={action,addresses:ips};
  if(action==='generate'){
   const replace=$('new-certificate-authority').checked||(draftCertificate||state.network.certificate)?.source==='imported';
   if(replace&&!window.confirm('Create a new local authority? Every client will need to trust the new public CA. Existing certificates are preserved.'))return;
   body={...body,previous_id:draftCertificate?.id||state.config.listener.certificate_id||null,new_authority:replace};
  }else{
   const cert=$('certificate-file').files[0],key=$('certificate-key-file').files[0];
   if(!cert||!key)throw new Error('Choose a server certificate and its matching private key on this computer.');
   if(cert.size>65536||key.size>65536)throw new Error('Each selected file must be at most 64 KiB.');
   body={...body,certificate:await cert.text(),private_key:await key.text()};
  }
  securityMessage(action==='generate'?'Preparing local HTTPS…':'Checking the selected certificate locally…');
  const fresh=await read(),r=await fetch('/api/network/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':fresh.csrf_token},body:JSON.stringify(body),signal:AbortSignal.timeout(15000)}),result=await r.json();
  if(!r.ok)throw new Error(result.error||'Certificate setup did not complete. Existing files are preserved.');
  draftCertificate=result.certificate;$('new-certificate-authority').checked=false;form();
  securityMessage('HTTPS is prepared. Verify and distribute the public CA, then review the listener in Network access.');
 }catch(error){securityMessage(error.message);}
 finally{working=false;$('certificate-file').value='';$('certificate-key-file').value='';$('save-network').disabled=false;form();}
}
async function install(){
 try{draw(await read());$('save-network').disabled=false;}catch(error){message(error.message);}
 for(const id of ['network-mode','listener-mode','listener-interface','listener-port','listener-all-confirm','listener-http-confirm']){
  $(id).addEventListener('input',form);
  $(id).addEventListener('change',form);
 }
 $('generate-certificate').addEventListener('click',()=>provision('generate'));$('import-certificate').addEventListener('click',()=>provision('import'));
 $('network-form').addEventListener('submit',event=>{
  event.preventDefault();if(working||!state?.config)return;
  try{
   const listener=proposed();
   if(!Number.isInteger(listener.port)||listener.port<1024||listener.port>65535)throw new Error('Choose a port from 1024 to 65535.');
   if(listener.mode==='all'&&!listener.all_confirmed)throw new Error('Confirm listening on all IPv4 interfaces, or choose one interface.');
   if(listener.mode!=='loopback'&&listener.protocol==='http'&&!listener.http_acknowledged)throw new Error('Acknowledge the HTTP warning, or choose recommended HTTPS.');
   if(listener.mode==='interface'&&!listener.address)throw new Error('No local IPv4 interface is available. Use Local Only for now.');
   if(listener.protocol==='https'){
    const c=draftCertificate||state.network.certificate;
    if(!c?.valid||!selectedAddresses().every(ip=>c.addresses?.includes(ip)))throw new Error('Generate or import a valid HTTPS certificate covering the selected address first.');
   }
   reviewed=listener;
   $('network-review-values').textContent=$('network-proposed').textContent;
   $('network-review-error').textContent='';
   review.showModal();
  }catch(error){message(error.message);}
 });
 $('network-review-back').onclick=()=>review.close();
 review.addEventListener('cancel',event=>{if(working)event.preventDefault();});
 $('network-confirm').onclick=async()=>{
  if(working||!reviewed)return;
  working=true;
  $('network-confirm').disabled=$('network-review-back').disabled=true;
  try{
   const listener=reviewed;
   const fresh=await read();if(!fresh.config)throw new Error('Settings need recovery; existing data is preserved.');
   if(JSON.stringify(fresh.config.listener)!==JSON.stringify(state.config.listener)){
    throw new Error('The saved listener changed in another window. Copy your draft values, then reload and review the latest listener.');
   }
   const response=await fetch('/api/settings/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':fresh.csrf_token},body:JSON.stringify({...fresh.config,listener}),signal:AbortSignal.timeout(5000)}),result=await response.json();
   if(!response.ok)throw new Error(result.error||'Save was not confirmed. Reload to check.');
   draftCertificate=null;const saved=await read();draw(saved);review.close();document.dispatchEvent(new CustomEvent('openseestar:network-saved',{detail:{config:saved.config}}));
   if(listener.mode!=='loopback')message(`Saved for the next server start. ${listener.protocol==='https'?'HTTPS will use the prepared certificate.':'HTTP LAN is unencrypted and requires the access code.'} Finish hardware sessions, then restart Asterielle normally. No TLS command-line options are needed.`);
  }catch(error){$('network-review-error').textContent=error.message;}
  finally{working=false;$('network-confirm').disabled=$('network-review-back').disabled=false;form();}
 };
 $('network-logout').addEventListener('click',async()=>{
  if(!$('unsaved-status').hidden&&!window.confirm('Sign out and leave Settings with unsaved changes?'))return;
  try{const fresh=await read(),r=await fetch('/api/access/v1',{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':fresh.csrf_token},body:JSON.stringify({action:'logout'}),signal:AbortSignal.timeout(5000)});if(!r.ok)throw new Error();document.dispatchEvent(new Event('asterielle:settings-signed-out'));location.assign('/access');}catch{securityMessage('Sign out was not confirmed. Check again before sharing this browser.');}
 });
}
install();
