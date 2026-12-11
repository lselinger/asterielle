// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
// Hidden development facility. Never clears an entire storage namespace.
const KEYS=['openseestar.planner','openseestar.planner.backup','openseestar.theme','openseestar.theme.backup','openseestar.observatory','openseestar.environment'];
export function clearOwnedBrowserState(scope, stores=[localStorage,sessionStorage]) {
  for(const storage of stores) {
    if(scope==='full'){
      for(const key of KEYS)storage.removeItem(key);
      for(const key of KEYS)if(storage.getItem(key)!==null)throw new Error('Browser configuration could not be cleared. Retry browser completion before using the app.');
    }else if(scope==='onboarding'){
      storage.removeItem('openseestar.observatory');
      storage.removeItem('openseestar.environment');
      if(storage.getItem('openseestar.observatory')!==null||storage.getItem('openseestar.environment')!==null)throw new Error('View/weather preference reset failed');
      for(const key of KEYS.filter(key=>key.startsWith('openseestar.planner'))){
        const raw=storage.getItem(key);if(raw===null)continue;
        const state=JSON.parse(raw);
        if(state?.schema_version!==1||!Array.isArray(state.plans)||!Array.isArray(state.sites)||!Number.isSafeInteger(state.revision)||state.revision<0||state.revision>=Number.MAX_SAFE_INTEGER)throw new Error('Saved planner schema cannot be safely unselected. Export it, or choose full reset.');
        if(state.selected_plan_id===null)continue;
        state.selected_plan_id=null;state.revision++;
        storage.setItem(key,JSON.stringify(state));
        if(JSON.parse(storage.getItem(key)).selected_plan_id!==null)throw new Error('Plan selection reset failed');
      }
    }else throw new Error('Unknown reset scope');
  }
}

export function installDeveloperTools() {
  const mount=()=>{
    if(document.getElementById('application-version'))return;
    const version=document.createElement('button');version.id='application-version';version.className='developer-version';version.type='button';version.textContent='Asterielle';version.setAttribute('aria-label','Application version');
    (document.querySelector('footer')||document.querySelector('main')||document.body).append(version);
    fetch('/api/application/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)})
      .then(response=>response.ok?response.json():null).then(identity=>{
        if(!identity?.version_label)return;
        version.textContent='Asterielle '+identity.version_label;
        if(identity.revision)version.title='Build '+identity.revision;
      }).catch(()=>{});
    const channel=typeof BroadcastChannel==='function'?new BroadcastChannel('openseestar-configuration'):null;
    channel?.addEventListener('message',event=>{if(event.data?.type==='configuration-reset-complete')location.replace('/welcome');});
    let clicks=0,token=null,panel=null,scope=null,pending=null;
    const api=async value=>{
      if(!token||!value){const response=await fetch('/api/settings/v1',{cache:'no-store',signal:AbortSignal.timeout(5000)});token=(await response.json()).csrf_token;}
      const response=await fetch('/api/developer/v1',value?{method:'POST',headers:{'Content-Type':'application/json','X-OpenSeestar-CSRF':token},body:JSON.stringify(value),signal:AbortSignal.timeout(10000)}:{cache:'no-store',signal:AbortSignal.timeout(5000)});
      const result=await response.json();if(!response.ok)throw new Error(result.error||'Developer tools unavailable');if(result.csrf_token)token=result.csrf_token;return result;
    };
    const message=text=>{document.getElementById('developer-status').textContent=text;};
    const download=value=>{
      const link=document.createElement('a');link.href=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}));link.download='openseestar-private-configuration-export.json';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    };
    const inventory=async()=>{
      try{const value=await api();pending=value.pending;for(const button of panel.querySelectorAll('[data-reset-scope]'))button.disabled=value.blocked;
        message(value.blocked?'Reset unavailable: a live interface, pending operation or uncertain ownership must be resolved first.':pending?'A previous reset awaits recovery/browser completion. Repeat its scope to finish safely.':'Developer mode enabled. Reset touches only inventoried Asterielle configuration; images, catalogue and unrelated storage remain.');
      }catch(error){message(error.message);}
    };
    version.addEventListener('click',async()=>{
      if(++clicks<7)return;clicks=0;
      if(panel){panel.hidden=!panel.hidden;if(!panel.hidden)inventory();return;}
      try{await api();}catch{return;}
      panel=document.createElement('section');panel.id='developer-tools';panel.setAttribute('aria-label','Developer Tools');
      panel.innerHTML='<h2>Developer Tools</h2><p>Local development only. Export contains private telescope addresses and observing sites; keep it private.</p><p id="developer-status" role="status" aria-live="polite"></p><button type="button" id="developer-refresh">Check reset availability</button><div class="dashboard-actions"><button type="button" data-reset-scope="onboarding">Reset Onboarding</button><button type="button" data-reset-scope="full">Full User Configuration Reset</button></div>';
      document.querySelector('main').append(panel);
      const dialog=document.createElement('dialog');dialog.id='developer-dialog';dialog.setAttribute('aria-labelledby','developer-dialog-title');
      dialog.innerHTML='<h2 id="developer-dialog-title">Confirm reset</h2><p id="developer-scope-description"></p><label><input id="developer-export" type="checkbox"> Download a private configuration export before resetting</label><p><label for="developer-confirmation">For full reset, type RESET</label><input id="developer-confirmation" autocomplete="off" spellcheck="false"></p><p id="developer-dialog-error" role="alert"></p><div class="dashboard-actions"><button type="button" id="developer-confirm-reset">Confirm reset</button><button type="button" id="developer-cancel-reset">Cancel</button></div>';
      document.body.append(dialog);
      const confirm=document.getElementById('developer-confirm-reset'),typed=document.getElementById('developer-confirmation');
      document.getElementById('developer-refresh').addEventListener('click',inventory);
      document.getElementById('developer-cancel-reset').addEventListener('click',()=>dialog.close());
      typed.addEventListener('input',()=>{confirm.disabled=scope==='full'&&typed.value!=='RESET';});
      for(const button of panel.querySelectorAll('[data-reset-scope]'))button.addEventListener('click',()=>{
        scope=button.dataset.resetScope;typed.value='';typed.disabled=scope!=='full';confirm.disabled=scope==='full';
        document.getElementById('developer-dialog-error').textContent='';
        document.getElementById('developer-scope-description').textContent=scope==='full'?'Clear all Asterielle user configuration, remembered devices, sites, plans, favourites, themes, selections and owned backups in this data directory and browser origin. Captured data, FITS images, catalogue, dependencies and unrelated browser data are preserved.':'Clear remembered telescopes and onboarding/setup selections. Retain saved sites, plans, favourites and theme, but clear active site/plan selection. Return to first-run setup without starting a session.';
        dialog.showModal();
      });
      confirm.addEventListener('click',async()=>{
        if(confirm.disabled)return;confirm.disabled=true;document.getElementById('developer-cancel-reset').disabled=true;
        try{
          if(document.getElementById('developer-export').checked){
            const backend=await api({action:'export'}),browser={local:{},session:{}};
            for(const [label,storage] of [['local',localStorage],['session',sessionStorage]])for(const key of KEYS)browser[label][key]=storage.getItem(key);
            download({backend,browser});
          }
          const result=await api({action:'reset',scope,confirmation:scope==='full'?'RESET':'RESET ONBOARDING'});
          // Server holds the configuration gate until exact browser keys are cleared.
          clearOwnedBrowserState(scope);
          await api({action:'acknowledge',ticket:result.ticket});
          channel?.postMessage({type:'configuration-reset-complete'});
          location.replace('/welcome');
        }catch(error){document.getElementById('developer-dialog-error').textContent=error.message+' Reset is not reported complete. Resolve the issue and retry this scope.';}
        finally{confirm.disabled=scope==='full'&&typed.value!=='RESET';document.getElementById('developer-cancel-reset').disabled=false;}
      });
      inventory();panel.scrollIntoView({block:'start'});
    });
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',mount,{once:true});else mount();
}
