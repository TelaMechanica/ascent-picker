const assert = require('node:assert/strict');
require('../widget/picker_status.js');
const read = globalThis.AscentPickerStatus.pickerCapabilities;
const doc = {
  schema: 'ascent.widget.runtime-capabilities.v1',
  receiver_session: {receiver_id:'fixture', boot_id:'boot'},
  receiver_profile: {status:'matched', family:'max', variant:'wf',
    definition_id:'vrx.max.wf', definition_revision:'6'},
  operations: {'picker.select':{available:false}, 'picker.config.apply':{available:true}}
};
const observe = changes => read({runtime_capabilities:{...doc, ...changes}});
assert.deepEqual(read({}), {label:'', select:true, apply:true});
assert.deepEqual(observe({}), {label:'MAX WF', select:false, apply:true});
assert.deepEqual(observe({receiver_profile:null}), {label:'', select:false, apply:true});
assert.equal(observe({receiver_profile:{...doc.receiver_profile,status:'unqualified_firmware'}}).label, '');
assert.deepEqual(observe({operations:{}}), {label:'MAX WF', select:false, apply:false});
for (const invalid of [{receiver_session:null}, {receiver_session:{receiver_id:'fixture'}}, {schema:'other'}]) {
  assert.deepEqual(observe(invalid), {label:'', select:false, apply:false});
}

// Exercise the discovery view without starting the browser session.
{
  const source = require('node:fs').readFileSync(require.resolve('../widget/picker.js'), 'utf8');
  const code = source.slice(source.indexOf('const esc ='), source.indexOf('function noticeHtml('))
    + source.slice(source.indexOf('function pickerDiscoveryPanel('), source.indexOf('function pickerBarCanvas('));
  const render = require('node:vm').runInNewContext(code + '\npickerDiscoveryPanel');
  const candidates = Array.from({length:100}, (_, i) => ({bb_id:'saved-' + i, nickname:null}));
  const report = {connected:true, fleet_readable:true, candidates};
  const idle = render(report);
  assert.match(idle, /Live VTX identity unavailable/);
  assert.doesNotMatch(idle, /saved-|<table|UNNAMED/);
  candidates[7].nickname = '<Example>';
  const active = render({...report, linked_bb_id:'saved-7'});
  assert.match(active, /&lt;Example&gt;.*saved-7/);
  assert.doesNotMatch(active, /saved-8|<Example>|<table/);
  assert.match(active, /pickerRescan/);
  assert.equal(candidates.length, 100);
}
