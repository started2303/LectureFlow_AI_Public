// Executes repository scripts against the real local API in a DOM harness.
// This is not a visual browser test and never reads the user's browser profile.
const fs=require('node:fs');
const path=require('node:path');
const assert=require('node:assert/strict');
const {JSDOM,VirtualConsole}=require('../.runtime/ui-tests/node_modules/jsdom');
const root=path.resolve(__dirname,'..');
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
(async()=>{
  const id=process.argv[2];assert(/^[a-f0-9-]{36}$/.test(id));
  const base='http://127.0.0.1:8000',errors=[],console=new VirtualConsole();
  console.on('jsdomError',error=>errors.push(error.message));
  const html=await(await fetch(base+'/workspace')).text();
  const dom=new JSDOM(html,{url:base+'/workspace?job='+id+'&lang=ru',runScripts:'dangerously',virtualConsole:console});
  const w=dom.window;w.structuredClone=structuredClone;w.AbortController=AbortController;
  const pending=new Set();
  w.fetch=(url,options)=>{const target=new URL(url,base);assert.equal(target.origin,base,'Only the local API may be requested');const request=fetch(target,options);pending.add(request);request.finally(()=>pending.delete(request));return request;};
  try{
    for(const file of ['i18n.js','app.js','workspace.js']){
      const script=w.document.createElement('script');script.textContent=await(await fetch(base+'/static/'+file)).text();w.document.head.append(script);
    }
    const deadline=Date.now()+30000;
    while(Date.now()<deadline&&(!w.document.querySelector('.note-section')||!w.document.querySelector('.segment textarea')))await pause(100);
    const doc=w.document;
    assert(doc.querySelector('.segment textarea'),'Real transcript did not load');
    assert(doc.querySelector('.note-section'),'Real study materials did not load');
    assert.equal(doc.querySelector('#pptx').hidden,false);
    assert.equal(doc.querySelector('#notes-download').hidden,false);
    const original=doc.querySelector('.segment textarea').value;
    w.LF.change('en');assert.equal(doc.querySelector('.segment textarea').value,original);
    assert.equal(doc.querySelector('#analysis-view h1').textContent,'Your next lecture.');
    w.LF.change('ru');
    const questions=[...doc.querySelectorAll('.quiz-question')];
    assert(questions.length>0);
    for(const field of questions){const choice=field.querySelector('input');choice.checked=true;choice.dispatchEvent(new w.Event('change'));}
    await doc.querySelector('#quiz-form').onsubmit({preventDefault(){}});
    assert(doc.querySelector('.quiz-score'));
    assert.equal(doc.querySelectorAll('.quiz-explanation').length,questions.length);
    w.location.hash='projects';w.dispatchEvent(new w.Event('hashchange'));
    const libraryDeadline=Date.now()+10000;
    while(Date.now()<libraryDeadline&&!doc.querySelector('.project-item'))await pause(100);
    assert(doc.querySelector('.project-item'));
    assert.equal(doc.querySelector('#projects-view').hidden,false);
    assert.equal(errors.length,0,errors.join('\n'));
    const report={job_id:id,passed:true,scope:'Actual local API and DOM execution; no browser layout verification',transcript_rows:doc.querySelectorAll('.segment').length,
      notes_sections:doc.querySelectorAll('.note-section').length,quiz_questions:questions.length,quiz_result:doc.querySelector('.quiz-score').textContent,
      project_rows:doc.querySelectorAll('.project-item').length,language_switch:'ru/en preserve source transcript',javascript_errors:errors};
    const output=path.join(root,'data/quality/v5-live-ui.json');fs.writeFileSync(output,JSON.stringify(report,null,2));process.stdout.write(JSON.stringify(report)+'\n');
  }finally{await Promise.allSettled([...pending]);await pause(100);w.close();}
})().catch(error=>{process.stderr.write(error.stack+'\n');process.exitCode=1;});
