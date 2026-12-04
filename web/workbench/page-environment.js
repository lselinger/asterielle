// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
/* Reuse the approved environment renderer; retain full-page navigation/workflows. */
import {installIdentity} from './identity.js';
export function installPageEnvironment(){
 if(document.body.classList.contains('cosmic-page'))return;
 const header=document.querySelector('.shell-header'),picker=document.getElementById('theme-select');if(!header||!picker)return;
 for(const href of ['/workbench/identity.css','/workbench/page-environment.css']){const link=document.createElement('link');link.rel='stylesheet';link.href=href;document.head.append(link);}
 document.body.classList.add('cosmic-page');header.classList.add('topbar');
 const brand=header.querySelector('.shell-wordmark');brand.classList.add('lab-brand');
 picker.closest('.theme-control')?.querySelector('label')?.remove();
 const label=document.createElement('label');label.className='theme-picker';label.append(document.createTextNode('Environment '));picker.before(label);label.append(picker);
 const status=document.createElement('div');status.className='lab-status';(header.querySelector('.shell-page')||brand).after(status);
 document.querySelector('.rail')?.classList.add('tool-rail');
 document.querySelector('.shell-appearance')?.remove();
 const identity=installIdentity({production:true,page:true});
 const group=header.querySelector('.identity-header-settings'),oldControl=group?.closest('.theme-control');if(oldControl){oldControl.before(group);const note=oldControl.querySelector('#theme-status');if(note)group.querySelector('.identity-appearance-body').append(note);oldControl.remove();}
 identity.paint(document.documentElement.dataset.theme);
 window.addEventListener('openseestar-status',()=>identity.paint(document.documentElement.dataset.theme));
}

if(document.body.hasAttribute('data-standalone-environment')){
 const header=document.querySelector('.welcome-brand');header.classList.add('shell-header');header.querySelector('a').classList.add('shell-wordmark');
 const control=document.createElement('div');control.className='theme-control';const picker=document.createElement('select');picker.id='theme-select';picker.setAttribute('aria-label','Environment');
 for(const [value,name]of Object.entries(window.OpenSeestarTheme.names))picker.append(new Option(name,value));picker.value=window.OpenSeestarTheme.get();picker.onchange=()=>window.OpenSeestarTheme.set(picker.value);control.append(picker);header.append(control);document.body.classList.add('app-shell');installPageEnvironment();
}
