const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {JSDOM}=require('../.runtime/ui-tests/node_modules/jsdom');

const page=path.resolve(__dirname,'../data/quality/v163-content-review-20261110-v4/CONTENT_REVIEW.html');
const ids=['C24','C42','C27','C28','C57','C58'];

function setup(){
  const dom=new JSDOM(fs.readFileSync(page,'utf8'),{url:'file:///content-review.html',runScripts:'dangerously'});
  const w=dom.window;
  let captured;
  w.URL.createObjectURL=blob=>{captured=blob;return 'blob:fixture';};
  w.URL.revokeObjectURL=()=>{};
  w.HTMLAnchorElement.prototype.click=function(){};
  return {w,close:()=>w.close(),blob:()=>captured};
}

test('offline review has all evidence and no preselected approval',()=>{
  const ui=setup();
  try{
    for(const id of ids){
      assert.ok(ui.w.document.getElementById(id));
      assert.equal(ui.w.document.querySelectorAll(`input[name="choice-${id}"]`).length,3);
      assert.equal(ui.w.document.querySelector(`input[name="choice-${id}"]:checked`),null);
    }
    assert.equal(ui.w.document.querySelectorAll('img[src^="data:image/jpeg;base64,"]').length,10);
    ui.w.document.getElementById('download').click();
    assert.equal(ui.blob(),undefined);
  }finally{ui.close();}
});

test('reviewer can export explicit needs-review decisions without content approval',async()=>{
  const ui=setup();
  try{
    ui.w.document.getElementById('reviewer').value='Human reviewer';
    for(const id of ids){
      ui.w.document.querySelector(`input[name="choice-${id}"][value="needs_review"]`).checked=true;
    }
    ui.w.document.getElementById('download').click();
    assert.ok(ui.blob());
    const reader=new ui.w.FileReader();
    const saved=await new Promise((resolve,reject)=>{
      reader.onload=()=>resolve(JSON.parse(reader.result));
      reader.onerror=reject;
      reader.readAsText(ui.blob());
    });
    assert.equal(saved.reviewer,'Human reviewer');
    assert.deepEqual(saved.decisions.map(row=>row.decision_id),ids);
    assert.ok(saved.decisions.every(row=>row.choice==='needs_review'));
    assert.equal(saved.application_allowed,undefined);
  }finally{ui.close();}
});

test('accept needs a personal evidence check and written reason',()=>{
  const ui=setup();
  try{
    ui.w.document.getElementById('reviewer').value='Human reviewer';
    for(const id of ids){
      ui.w.document.querySelector(`input[name="choice-${id}"][value="needs_review"]`).checked=true;
    }
    ui.w.document.querySelector('input[name="choice-C27"][value="accept"]').checked=true;
    ui.w.document.getElementById('download').click();
    assert.equal(ui.blob(),undefined);
    assert.match(ui.w.document.getElementById('message').textContent,/C27/);
    ui.w.document.getElementById('checked-C27').checked=true;
    ui.w.document.getElementById('download').click();
    assert.equal(ui.blob(),undefined);
    ui.w.document.getElementById('note-C27').value='Confirmed source binding';
    ui.w.document.getElementById('download').click();
    assert.ok(ui.blob());
  }finally{ui.close();}
});
