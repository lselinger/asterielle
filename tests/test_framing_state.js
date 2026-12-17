// SPDX-FileCopyrightText: 2026 Lonny Selinger
// SPDX-License-Identifier: GPL-3.0-or-later
import {initialFramingPhoto,framingSaveMessage} from '/framing-state.js';
import {observingDesignation} from '/planner-model.js';

export function checkFramingPresentation() {
  const check=(observed,expected)=>{
    if(observed!==expected)throw Error('Expected '+JSON.stringify(expected)+', got '+JSON.stringify(observed));
  };
  const remembered='personal:soul';
  check(initialFramingPhoto(remembered,{project:true,reference:null}),null);
  check(initialFramingPhoto(remembered,{project:true,reference:'iris'}),'iris');
  check(initialFramingPhoto('wise',{project:true,reference:'iris'}),'iris');
  check(initialFramingPhoto(remembered,{project:true,reference:'iris',detachedDraft:true}),'soul');
  check(initialFramingPhoto('',{project:true,reference:'iris',detachedDraft:true}),null);
  check(initialFramingPhoto(remembered,{project:false}),'soul');

  const unknown='The save could not be confirmed. Your draft is still here. Check Saved compositions in another tab before trying again.';
  check(framingSaveMessage(new TypeError('Failed to fetch')),unknown);
  check(framingSaveMessage(new SyntaxError('Truncated response')),unknown);
  check(framingSaveMessage({status:504,message:'Gateway timeout'}),unknown);
  check(framingSaveMessage({status:409,message:'A newer revision was saved.'}),'A newer revision was saved.');
  check(framingSaveMessage({status:400,message:'Angle is out of range.'}),'Angle is out of range.');

  const field={id:'FIELD:00000000000000000000000000000001',name:'Cygnus Coast · Panel 1',composition_revision:2};
  check(observingDesignation(field),'R2');
  check(observingDesignation({id:field.id,name:field.name}),'Saved composition');
  check(observingDesignation({id:'NGC0224',name:'Andromeda Galaxy'}),'NGC0224');
  check(observingDesignation(null),'');
  return '15 framing and observer presentation assertions passed';
}
