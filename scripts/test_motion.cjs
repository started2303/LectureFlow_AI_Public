// DOM behavior only; browser appearance and GPU load need separate inspection.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const {JSDOM}=require('../.runtime/ui-tests/node_modules/jsdom');
test('motion preference survives processing, hidden windows and reloads',async()=>{
  const dom=new JSDOM('<footer class="workspace-footer"></footer>',{url:'http://127.0.0.1',runScripts:'dangerously',pretendToBeVisual:true});
  const w=dom.window,root=w.document.documentElement;
  w.eval(fs.readFileSync('web/motion.js','utf8'));
  const tick=()=>new Promise(setImmediate);
  assert.equal(root.dataset.motion,'on');
  root.dataset.processing='true';await tick();assert.equal(root.dataset.motion,'off');
  root.dataset.processing='false';await tick();assert.equal(root.dataset.motion,'on');
  Object.defineProperty(w.document,'hidden',{configurable:true,value:true});
  w.document.dispatchEvent(new w.Event('visibilitychange'));assert.equal(root.dataset.motion,'off');
  Object.defineProperty(w.document,'hidden',{configurable:true,value:false});
  w.document.dispatchEvent(new w.Event('visibilitychange'));assert.equal(root.dataset.motion,'on');
  w.document.querySelector('button').click();assert.equal(root.dataset.motion,'off');
  assert.equal(w.localStorage.getItem('lectureflow-motion'),'off');
  root.dataset.processing='true';await tick();root.dataset.processing='false';await tick();
  assert.equal(root.dataset.motion,'off');
  dom.window.close();
});
