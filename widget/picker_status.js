/* Pure Picker result presentation. No timers, storage, sockets or RF ownership.
 * Runtime state is authoritative; an OK flag alone cannot establish verification. */
(function(root){
'use strict';
function outcomeMessage(j,who,safeErr){
  const unknown=()=>({ok:false,effects:'UNKNOWN',text:'Switch outcome unknown. The receiver may have received or executed the request. Inspect current receiver status before another attempt.'});
  if(!j || j.effects==='UNKNOWN') return unknown();
  if(j.effects==='NONE'&&j.outcome==='runtime_unavailable')
    return {ok:false,effects:'NONE',text:'Picker request refused before dispatch: '+safeErr(j.reason||'IPC prerequisite unavailable.')};
  if(j.ok && !(j.outcome==='verified' && j.runtime && j.runtime.enabled &&
      !j.runtime.busy && !j.runtime.faulted && j.runtime.phase===5 && j.runtime.target &&
      j.runtime.target===j.selected_target && j.runtime.target===j.runtime.commanded))
    return {ok:false,text:'The receiver did not provide consistent verification. Switch state unknown; do not retry.'};
  if(j.ok) return {ok:true,verifiedTarget:j.runtime.target,text:'Switched to '+(j.nickname||who||j.target||'the selected VTX')
    +' — confirmed by the real link.'};
  if(j.outcome==='busy') return {ok:false,text:'The receiver is switching; wait for runtime status.'};
  if(j.outcome==='failed'){
    const code=(j.runtime||{}).outcome;
    if(![2,3,4,5].includes(code)) return unknown();
    if((code===2||code===3)&&j.runtime.recovery_ok===1&&!j.runtime.faulted)
      return {ok:false,effects:'POSSIBLE_PARTIAL',text:'The requested switch did not complete. Recovery writes completed; linked aircraft is unverified. Another deliberate pick is available.'};
    const reason={2:'The existing link did not release.',3:'The target did not reach stable CONNECT within the acquisition window.',
      4:'The receiver refused the switch.',5:'A receiver operation failed; partial effects may have occurred.'}[code]
      ||'Receiver switch failed (outcome '+(code||'?')+').';
    return {ok:false,effects:'POSSIBLE_PARTIAL',text:reason+' This request failed; inspect receiver status before another attempt.'};
  }
  if(j.outcome==='runtime_unavailable') return unknown();
  if(j.outcome==='refused'&&!j.refusal) return {ok:false,effects:'NONE',text:'The receiver refused this request. Current runtime state is shown separately.'};
  if(j.refusal){
    const c=j.refusal.code;
    if(c==='COOLDOWN_ACTIVE') return {ok:false,text:'Cooling down after the last switch'
      +(j.refusal.remaining_s!=null?(' ('+j.refusal.remaining_s+'s left)'):'')
      +(j.refusal.last_reason?(' — last failure: '+j.refusal.last_reason):'')
      +'. Do not retry — diagnose first.'};
    if(c==='SWITCH_IN_PROGRESS') return {ok:false,text:'A switch is already running; wait for it to finish.'};
    if(c==='TARGET_POWER_UNCONFIRMED'||c==='TARGET_NOT_POWERED')
      return {ok:false,text:'Confirm the target VTX is powered on before switching.'};
    return {ok:false,text:safeErr(j.refusal.message||c||'The switch was refused.')};
  }
  if(j.outcome==='wrong_peer') return {ok:false,text:'The link came up on a DIFFERENT VTX ('
    +safeErr(j.linked_bb_id||'unknown')+'), not the target. Stopped — not retried. '
    +'Verify by the video feed before trying again.'};
  if(j.outcome==='no_reacquire') return {ok:false,effects:'POSSIBLE_PARTIAL',text:'The target did not reacquire within the reported window. Cleanup and linked identity require separate receiver evidence.'};
  if(j.outcome==='connect_unstable') return {ok:false,effects:'POSSIBLE_PARTIAL',text:'The reported link did not hold steady long enough to verify the target. Cleanup and current receiver state require separate evidence.'};
  if(j.outcome==='switch_exec_failed') return unknown();
  if(j.outcome==='receiver_required') return {ok:false,
    text:safeErr((j.refusal&&j.refusal.message)||'Connect and enroll a receiver to switch.')};
  return unknown();
}

// A manual response is an observation, never a second selection owner. Later
// receiver RC/status must supersede its success, including unknown or failed state.
function currentMessage(message,runtime){
  if(!message || !message.verifiedTarget) return message;
  if(!runtime || !runtime.enabled || runtime.busy || runtime.faulted || runtime.phase!==5 ||
      runtime.target!==message.verifiedTarget || runtime.commanded!==message.verifiedTarget) return null;
  return message;
}
function cellCountMismatch(projection,runtime){
  return !!(projection && projection.receiver?.connected===true &&
    Number.isInteger(projection.active_valid_count) && runtime &&
    Number.isInteger(runtime.active) && projection.active_valid_count!==runtime.active);
}
// Capability flags can restrict existing controls. A profile never grants access.
function pickerCapabilities(report) {
  const legacy = !!report && !Object.hasOwn(report, 'runtime_capabilities');
  const doc = report?.runtime_capabilities;
  const session = doc?.receiver_session;
  const valid = doc?.schema === 'ascent.widget.runtime-capabilities.v1'
    && typeof session?.receiver_id === 'string' && !!session.receiver_id
    && typeof session?.boot_id === 'string' && !!session.boot_id;
  const available = key => legacy || (valid && doc.operations?.[key]?.available === true);
  const profile = doc?.receiver_profile;
  let label = '';
  if (valid && profile?.status === 'matched'
      && [profile.family, profile.definition_id, profile.definition_revision].every(
        v => typeof v === 'string' && v.length > 0)
      && (profile.variant == null || (typeof profile.variant === 'string' && profile.variant))) {
    label = [profile.family, profile.variant].filter(Boolean).join(' ').toUpperCase();
  }
  return {label, select: available('picker.select'), apply: available('picker.config.apply')};
}
root.AscentPickerStatus=Object.freeze({pickerCapabilities,outcomeMessage,currentMessage,cellCountMismatch});
})(globalThis);
