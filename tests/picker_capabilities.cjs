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

// Exercise the embedded tab using a real presentation message and no network.
{
  const vm = require('node:vm');
  const js = require('node:fs').readFileSync(require.resolve('../widget/picker.js'), 'utf8');
  const origin = 'http://127.0.0.1:12345';
  for (const count of [2, 6, 8]) {
    let listener, visibilityChange, calls = 0;
    const body = {}, theme = {value:'night',addEventListener(){}};
    const window = {parent:{},addEventListener(type, fn){if(type==='message') listener=fn;}};
    const document = {referrer:origin+'/', documentElement:{dataset:{}},
      querySelector:s=>s==='#pickerVisible' && body.innerHTML?.includes('id="pickerVisible"')
        ? {addEventListener:(event,fn)=>{visibilityChange=fn;}} : ({'#content':body,'#view-theme':theme,'#status':{}}[s] || null),
      querySelectorAll:()=>[]};
    const ctx = vm.createContext({window,document,AscentPickerStatus:globalThis.AscentPickerStatus,
      setInterval(){},fetch(){calls++;throw Error('Unexpected request');}});
    const run = code=>vm.runInContext(code,ctx);
    const cells = Array.from({length:count},(_,slot)=>({slot,bb_id:'fixture-'+slot,nickname:'Aircraft '+slot}));
    ctx.fixture = {cells,config:{layout:{cells:count,visible:false}},selected_target:cells[0].bb_id,
      runtime:{enabled:true,active:count},config_digest:'fixture',runtime_capabilities:{
        ...doc,operations:{...doc.operations,'picker.select':{available:true}}}};
    run(js.replace('\nrender();\n',`
      state.picker=fixture;
      state.pickerDiscover={connected:true,candidates:[],linked_bb_id:'fixture-1'};
      state.pickerProjection={receiver:{connected:true},active_valid_count:fixture.cells.length,enabled:true};
      render();
    `));
    const view = body.innerHTML;
    const titles = [...view.matchAll(/class="panel-title">([^<]+)/g)].map(m=>m[1]);
    assert.deepEqual(titles.slice(0,2), ['CONNECTED VTX', 'VTX RACK']);
    assert.ok(!titles.includes('PICKER'));
    assert.match(view,new RegExp('value="'+count+'" selected>'+count));
    assert.equal((view.match(/data-select-cell=/g)||[]).length,count);
    assert.doesNotMatch(view,/GLYPH|BAR PREVIEW|pickerIconStyle|data-cell-icon/);
    for (const id of ['pickerRcMode','rcChan','pickerApplyRuntime','pickerRescan','Selected aircraft','Live linked identity']) assert.ok(view.includes(id),id);
    const advanced = value=>listener({source:window.parent,origin,
      data:{type:'ascent:widget:presentation',theme:'night',advanced:value}});
    const saved = JSON.stringify(ctx.fixture);
    for(let i=0;i<2;i++) {
      advanced(true);
      assert.match(body.innerHTML,/GLYPH STYLE/);
      assert.match(body.innerHTML,/BAR PREVIEW/);
      assert.match(body.innerHTML,/Picker hidden/);
      assert.equal((body.innerHTML.match(/data-cell-icon=/g)||[]).length,count);
      advanced(false);
      assert.equal(body.innerHTML,view);
    }
    assert.equal(calls,0);
    assert.equal(JSON.stringify(ctx.fixture),saved);
    advanced(true);
    assert.match(body.innerHTML,/id="pickerVisible">/);
    run('pickerSaveCfg = cfg => { globalThis.savedConfig = cfg; };');
    visibilityChange({target:{checked:true}});
    assert.equal(ctx.savedConfig.layout.visible,true);
    assert.equal(ctx.savedConfig.layout.cells,count);
  }
}
