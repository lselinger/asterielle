// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {installFirstLight} from '/first-light-experience.js';
import {installTaskWorkspace} from '/task-workspace.js';
import {prepareTheme} from '/application-shell.js';
import {describeIdentity} from '/application-model.js';
import {installDeveloperTools} from '/developer-tools.js';
import {installPlannerPresence} from '/session-presence.js';
installTaskWorkspace();
installFirstLight();
installDeveloperTools();
const $=id=>document.getElementById(id);
if($('theme-select')){
  const select=$('theme-select');
  for(const [id,name] of Object.entries(window.OpenSeestarTheme.names)){const option=document.createElement('option');option.value=id;option.textContent=name;select.append(option);}
  select.value=window.OpenSeestarTheme.get();$('theme-status').textContent=window.OpenSeestarTheme.problem();
  let themeGeneration=0;
  select.addEventListener('change',async()=>{const generation=++themeGeneration,theme=select.value;select.setAttribute('aria-busy','true');await prepareTheme(theme);if(generation!==themeGeneration)return;$('theme-status').textContent=window.OpenSeestarTheme.set(theme);select.removeAttribute('aria-busy');});
  let config=null,status='loading';
  function paint(){
    if(!$('observatory-name-display'))return;
    const identity=describeIdentity(config,status,window.OpenSeestarPlannerSite,location.pathname==='/planner');
    $('observatory-name-display').textContent=identity.name;$('identity-full-name').textContent=identity.name;
    $('active-site-display').textContent=identity.site;$('identity-default-site').textContent=identity.defaultSite;
    $('identity-site-count').textContent=`${identity.siteCount} configured ${identity.siteCount===1?'site':'sites'} · use Settings to edit.`;
    $('configuration-state').replaceChildren();
    if(status==='loading')$('configuration-state').textContent='Checking local settings…';
    else if(identity.pending||identity.recovery){const link=document.createElement('a');link.href=identity.recovery?'/settings':'/welcome';link.textContent=identity.recovery?'Settings recovery required':status==='unavailable'?'Settings unavailable · existing data preserved':'Open first-run setup';$('configuration-state').append(link);}
  }
  document.addEventListener('openseestar:planner-site',paint);paint();
  try{
    const response=await fetch('/api/settings/v1',{signal:AbortSignal.timeout(5000)});if(!response.ok)throw new Error('Local settings unavailable');
    const data=await response.json();window.OpenSeestarNetwork=data.network;config=data.config;status=data.status;
    if(document.body.dataset.build&&data.application_build!==document.body.dataset.build){
      document.body.dataset.versionMismatch='true';document.body.classList.remove('startup-pending');$('configuration-state').textContent='Asterielle was updated. Close and reopen Asterielle to finish the update. Your telescope does not need restarting.';throw new Error('application_version_mismatch');
    }
    document.body.classList.remove('startup-pending');
    window.OpenSeestarConfig=config;document.body.dataset.experience=config?.experience_level||'beginner';
    installPlannerPresence(config,data.csrf_token);
    paint();document.dispatchEvent(new CustomEvent('openseestar:settings',{detail:config}));
  }catch(error){if(error.message!=='application_version_mismatch'){status='unavailable';paint();}document.body.classList.remove('startup-pending');}
}
