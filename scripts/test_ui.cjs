// DOM state tests only. These fixtures are not evidence of speech recognition.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {JSDOM}=require('../.runtime/ui-tests/node_modules/jsdom');
const root=path.resolve(__dirname,'..');
const id='11111111-1111-4111-8111-111111111111';
const health={ffmpeg:true,ffprobe:true,max_upload_mb:500,min_duration_seconds:300,max_duration_seconds:3600,asr:{model:'fixture',model_ready:true},ollama:{available:true,model:'fixture',model_ready:true}};
const transcript={language:'kk',segments:[{start:0,end:2,text:'UI test fixture'}]};
const result={raw_transcript:transcript,transcript,deck:null,slides_stale:true,cleaning_complete:false};
const response=(data,status=200)=>({ok:status<400,status,json:async()=>structuredClone(data)});
const flush=async()=>{await new Promise(setImmediate);await new Promise(setImmediate);};

function setup(route,{saved=id,blockedStorage=false}={}){
  const dom=new JSDOM(fs.readFileSync(path.join(root,'web/workspace.html'),'utf8'),{url:'http://127.0.0.1:8000/workspace',runScripts:'dangerously'});
  const w=dom.window,timers=new Map(),intervals=new Map();let serial=0;
  w.structuredClone=structuredClone;
  w.setTimeout=(fn,ms)=>{timers.set(++serial,{fn,ms});return serial;};w.clearTimeout=key=>timers.delete(key);
  w.setInterval=(fn,ms)=>{intervals.set(++serial,{fn,ms});return serial;};w.clearInterval=key=>intervals.delete(key);
  if(saved)w.localStorage.setItem('lectureflow-job',saved);
  if(blockedStorage)w.Storage.prototype.getItem=()=>{throw new Error('Storage unavailable');};
  w.fetch=async(url,options)=>url==='/api/health'?response(health):route(url,options);
  for(const file of ['i18n.js','app.js']){const script=w.document.createElement('script');script.textContent=fs.readFileSync(path.join(root,'web',file),'utf8');w.document.head.append(script);}
  return {dom,w,timers,intervals,get:selector=>w.document.querySelector(selector),close:()=>dom.window.close()};
}

function addWorkspace(ui){const script=ui.w.document.createElement('script');script.textContent=fs.readFileSync(path.join(root,'web/workspace.js'),'utf8');ui.w.document.head.append(script);}

test('processing route shows the actual stage and returns to workspace at terminal state',async()=>{
  let active=true;
  const ui=setup(url=>response(url.endsWith('/result')?result:{id,status:active?'running':'needs_review',
    stage:active?'concepts':'quality',error_code:active?'':'content_quality',error:active?'':'Source coverage is incomplete'}));
  try{
    await flush();
    assert.equal(ui.w.location.pathname,'/processing');
    assert.equal(new URLSearchParams(ui.w.location.search).get('job'),id);
    assert.equal(ui.get('.pipeline-details').open,true);
    assert.equal(ui.get('#status').textContent,ui.w.LF.t('Негізгі ұғымдар дереккөзбен салыстырылуда'));
    assert.equal(ui.get('#stop-job').hidden,false);
    active=false;await ui.w.eval('poll()');await flush();
    assert.equal(ui.w.location.pathname,'/workspace');
    assert.equal(ui.get('#progress-panel').dataset.state,'needs_review');
    assert.equal(ui.get('#pptx').hidden,true);
  }finally{ui.close();}
});

test('opening during notes generation loads the existing transcript',async()=>{
  const ui=setup(url=>response(url.endsWith('/result')?result:{id,status:'running',stage:'notes',failed_stage:'quality',result_revision:'notes-1'}));
  try{
    await flush();
    assert.equal(ui.w.location.pathname,'/processing');
    assert.equal(ui.get('.segment textarea').value,'UI test fixture');
    assert.equal(ui.get('#stages li.active').dataset.stage,'notes');
    assert.equal(ui.get('#pdf').hidden,true);
  }finally{ui.close();}
});

test('speech and presentation language selectors are independent and include Russian',async()=>{
  const ui=setup(()=>response({}),{saved:null});
  try{
    await flush();
    assert.deepEqual([...ui.get('#speech-language').options].map(o=>o.value),['auto','kk','ru','en']);
    assert.deepEqual([...ui.get('#presentation-language').options].map(o=>o.value),['kk','ru','en','source']);
    ui.get('#speech-language').value='ru';ui.get('#presentation-language').value='en';
    assert.equal(ui.get('#speech-language').value,'ru');
    assert.equal(ui.get('#presentation-language').value,'en');
    assert.deepEqual([...ui.get('#template').options].map(o=>o.value),['auto','academic','scientific','premium','dark','mathematical','technology','swiss','university']);
    assert.equal(ui.get('#template').value,'auto');
    assert(ui.get('#speech-language').closest('details.advanced'));
    assert.equal(ui.get('details.advanced').open,false);
    assert(ui.get('#stages').closest('details.pipeline-details'));
    assert.equal(ui.get('details.pipeline-details').open,false);
  }finally{ui.close();}
});

test('failed job stops spinner and polling, preserves transcript, offers recovery',async()=>{
  const ui=setup(url=>response(url.endsWith('/result')?result:{id,status:'failed',stage:'failed',error:'Өңдеу орындалмады. data/app.log журналын тексеріңіз.'}));
  try{
    await flush();
    assert.equal(ui.get('#progress-panel').dataset.state,'failed');
    assert.equal(ui.get('#progress-panel').getAttribute('aria-busy'),'false');
    assert.equal(ui.intervals.size,0);
    assert(![...ui.timers.values()].some(t=>t.ms===1800));
    assert.equal(ui.get('#retry-job').hidden,false);assert.equal(ui.get('#retry-job').disabled,false);
    assert.equal(ui.get('#new-video').disabled,false);
    assert(!ui.get('#error-text').textContent.includes('data/app.log'));
    assert.equal(ui.get('#error-details').hidden,false);
    assert.equal(ui.get('#transcript-pane').hidden,false);
    assert.equal(ui.get('.segment textarea').value,'UI test fixture');
    assert.equal(ui.get('#pptx').hidden,true);
  }finally{ui.close();}
});

test('retry polls the same job and stops again at the terminal state',async()=>{
  let retried=false,running=false,posts=0;
  const ui=setup((url,options)=>{
    if(url.endsWith('/retry')){retried=true;posts++;return response({job_id:id,resumed_transcript:true});}
    if(url.endsWith('/result'))return response(result);
    if(retried&&!running){running=true;return response({id,status:'running',stage:'cleaning',started_at:Date.now()/1000,chunks_processed:1,chunks_total:5});}
    return response({id,status:retried?'needs_review':'failed',stage:'quality',error:'Check fixture'});
  });
  try{
    await flush();await ui.get('#retry-job').onclick();
    assert.equal(posts,1);assert.equal(ui.get('#progress-panel').dataset.state,'running');
    const timer=[...ui.timers.values()].find(t=>t.ms===1800);assert(timer);
    await timer.fn();await flush();
    assert.equal(ui.get('#progress-panel').dataset.state,'needs_review');assert.equal(ui.intervals.size,0);
    assert.equal(ui.get('#progress-panel').getAttribute('aria-busy'),'false');
    assert.equal(ui.get('#retry-job').hidden,true);assert.equal(ui.get('#view-text-error').hidden,false);
  }finally{ui.close();}
});

test('a hanging status response reconnects automatically and keeps edits locked',async()=>{
  const ui=setup((url,{signal})=>({ok:true,status:200,json:()=>new Promise((resolve,reject)=>signal.addEventListener('abort',()=>reject(Object.assign(new Error('aborted'),{name:'AbortError'}))))}));
  try{
    await flush();
    const timeout=[...ui.timers.values()].find(t=>t.ms===15000);assert(timeout);timeout.fn();await flush();
    assert.equal(ui.get('#progress-panel').dataset.state,'offline');
    assert.equal(ui.get('#refresh-job').hidden,false);assert.equal(ui.get('#refresh-job').disabled,false);
    assert.equal(ui.intervals.size,0);assert([...ui.timers.values()].some(t=>t.ms===1800));
    assert.equal(ui.get('#save-transcript').disabled,true);
  }finally{ui.close();}
});

test('lost connection resumes the same job without resubmitting and clears warning',async()=>{
  let online=false,posts=0;
  const ui=setup((url,options)=>{
    if(options?.method==='POST')posts++;
    if(!online)throw new TypeError('Failed to fetch');
    return response(url.endsWith('/result')?result:{id,status:'running',stage:'transcription',device:'cpu'});
  });
  try{
    await flush();assert.equal(ui.get('#progress-panel').dataset.state,'offline');
    assert.equal(ui.get('#save-transcript').disabled,true);
    const retry=[...ui.timers.values()].find(t=>t.ms===1800);assert(retry);
    online=true;await retry.fn();await flush();
    assert.equal(posts,0);assert.equal(ui.get('#progress-panel').dataset.state,'running');
    assert.equal(ui.get('#error').hidden,true);assert(ui.get('#device').textContent.includes('CPU'));
  }finally{ui.close();}
});

test('expired job does not trap the page in disabled upload state',async()=>{
  const ui=setup(()=>response({detail:'Missing'},404));
  try{
    await flush();assert.equal(ui.get('#file').disabled,false);assert.equal(ui.get('#start').disabled,false);
    assert.equal(ui.w.localStorage.getItem('lectureflow-job'),null);assert.equal(ui.get('#refresh-job').hidden,true);
  }finally{ui.close();}
});

test('private storage failure does not break fresh page initialization',async()=>{
  const ui=setup(()=>{throw new Error('Unexpected request');},{saved:null,blockedStorage:true});
  try{await flush();assert.equal(ui.get('#connection').dataset.state,'ready');assert.equal(ui.get('#empty-state').hidden,false);}finally{ui.close();}
});

test('upload timeout stops its loading state and allows another file',async()=>{
  const ui=setup((url,{signal})=>new Promise((resolve,reject)=>signal.addEventListener('abort',()=>reject(Object.assign(new Error('aborted'),{name:'AbortError'})))),{saved:null});
  try{
    await flush();
    Object.defineProperty(ui.get('#file'),'files',{value:[new ui.w.File(['test'],'fixture.mp4',{type:'video/mp4'})]});
    ui.get('#upload-form').dispatchEvent(new ui.w.Event('submit',{cancelable:true}));await flush();
    assert.equal(ui.get('#progress-panel').dataset.state,'running');
    const timeout=[...ui.timers.values()].find(t=>t.ms===120000);assert(timeout);timeout.fn();await flush();
    assert.equal(ui.get('#progress-panel').dataset.state,'failed');assert.equal(ui.get('#progress-panel').getAttribute('aria-busy'),'false');
    assert.equal(ui.get('#file').disabled,false);assert.equal(ui.get('#start').disabled,false);
    assert.equal(ui.get('#status').textContent,'Бейне жүктелмеді');
  }finally{ui.close();}
});

test('an interrupted project can be replaced by a local selection and an acknowledged upload',async()=>{
  const newId='22222222-2222-4222-8222-222222222222';
  const name='Қазақстан тарихы.ҰБТ.Қарахан.mp4';
  let releaseStatus;
  const ui=setup((url,options)=>{
    if(url.endsWith('/result'))return response(result);
    if(options?.method==='POST'){
      assert.equal(url,'/api/jobs');
      assert.equal(options.body.get('file').name,name);
      return response({job_id:newId},202);
    }
    if(url.endsWith(newId))return new Promise(resolve=>{releaseStatus=resolve;});
    return response({id,status:'interrupted',stage:'transcription',error:'Original worker interrupted'});
  });
  try{
    await flush();addWorkspace(ui);await flush();
    assert.equal(ui.get('#error').hidden,false);
    assert.equal(ui.get('#file').disabled,false);
    ui.w.URL.createObjectURL=()=> 'blob:http://127.0.0.1/video';
    const file=new ui.w.File(['video'],name,{type:'video/mp4'});
    Object.defineProperty(ui.get('#file'),'files',{value:[file]});
    ui.get('#file').dispatchEvent(new ui.w.Event('change'));
    assert.equal(ui.get('#error').hidden,true);
    assert.equal(ui.get('#progress-panel').hidden,true);
    assert.equal(ui.get('#file-label').textContent,name);
    assert.equal(ui.get('#transcript-pane').hidden,true);
    assert.equal(ui.w.localStorage.getItem('lectureflow-job'),null);
    assert.equal(ui.w.eval('jobId'),null);
    ui.get('#upload-form').dispatchEvent(new ui.w.Event('submit',{cancelable:true}));await flush();
    assert.equal(ui.get('#status').textContent,ui.w.LF.t('upload.accepted'));
    assert.equal(ui.w.localStorage.getItem('lectureflow-job'),newId);
    releaseStatus(response({id:newId,name,status:'running',stage:'validation'}));await flush();
    assert.equal(ui.get('#status').textContent,'Бейне тексерілуде');
    assert.equal(ui.get('#error').hidden,true);
  }finally{ui.close();}
});

test('a rejected multipart POST reports a localized upload error without a job retry',async()=>{
  const ui=setup(()=>response({detail:'Жергілікті интерфейсті пайдаланыңыз.'},403),{saved:null});
  try{
    await flush();ui.w.LF.change('ru');
    Object.defineProperty(ui.get('#file'),'files',{value:[new ui.w.File(['test'],'fixture.mp4')]});
    ui.get('#upload-form').dispatchEvent(new ui.w.Event('submit',{cancelable:true}));await flush();
    assert.equal(ui.get('#error-title').textContent,'Не удалось загрузить видео');
    assert.equal(ui.get('#error-text').textContent,ui.w.LF.t('upload.origin'));
    assert.equal(ui.get('#retry-job').hidden,true);
    assert.equal(ui.w.eval('jobId'),null);
  }finally{ui.close();}
});

for(const duration of [299,3601])test(`video duration ${duration}s is rejected before upload`,async()=>{
  let uploads=0;const ui=setup(()=>{uploads++;return response({});},{saved:null});
  try{
    await flush();
    Object.defineProperty(ui.get('#video'),'duration',{value:duration});
    Object.defineProperty(ui.get('#file'),'files',{value:[new ui.w.File(['test'],'fixture.mp4',{type:'video/mp4'})]});
    ui.get('#upload-form').dispatchEvent(new ui.w.Event('submit',{cancelable:true}));await flush();
    assert.equal(uploads,0);assert.equal(ui.get('#error').hidden,false);
    assert(ui.get('#error').textContent.includes('5–60'));
  }finally{ui.close();}
});

test('completed verified result stops processing and exposes the download',async()=>{
  const deck={lecture_title:'UI fixture',keywords:[],language:'kk',slides:[{title:'UI fixture slide',summary:'DOM fixture only',bullets:['First fixture bullet','Second fixture bullet'],image_timestamp:null,source_timestamps:[0]}]};
  const approved={...result,deck,slides_stale:false,quality:{status:'passed',content_engine:'atomic-v1',language_report:{status:'passed'}}};
  const ui=setup(url=>response(url.endsWith('/result')?approved:{id,status:'completed',stage:'completed'}));
  try{
    await flush();assert.equal(ui.get('#progress-panel').dataset.state,'completed');assert.equal(ui.intervals.size,0);
    ui.get('#tab-presentation').click();
    assert.equal(ui.get('#pptx').hidden,false);assert.equal(ui.get('#presentation-pane').hidden,false);
    assert.equal(ui.get('#transcript-pane').hidden,true);
    assert(ui.get('#pptx').href.endsWith('/download/pptx'));assert.equal(ui.get('#error').hidden,true);
  }finally{ui.close();}
});

test('theme edits show a local save notice while completed processing stays successful',async()=>{
  const deck={lecture_title:'UI fixture',keywords:[],language:'kk',theme:'academic',slides:[{title:'UI fixture slide',summary:'DOM fixture only',bullets:['First fixture bullet','Second fixture bullet'],layout:'explanation',source_timestamps:[0]}]};
  const quality={status:'passed',content_engine:'atomic-v1',language_report:{status:'passed'}};
  const approved={...result,deck,slides_stale:false,quality,render_report:{status:'passed'}};
  let saves=0;
  const ui=setup((url,options)=>{
    if(options?.method==='PUT'){saves++;return response({quality,render_report:{status:'passed'}});}
    return response(url.endsWith('/result')?approved:{id,status:'completed',stage:'completed'});
  });
  try{
    await flush();const status=ui.get('#status').textContent;
    assert.equal(ui.get('.presentation-editor').open,false);
    assert(ui.get('#save-slides').closest('.presentation-editor'));
    ui.get('.presentation-editor').open=true;
    ui.get('#deck-theme').value='scientific';ui.get('#deck-theme').dispatchEvent(new ui.w.Event('change'));
    assert.equal(ui.get('#error').hidden,true);
    assert.equal(ui.get('#progress-panel').dataset.state,'completed');assert.equal(ui.get('#status').textContent,status);
    assert.equal(ui.get('#editor-status').dataset.state,'unsaved');assert.equal(ui.get('.preview-status').hidden,false);
    ui.get('#pptx').dispatchEvent(new ui.w.MouseEvent('click',{cancelable:true}));
    assert.equal(ui.get('#error').hidden,true);assert.equal(saves,0);
    await ui.get('#save-slides').onclick();
    assert.equal(saves,1);assert.equal(ui.get('#editor-status').dataset.state,'saved');
    assert.equal(ui.get('.preview-status').hidden,true);
    assert.equal(ui.get('.presentation-editor').open,true);
  }finally{ui.close();}
});

test('legacy passed metadata cannot expose an unchecked PPTX but preserves the transcript',async()=>{
  const legacy={...result,slides_stale:false,quality:{status:'passed'},deck:{lecture_title:'Legacy fixture',language:'ru',keywords:[],slides:[]}};
  const ui=setup(url=>response(url.endsWith('/result')?legacy:{id,status:'completed',stage:'completed'}));
  try{
    await flush();assert.equal(ui.get('#pptx').hidden,true);
    assert.equal(ui.get('.segment textarea').value,'UI test fixture');
    assert.equal(ui.get('#regenerate').disabled,false);
    assert(ui.get('#quality-message').textContent.includes('тіл тексеруінен'));
  }finally{ui.close();}
});

test('artifact rejection identifies slide content issues without asking to rewrite the transcript',async()=>{
  const ui=setup(url=>response(url.endsWith('/result')?result:{id,status:'needs_review',stage:'quality',error_code:'artifact_review',error:'Unbacked claims in draft slides',retryable:false}));
  try{
    await flush();assert.equal(ui.get('#pptx').hidden,true);
    assert(ui.get('#error-text').textContent.includes('Презентация мазмұны'));
    assert(ui.get('#error-title').textContent.includes('Презентацияны'));
    assert(ui.get('#status').textContent.includes('Презентацияны'));
    assert.equal(ui.get('.segment textarea').value,'UI test fixture');
    assert.equal(ui.get('#retry-job').hidden,true);
  }finally{ui.close();}
});

test('saving slide edits refreshes the actual PPTX preview and submits the changed text',async()=>{
  const deck={lecture_title:'Fixture',keywords:[],language:'en',slides:[{title:'Original fixture title',summary:'Fixture summary',bullets:['First fixture bullet','Second fixture bullet'],image_timestamp:null,source_timestamps:[0]}]};
  const approved={...result,deck,slides_stale:false,quality:{status:'passed',content_engine:'atomic-v1',language_report:{status:'passed'}},render_report:{status:'passed'}};
  let submitted;
  const ui=setup((url,options)=>{
    if(options?.method==='PUT'){submitted=JSON.parse(options.body);return response({saved:true,render_report:{status:'passed'}});}
    return response(url.endsWith('/result')?approved:{id,status:'completed',stage:'completed'});
  });
  try{
    await flush();const before=ui.get('.pptx-preview').src;
    ui.get('#slide-title').value='Edited fixture title';
    ui.get('#slide-title').dispatchEvent(new ui.w.Event('input'));
    ui.get('#deck-theme').value='dark';ui.get('#deck-theme').dispatchEvent(new ui.w.Event('change'));
    await ui.get('#save-slides').onclick();
    assert.equal(submitted.slides[0].title,'Edited fixture title');
    assert.equal(submitted.theme,'dark');
    assert.notEqual(ui.get('.pptx-preview').src,before);
    assert.equal(ui.get('#slide-title').value,'Edited fixture title');
    assert.equal(ui.get('#slide-title').readOnly,false);
  }finally{ui.close();}
});

test('recognized text is readable during model processing without allowing edits',async()=>{
  const ui=setup(url=>response(url.endsWith('/result')?result:{id,status:'running',stage:'cleaning',started_at:Date.now()/1000}));
  try{
    await flush();assert.equal(ui.get('#results').hidden,false);assert.equal(ui.get('#transcript-pane').hidden,false);
    assert.equal(ui.get('.segment textarea').value,'UI test fixture');assert.equal(ui.get('.segment textarea').readOnly,true);
    assert.equal(ui.get('#save-transcript').disabled,true);assert.equal(ui.get('#pptx').hidden,true);
    assert.equal(ui.get('#progress-panel').dataset.state,'running');
  }finally{ui.close();}
});

test('claim evidence is readable and source text cannot inject HTML',async()=>{
  const deck={lecture_title:'Fixture',keywords:[],language:'en',theme:'premium',slides:[{
    title:'Verified fixture',summary:'Source fixture',bullets:['A supported assertion.'],claim_ids:[7],source_timestamps:[0]}]};
  const approved={...result,deck,slides_stale:false,verified_content:{claims:[{
    id:7,text:'A supported assertion.',source_timestamps:[0],source_quotes:['<img src=x onerror=alert(1)>'],duplicate_of:null}]},
    quality:{status:'passed',content_engine:'atomic-v1',language_report:{status:'passed'}},render_report:{status:'passed'}};
  const ui=setup(url=>response(url.endsWith('/result')?approved:{id,status:'completed',stage:'completed'}));
  try{
    await flush();
    assert.equal(ui.get('#deck-theme').value,'premium');
    assert.equal(ui.get('.claim-proof blockquote').textContent,'<img src=x onerror=alert(1)>');
    assert.equal(ui.get('.claim-proof img'),null);
    assert.equal(ui.get('.claim-proof button').textContent,'00:00');
  }finally{ui.close();}
});

test('retry saves manual corrections first and locks existing editor while processing',async()=>{
  let retried=false;const writes=[];
  const ui=setup((url,options)=>{
    if(url.endsWith('/transcript')){writes.push(['save',JSON.parse(options.body)]);return response({saved:true});}
    if(url.endsWith('/retry')){writes.push(['retry']);retried=true;return response({job_id:id});}
    if(url.endsWith('/result'))return response(result);
    return response({id,status:retried?'running':'failed',stage:retried?'cleaning':'failed',error:'Fixture'});
  });
  try{
    await flush();const editor=ui.get('.segment textarea');editor.value='Manually edited fixture';editor.dispatchEvent(new ui.w.Event('input'));
    await ui.get('#retry-job').onclick();
    assert.deepEqual(writes.map(write=>write[0]),['save','retry']);assert.equal(writes[0][1].segments[0].text,'Manually edited fixture');
    assert.equal(ui.get('.segment textarea').readOnly,true);assert.equal(ui.get('#save-transcript').disabled,true);
  }finally{ui.close();}
});

test('styles parse and processing animation is limited to running state',()=>{
  const dom=new JSDOM('<!doctype html><style></style>');
  try{
    const css=fs.readFileSync(path.join(root,'web/styles.css'),'utf8');dom.window.document.querySelector('style').textContent=css;
    const rules=[...dom.window.document.styleSheets[0].cssRules];assert(rules.length>70);
    const animations=rules.filter(rule=>rule.style?.animation);assert.equal(animations.length,1);
    assert(animations[0].selectorText.includes('[data-state=running]'));
  }finally{dom.window.close();}
});

test('interface language changes do not translate or lose lecture text',async()=>{
  const ui=setup(url=>response(url.endsWith('/result')?result:{id,status:'failed',stage:'failed',error:'Fixture'}));
  try{
    await flush();addWorkspace(ui);await flush();
    const original=ui.get('.segment textarea').value;
    ui.w.LF.change('ru');await flush();
    assert.equal(ui.w.document.documentElement.lang,'ru');
    assert.equal(ui.get('#analysis-view h1').textContent,'Рабочее пространство');
    assert.equal(ui.get('.segment textarea').value,original);
    ui.w.LF.change('en');await flush();
    assert.equal(ui.get('#analysis-view h1').textContent,'Workspace');
    assert.equal(ui.get('.segment textarea').value,original);
  }finally{ui.close();}
});

test('project library renders server counts and filenames as text',async()=>{
  const ui=setup(url=>response(url.startsWith('/api/jobs?')?{items:[{id,name:'<img src=x onerror=alert(1)>',created:1,status:'completed'}],total:1,counts:{completed:1,queued:0,running:0,failed:0,needs_review:0}}:{}),{saved:null});
  try{
    await flush();addWorkspace(ui);ui.w.location.hash='projects';ui.w.dispatchEvent(new ui.w.Event('hashchange'));await flush();
    assert.equal(ui.get('#projects-view').hidden,false);
    assert.equal(ui.get('.project-item h2').textContent,'<img src=x onerror=alert(1)>');
    assert.equal(ui.get('.project-item img'),null);
    assert.equal(ui.get('.project-item').getAttribute('href'),'/workspace?job='+id);
    assert.equal(ui.get('.project-stat strong').textContent,'1');
  }finally{ui.close();}
});

test('notes and cloze practice fetch real API data and submit actual selections',async()=>{
  const deck={lecture_title:'Fixture',keywords:[],language:'en',slides:[{title:'Original fixture title',summary:'Fixture summary',bullets:['First fixture bullet','Second fixture bullet'],layout:'explanation',origin:'lecture',source_timestamps:[0]}]};
  const approved={...result,deck,slides_stale:false,quality:{status:'passed',content_engine:'atomic-v1',language_report:{status:'passed'}},render_report:{status:'passed'}};
  const material={key:'fixture-study-key',scope:'Actual API fixture scope',sections:[{title:'Source section',origin:'lecture',text:['Source statement'],source_timestamps:[0],citations:[],formula:'',matrix:[],result_matrix:[]}],questions:[{id:'0',prompt:'A ______ statement.',choices:['source','example','table','element'],source_timestamps:[0]}]};
  let submitted;
  const ui=setup((url,options)=>{
    if(url.endsWith('/study'))return response(material);
    if(url.endsWith('/quiz/grade')){submitted=JSON.parse(options.body);return response({score:1,total:1,questions:[{id:'0',correct:true,explanation:'A source statement.'}]});}
    return response(url.endsWith('/result')?approved:{id,status:'completed',stage:'completed'});
  });
  try{
    await flush();addWorkspace(ui);await flush();
    assert(ui.get('#notes-content').textContent.includes('Source statement'));
    assert.equal(ui.get('#notes-download').getAttribute('href'),`/api/jobs/${id}/notes.docx`);
    const choice=ui.get('#quiz-form input');choice.checked=true;choice.dispatchEvent(new ui.w.Event('change'));
    await ui.get('#quiz-form').onsubmit({preventDefault(){}});
    assert.equal(submitted.answers['0'],0);
    assert(ui.get('.quiz-score').textContent.includes('1 → 1'));
    assert.equal(ui.get('.quiz-explanation').textContent,'A source statement.');
  }finally{ui.close();}
});

test('landing navigation has real anchors and the mobile menu opens and closes',()=>{
  const dom=new JSDOM(fs.readFileSync(path.join(root,'web/index.html'),'utf8'),{url:'http://127.0.0.1:8000/',runScripts:'outside-only'});
  try{
    const w=dom.window;w.eval(fs.readFileSync(path.join(root,'web/i18n.js'),'utf8'));w.eval(fs.readFileSync(path.join(root,'web/landing.js'),'utf8'));
    for(const link of w.document.querySelectorAll('#site-nav a'))assert(w.document.querySelector(link.getAttribute('href')));
    const toggle=w.document.querySelector('.menu-toggle');toggle.click();assert.equal(toggle.getAttribute('aria-expanded'),'true');
    w.document.querySelector('#site-nav a').click();assert.equal(toggle.getAttribute('aria-expanded'),'false');
    w.LF.change('ru');assert.equal(w.document.querySelector('h1').textContent,'Из видео в готовую презентацию');
    assert(w.document.querySelector('link[href*="approved-design.css"]'));
    assert.equal(w.document.querySelector('.hero-visual'),null);
    assert([...w.document.querySelectorAll('a')].some(a=>a.getAttribute('href')==='/workspace'));
  }finally{dom.window.close();}
});

test('product stylesheet parses and includes mobile and reduced motion layouts',()=>{
  const dom=new JSDOM('<!doctype html><style></style>');
  try{
    const css=fs.readFileSync(path.join(root,'web/product.css'),'utf8');dom.window.document.querySelector('style').textContent=css;
    const rules=[...dom.window.document.styleSheets[0].cssRules];assert(rules.length>150);
    assert(rules.some(rule=>rule.conditionText?.includes('680px')));
    assert(rules.some(rule=>rule.conditionText?.includes('prefers-reduced-motion')));
  }finally{dom.window.close();}
});


test('copy includes all current transcript edits even with a search filter',async()=>{
  const ui=setup(url=>response(url.endsWith('/result')?result:{id,status:'failed',stage:'failed'}));
  try{
    let copied;Object.defineProperty(ui.w.navigator,'clipboard',{value:{writeText:async value=>{copied=value;}}});
    await flush();const text=ui.get('.segment textarea');text.value='Edited fixture';text.dispatchEvent(new ui.w.Event('input'));
    ui.get('#search').value='no match';ui.get('#search').dispatchEvent(new ui.w.Event('input'));
    await ui.get('#copy-transcript').onclick();assert.equal(copied,'Edited fixture');
    assert(ui.get('#copy-status').textContent);
    ui.get('#show-raw').click();await ui.get('#copy-transcript').onclick();assert.equal(copied,'UI test fixture');
  }finally{ui.close();}
});

test('stop remains pending until cancellation completes and then allows resume',async()=>{
  let stopped=false;
  const ui=setup((url,options)=>{
    if(url.endsWith('/cancel')){assert.equal(options.method,'POST');stopped=true;return response({status:'cancelling'},202);}
    if(url.endsWith('/result'))return response(result);
    return response({id,status:stopped?'cancelling':'running',stage:'transcription'});
  });
  try{
    await flush();assert.equal(ui.get('#stop-job').hidden,false);
    await ui.get('#stop-job').onclick();await flush();assert(stopped);
    assert.equal(ui.get('#stop-job').disabled,true);assert.equal(ui.get('#progress-panel').getAttribute('aria-busy'),'true');
  }finally{ui.close();}
});


test('available notes can be opened during processing before presentation is ready',async()=>{
  const notes={key:'early',scope:'Verified source statements',questions:[],sections:[{title:'Early notes',origin:'lecture',text:['Verified fixture text'],source_timestamps:[0],citations:[],formula:'',matrix:[],result_matrix:[]}]};
  const ui=setup(url=>response(url.endsWith('/result')?{...result,notes,notes_stale:false}:{id,status:'running',stage:'pptx',transcript_available:true,result_revision:'fixture-1'}));
  try{
    await flush();addWorkspace(ui);await flush();
    assert(ui.get('#notes-content').textContent.includes('Verified fixture text'));
    assert.equal(ui.get('#notes-download').hidden,false);assert.equal(ui.get('#pptx').hidden,true);
    const sections=[...ui.w.document.querySelectorAll('.result-section')].map(n=>n.id);
    assert.deepEqual(sections,['transcript-pane','notes-pane','presentation-pane']);
    assert.equal(ui.get('#transcript-pane').hidden,false);
    ui.get('#tab-transcript').dispatchEvent(new ui.w.KeyboardEvent('keydown',{key:'ArrowRight'}));
    assert.equal(ui.get('#tab-notes').getAttribute('aria-selected'),'true');
    assert.equal(ui.get('#notes-pane').hidden,false);
    assert.equal(ui.get('#transcript-pane').hidden,true);
    assert.equal(ui.get('#presentation-pane').hidden,true);
    assert.equal(ui.get('#tab-quiz').hidden,true);
  }finally{ui.close();}
});

test('unverified draft presentation is labelled and separate from the blocked verified export',async()=>{
  const deck={lecture_title:'Матрицы',language:'ru',slides:[{title:'Тема',summary:'',bullets:['Матрица — это таблица чисел.'],source_timestamps:[0]}]};
  const draft={status:'draft_needs_review',verified:false,files:{pptx:{name:'presentation-draft.pptx',sha256:'a'},pdf:{name:'presentation-draft.pdf',sha256:'b'}},deck};
  const value={...result,notes:{notes_quality:'needs_review'},quality:{status:'needs_review'},draft_presentation:draft};
  const ui=setup(url=>response(url.endsWith('/result')?value:{id,status:'needs_review',stage:'quality',error_code:'notes_quality',failed_stage:'notes',error:'Academic notes still require content review.'}));
  try{
    await flush();
    assert.equal(ui.get('#draft-box').hidden,false);
    assert.equal(ui.get('#draft-pptx').getAttribute('href'),`/api/jobs/${id}/draft/pptx`);
    assert.equal(ui.get('#draft-pdf').getAttribute('href'),`/api/jobs/${id}/draft/pdf`);
    assert.equal(ui.get('#draft-pdf').hidden,false);
    assert.equal(ui.get('#pptx').hidden,true);assert.equal(ui.get('#pdf').hidden,true);
    assert.match(ui.get('#draft-box').textContent,/тексерілмеген|не проверен|not verified/i);
  }finally{ui.close();}
  const verified=setup(url=>response(url.endsWith('/result')?{...value,draft_presentation:{...draft,status:'draft_render_failed'}}:{id,status:'needs_review',stage:'quality'}));
  try{await flush();assert.equal(verified.get('#draft-box').hidden,true);}finally{verified.close();}
});

test('draft status shows the unverified-places banner with a list and is not shown as an error',async()=>{
  const deck={lecture_title:'Матрицы',language:'ru',slides:[{title:'Тема',summary:'',bullets:['Матрица — это таблица чисел.'],source_timestamps:[0]}]};
  const draft={status:'draft_needs_review',verified:false,files:{pptx:{name:'presentation-draft.pptx',sha256:'a'}},deck};
  const places=[{kind:'draft_gap',title:'',source_ids:[6,7],source_timestamps:[24,28],quote:'Ранг матрицы показывает число строк.'},
                {kind:'needs_review',title:'Деление',source_ids:[27],source_timestamps:[108],quote:'Каждый элемент в матрице делим на 3.'}];
  const value={...result,notes:{notes_quality:'source_checked',draft:true},quality:{status:'draft',draft_mode:true},draft_presentation:draft,
               draft_mode:{enabled:true,gate:'concepts',draft_gaps:[places[0]],unverified_places:places}};
  const ui=setup(url=>response(url.endsWith('/result')?value:{id,status:'draft',stage:'quality',error_code:'draft_only',failed_stage:'concepts',
    error:'Unverified places: draft_gap [6, 7]',draft_mode:true,draft_on_gate_block:true}));
  try{
    await flush();
    assert.equal(ui.get('#draft-box').hidden,false);
    assert.equal(ui.get('#draft-count').hidden,false);
    assert.match(ui.get('#draft-count').textContent,/\b2\b/);
    assert.match(ui.get('#draft-count').textContent,/Черновик|Жоба|Draft/i);
    assert.equal(ui.get('#draft-places-link').getAttribute('href'),'#draft-places');
    const items=[...ui.w.document.querySelectorAll('#draft-places li')];
    assert.equal(items.length,2);
    assert.match(items[0].textContent,/00:24/);assert.match(items[0].textContent,/Ранг матрицы/);
    assert.equal(ui.get('#error').hidden,true,'a draft is not an error');
    assert.equal(ui.get('#pptx').hidden,true);assert.equal(ui.get('#pdf').hidden,true);
    assert.doesNotMatch(ui.get('#status').textContent,/Өңдеу тоқтады|тексеру қажет/i);
    assert.equal(ui.get('#progress-panel').dataset.state,'draft');
  }finally{ui.close();}
});

test('the project library knows the draft status',async()=>{
  const html=fs.readFileSync(path.join(root,'web/workspace.html'),'utf8');
  assert.match(html,/<option value="draft" data-i18n="status.draft">/);
  const ui=setup(()=>response({}),{saved:null});
  try{await flush();assert.notEqual(ui.w.eval("t('status.draft')"),'status.draft');}finally{ui.close();}
});
test('saved draft opens through GET, previews rendered pages, and exposes only recorded downloads',async()=>{
  const calls=[];
  const slides=[{title:'Матрицы',layout:'title'},{title:'Умножение матриц',layout:'explanation'}];
  const draft={status:'draft_needs_review',verified:false,deck:{slides},files:{pptx:{name:'presentation-draft.pptx'}},render_report:{status:'passed'}};
  const value={...result,notes:{notes_quality:'needs_review'},quality:{status:'draft'},draft_presentation:draft};
  const ui=setup((url,options)=>{calls.push([url,options?.method||'GET']);return response(url.endsWith('/result')?value:{id,status:'draft',stage:'quality'});});
  try{
    await flush();
    assert.equal(ui.get('#draft-preview').hidden,false);
    assert.match(ui.get('#draft-slide-image').src,/draft-preview\/0\.png$/);
    ui.get('#tab-presentation').click();
    ui.get('#draft-thumbnails button:nth-child(2)').click();
    assert.match(ui.get('#draft-slide-image').src,/draft-preview\/1\.png$/);
    assert.equal(ui.get('#draft-thumbnails button:nth-child(2)').getAttribute('aria-current'),'true');
    assert.equal(ui.get('#draft-pdf').hidden,true);
    assert.equal(ui.get('#pptx').hidden,true);
    assert(calls.every(([,method])=>method==='GET'));
  }finally{ui.close();}
});

test('a new workspace exposes all three result tabs with no downloadable result',async()=>{
  const ui=setup(()=>response({}),{saved:null});
  try{
    await flush();
    assert.equal(ui.get('#results').hidden,false);
    for(const name of ['transcript','notes','presentation']){
      const tab=ui.get('#tab-'+name);
      assert.equal(tab.hidden,false);
      tab.click();
      assert.equal(tab.getAttribute('aria-selected'),'true');
      assert.equal(ui.get('#empty-state').hidden,false);
      assert.equal(ui.get('#'+name+'-pane').hidden,true);
    }
  }finally{ui.close();}
});
test('quick draft defers the quality step and upgrades only after a click',async()=>{
  const calls=[];
  const value={...result,verification_pending:['full_notes_coverage'],draft_presentation:{
    status:'draft_needs_review',verified:false,files:{pptx:{name:'presentation-draft.pptx'}},deck:{slides:[]}
  }};
  const ui=setup((url,options)=>{
    calls.push([url,options?.method||'GET']);
    return response(url.endsWith('/result')?value:{id,status:'draft',stage:'pptx',verification_mode:'quick_draft'});
  });
  try{
    await flush();
    assert.equal(ui.get('#verification-mode').value,'quick_draft');
    assert.equal(ui.get('#verify-draft').hidden,false);
    assert.equal(ui.get('[data-step=quality]').classList.contains('done'),false);
    assert.equal(calls.some(([,method])=>method==='POST'),false);
    ui.w.confirm=()=>true;
    ui.get('#verify-draft').click();
    await flush();
    assert.deepEqual(calls.filter(([,method])=>method==='POST'),[[`/api/jobs/${id}/retry?verification_mode=full`,'POST']]);
  }finally{ui.close();}
});

test('landing demo cycles through real saved slide images and localizes controls',()=>{
  const dom=new JSDOM(fs.readFileSync(path.join(root,'web/index.html'),'utf8'),{url:'http://127.0.0.1:8000/',runScripts:'dangerously'});
  const w=dom.window;
  try{
    for(const file of ['i18n.js','landing.js']){
      const script=w.document.createElement('script');
      script.textContent=fs.readFileSync(path.join(root,'web',file),'utf8');
      w.document.head.append(script);
    }
    assert.equal(w.document.querySelectorAll('.process-grid li').length,4);
    assert.equal(w.document.querySelectorAll('.feature').length,3);
    assert.equal(w.document.querySelector('#demo-position').textContent,'1 / 3');
    for(let index=1;index<=3;index++)assert(fs.statSync(path.join(root,'web',`demo-${index}.webp`)).size>0);
    w.document.querySelector('#demo-next').click();
    assert.equal(w.document.querySelector('#demo-position').textContent,'2 / 3');
    assert.match(w.document.querySelector('#demo-slide').getAttribute('src'),/demo-2\.webp$/);
    w.LF.change('ru');
    assert.equal(w.document.querySelector('#demo-next').getAttribute('aria-label'),'Следующий слайд');
    assert.match(w.document.querySelector('#demo-slide').alt,/От лекции к слайду/);
    assert.equal(w.document.querySelector('a[href="/workspace"]')!==null,true);
  }finally{w.close();}
});

test('approved design is served last on both pages and replaces the old hero',()=>{
  for(const page of ['index.html','workspace.html']){
    const html=fs.readFileSync(path.join(root,'web',page),'utf8');
    const styles=[...html.matchAll(/<link rel="stylesheet" href="([^"]+)"/g)].map(match=>match[1]);
    assert.match(styles.at(-1),/approved-design\.css\?v=\d+\.\d+\.\d+$/);
    if(page==='workspace.html'){
      const document=new JSDOM(html).window.document;
      assert(document.querySelector('details.advanced:not([open]) #verification-mode'));
      assert(document.querySelector('details.transcript-diagnostics:not([open]) #asr-review'));
    }
    assert(!html.includes('hero-visual'));
  }
  const landing=fs.readFileSync(path.join(root,'web/index.html'),'utf8');
  assert(landing.includes('home.hero.line1'));
  assert(fs.statSync(path.join(root,'web/campus-hero.webp')).size>0);
  const css=fs.readFileSync(path.join(root,'web/approved-design.css'),'utf8');
  const product=fs.readFileSync(path.join(root,'web/product.css'),'utf8');
  assert(product.includes('.landing .hero-copy h1 { font-size:clamp(44px,4.2vw,64px)'));
  assert(css.includes('.approved-landing .hero h1 {font-family:Inter'));
  assert(css.includes("url('/static/campus-hero.webp')"));
  assert(css.includes('@media (prefers-reduced-motion:reduce)'));
});

test('new lectures default to automatic processing while saved Full mode remains visible',async()=>{
  const fresh=setup(()=>response({}),{saved:null});
  try{await flush();assert.equal(fresh.get('#verification-mode').value,'automatic');}
  finally{fresh.close();}
  const saved=setup(url=>response(url.endsWith('/result')?result:{id,status:'needs_review',stage:'quality',verification_mode:'full'}));
  try{await flush();assert.equal(saved.get('#verification-mode').value,'full');assert.match(saved.get('#job-mode').textContent,/Толық тексеру/);}
  finally{saved.close();}
});

test('ASR review shows saved uncertainty and never submits a decision automatically',async()=>{
  const calls=[];
  const review={original_sha256:'a'.repeat(64),segments:[{source_id:5,start:49.94,end:64.22,
    text:'sotyk bogra',uncertain_words:['sotyk'],alternatives:[],current_sha256:'b'.repeat(64)}]};
  const ui=setup((url,options)=>{
    calls.push([url,options?.method]);
    if(url.endsWith('/asr-review'))return response(review);
    if(url.endsWith('/result'))return response(result);
    return response({id,status:'needs_review',stage:'quality'});
  });
  try{
    await flush();await flush();
    assert.equal(ui.get('#asr-review').hidden,false);
    assert.match(ui.get('#asr-review').textContent,/sotyk bogra/);
    assert.match(ui.get('#asr-review audio').src,/audio-review\/5/);
    assert.equal(ui.get('#asr-review button').disabled,true);
    assert(!calls.some(([,method])=>method==='POST'));
  }finally{ui.close();}
});
