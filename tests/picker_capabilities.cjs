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
