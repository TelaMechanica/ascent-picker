const vm=require('node:vm');
const fs=require('node:fs');
const assert=require('node:assert/strict');
const source=fs.readFileSync(require.resolve('../widget/picker.js'),'utf8').split('/* ---- view theme')[0];
const status=fs.readFileSync(require.resolve('../widget/picker_status.js'),'utf8');
async function exercise(bootChanged,allow){
  const calls=[],handlers={};
  let active=0,max=0,reads=0;
  const doc={config:{binding:{enabled:true,mode:'bands'}},config_digest:'fixture',
    runtime:{rc_fresh:false},runtime_capabilities:{schema:'ascent.widget.runtime-capabilities.v1',
      receiver_session:{receiver_id:'fixture',boot_id:'one'},receiver_profile:{definition_id:'vrx.classic'},
      operations:{'picker.config.apply':{available:true}}}};
  const ctx=vm.createContext({window:{parent:{}},document:{documentElement:{dataset:{}},
      querySelectorAll:()=>[],querySelector:q=>q==='#pickerApplyRuntime'?{addEventListener:(e,f)=>handlers[e]=f}:null},
    confirm:()=>allow,fetch:async(url,opts={})=>{
      max=Math.max(max,++active);
      calls.push(url);
      await new Promise(r=>setImmediate(r));active--;
      let data=structuredClone(doc);
      if(url.endsWith('discover'))data={receiver_configured:true,fleet_readable:++reads===2};
      if(url.endsWith('save')){
        data.config=JSON.parse(opts.body);
        assert.equal(data.config.binding.enabled,false);
        if(bootChanged)data.runtime_capabilities.receiver_session.boot_id='two';
      }
      if(url.endsWith('apply'))data={ok:true};
      return {ok:true,json:async()=>data};
    }});
  vm.runInContext(status+'\n'+source+'\npaintPicker=()=>{};render();',ctx);
  for(let i=0;i<12;i++)await new Promise(r=>setImmediate(r));
  assert.equal(max,1);
  assert.equal(reads,2);
  assert.equal(vm.runInContext('state.pickerDiscover.fleet_readable',ctx),true);
  vm.runInContext('bindPicker()',ctx);
  await handlers.click();
  assert.equal(calls.filter(c=>c.endsWith('/save')).length,Number(allow));
  assert.equal(calls.filter(c=>c.endsWith('/apply')).length,Number(allow&&!bootChanged));
  assert(!calls.some(c=>c.endsWith('select')));
}
(async()=>{await exercise(false,true);await exercise(true,true);await exercise(false,false)})()
 .catch(e=>{console.error(e);process.exitCode=1;});
