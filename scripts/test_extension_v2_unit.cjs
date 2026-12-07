const {test}=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require('../.runtime/ui-tests/node_modules/jsdom');
test('generic detector includes dynamic videos and accessible shadow DOM',()=>{
 const dom=new JSDOM('<h1>Unknown university</h1><div id="host"></div>',{url:'https://unknown.example/course',runScripts:'outside-only'});
 try{const w=dom.window;w.eval(fs.readFileSync(path.join(__dirname,'../extension/detector.js'),'utf8'));
  w.document.querySelector('#host').attachShadow({mode:'open'}).innerHTML='<video><source src="/lecture.webm"></video>';
  const found=w.LFDetector.scan();assert.equal(found.videos.length,1);assert.equal(found.site,'unknown.example');assert.equal(found.videos[0].src,'https://unknown.example/lecture.webm');
 }finally{dom.window.close();}
});
test('classification preserves multiple sources, blocks YouTube and parses timed captions',async()=>{
 const {classify,parseCaptions,publicURL}=await import('../extension/sources.js');
 const page={url:'https://school.example/lesson',title:'Lesson',videos:[{id:'v0',area:1},{id:'v1',area:20}],frames:[],downloads:[]};
 const result=classify(page);assert.equal(result.sources.length,2);assert.equal(result.sources[0].id,'v1');
 assert.equal(classify({...page,restricted:true}).captureAllowed,false);
 assert.equal(publicURL('https://school.example/x.webm?token=secret'),null);
 assert.deepEqual(parseCaptions('WEBVTT\n\n00:01.000 --> 00:04.000\nWater is a compound.'),[{start:1,end:4,text:'Water is a compound.'}]);
});

test('a denied iframe cannot hide the accessible main frame', async () => {
 const {detectTab} = await import('../extension/permissions.js');
 const targets = [];
 globalThis.chrome = {scripting:{executeScript: async ({target, files}) => {
  targets.push(target);
  if (!files && target.allFrames) throw new Error('Missing host permission');
  return files ? [] : [{frameId: 0, result: {title: 'Main frame'}}];
 }}};
 try {
  assert.deepEqual(await detectTab({id: 12}), [{frameId: 0, title: 'Main frame'}]);
  assert.deepEqual(targets.slice(-2), [{tabId: 12, frameIds: [0]}, {tabId: 12, frameIds: [0]}]);
 } finally {
  delete globalThis.chrome;
 }
});

test('tab capture is disabled when another player in the tab is protected', async () => {
 const {classify,sourceInputs} = await import('../extension/sources.js');
 const page = {url: 'https://school.example/lesson', title: 'Lesson',
  videos: [{id: 'main', tracks: [{url: 'https://school.example/lecture.vtt'}]}]};
 const frame = {frameId: 2, url: 'https://school.example/embed', videos: [{id: 'other', protectedMedia: true}]};
 const result = classify(page, [frame]);
 assert.equal(result.captureAllowed, false);
 assert.deepEqual(sourceInputs(result.sources.find(s => s.id === 'main'), result.captureAllowed), ['captions']);
});

test('a published timed transcript is preferred to a caption track and upload', async () => {
 const { classify, sourceInputs } = await import('../extension/sources.js');
 const page = {
  title: 'Lecture', url: 'https://school.example/lesson',
  videos: [{id: 'video-0', src: 'https://school.example/video.webm', tracks:[{url:'https://school.example/captions.vtt'}]}],
  downloads: [{url:'https://school.example/video.webm'}],
  transcripts: [{text:'WEBVTT\n\n00:01.000 --> 00:04.000\nRead the transcript.'}],
 };
 const lesson = classify(page);
 assert.deepEqual(sourceInputs(lesson.sources[0], lesson.captureAllowed), ['transcript','captions','download','tab_audio']);
 const ambiguous = classify({...page, videos: [...page.videos, {id:'video-1'}]});
 assert.equal(ambiguous.sources.find(s => s.id === 'video-0').transcript, null);
 assert.deepEqual(sourceInputs(ambiguous.sources.find(s => s.id === 'transcript-0'), true), ['transcript']);
 const untimed = classify({...page, videos: [], downloads: [], transcripts: [{text:'Text without timing.'}]});
 assert.equal(untimed.untimedTranscript, true);
 assert.equal(untimed.sources.length, 0);
});

test('a stop-time recording notification waits for the active operation and submits once', async () => {
 const vm = require('node:vm');
 const worker = fs.readFileSync(path.join(__dirname, '../extension/background.js'), 'utf8').replace(/^import .*;$/gm, '');
 const own = 'chrome-extension://test/';
 const transfer = {key:'recording', phase:'recording', kind:'tab_audio', lesson:{title:'Lecture',url:'https://school.example'}};
 const persisted = {transfer};
 let receive, stop, count = 0;
 const stopRequest = new Promise(resolve => { stop = resolve; });
 const context = {
  chrome: {
   sidePanel:{async setPanelBehavior(){}},
   action:{onClicked:{addListener(){}}},
   storage:{local:{setAccessLevel(){}, get:async key => ({[key]:persisted[key]}), set:async next => Object.assign(persisted,next)}},
   runtime:{id:'test',getURL:() => own,onMessage:{addListener(fn){receive=fn;}},sendMessage:() => stopRequest},
   tabs:{onRemoved:{addListener(){}},onUpdated:{addListener(){}}},
  },
  AbortSignal, Blob, FormData,
  fetch:async () => { count++; return {ok:true,json:async () => ({job_id:'completed'})}; },
  chunks:async () => [new Blob(['audio'])],
  clear:async () => {},
 };
 vm.runInNewContext(worker, context);
 const request = (message, page) => new Promise(resolve => receive(message, {id:'test',url:own+page},resolve));
 const stopping = request({type:'stop'}, 'panel.html');
 const finished = request({type:'recorded',key:'recording'}, 'offscreen.html');
 stop({ok:true});
 assert.equal((await stopping).ok, true);
 assert.equal((await finished).ok, true);
 assert.equal((await request({type:'recorded',key:'recording'}, 'offscreen.html')).ok, true);
 assert.equal(count, 1);
 assert.equal(persisted.transfer, null);
});

test('panel detects the main frame even when Chrome omits tab.url', async () => {
 const vm = require('node:vm');
 const worker = fs.readFileSync(path.join(__dirname, '../extension/background.js'), 'utf8').replace(/^import .*;$/gm, '');
 const url = 'https://school.example/lecture';
 let receive, open, opened, query;
 const context = {
  chrome: {
   sidePanel:{async setPanelBehavior(options){assert.equal(options.openPanelOnActionClick,false);},async open(options){opened=options;}},
   action:{onClicked:{addListener(fn){open=fn;}}},
   runtime:{id:'test',getURL:()=> 'chrome-extension://test/',onMessage:{addListener(fn){receive=fn;}}},
   storage:{local:{setAccessLevel(){},get:async () => ({})}},
   tabs:{query:async filter => {query=filter;return [{id:5}];},onRemoved:{addListener(){}},onUpdated:{addListener(){}}},
  },
  AbortSignal,
  fetch:async () => ({ok:true,json:async () => []}),
  detectTab:async () => [{frameId:0,url,title:'Lecture'}],
  classify:page => page,
 };
 vm.runInNewContext(worker, context);
 open({windowId:9});
 assert.equal(opened.windowId,9);
 const reply = await new Promise(resolve => receive({type:'state',windowId:9},{id:'test',url:'chrome-extension://test/panel.html'},resolve));
 assert.equal(query.windowId,9);
 assert.equal(reply.data.pageURL,url);
 assert.equal(reply.data.lesson.title,'Lecture');
});

test('withheld tab URL leaves a working, origin-scoped permission action', async () => {
 const panel = fs.readFileSync(path.join(__dirname,'../extension/panel.js'),'utf8').replace(/^import .*;$/gm,'');
 const html = fs.readFileSync(path.join(__dirname,'../extension/panel.html'),'utf8');
 const dom = new JSDOM(html,{url:'https://panel.example/',runScripts:'outside-only'});
 const {window} = dom;
 const requests = [];
 try {
  let granted = false;
  window.setInterval = () => {};
  window.sourceInputs = () => [];
  window.chrome = {
   windows:{getCurrent:async () => ({id:9})},
   runtime:{sendMessage:async () => ({ok:true,data:{online:true,accessRequired:!granted,
     pageURL:granted?'https://school.example/lesson':null,jobs:[]}})},
   storage:{local:{get:async () => ({})}},
   permissions:{request:async input => {requests.push(...input.origins);granted=true;return true;}},
  };
  await window.eval('(async () => {'+panel+'\nawait refresh();})()');
  await new Promise(resolve => setImmediate(resolve));
  const grant = window.document.querySelector('#grant');
  const form = window.document.querySelector('#site-access');
  assert.equal(grant.disabled,false);
  grant.click();
  assert.equal(form.hidden,false);
  window.document.querySelector('#site-address').value = 'https://school.example/lesson?unit=123';
  await form.onsubmit({preventDefault(){}});
  assert.deepEqual(requests,['https://school.example/*']);
  assert.equal(form.hidden,true);
 } finally {
  window.close();
 }
});

test('retry gives instant feedback, submits once and shows the actual processing stage', async () => {
 const panel = fs.readFileSync(path.join(__dirname,'../extension/panel.js'),'utf8').replace(/^import .*;$/gm,'');
 const html = fs.readFileSync(path.join(__dirname,'../extension/panel.html'),'utf8');
 const dom = new JSDOM(html,{url:'https://panel.example/',runScripts:'outside-only'});
 const {window} = dom;
 const url = 'https://commons.wikimedia.org/wiki/File:Lesson.webm';
 const source = {id:'commons-original', basis:'commons-license', title:'Hydrogen_lesson.webm'};
 const job = {id:'job', source_lesson:url, source_id:source.id, status:'failed', can_retry:true};
 let retries = 0, finishRetry;
 let refresh;
 const pending = new Promise(resolve => { finishRetry = resolve; });
 try {
  window.setInterval = callback => {refresh = callback;};
  window.sourceInputs = () => ['download'];
  window.chrome = {
   windows:{getCurrent:async () => ({id:9})},
   runtime:{sendMessage:async message => {
    if (message.type === 'retry') {
     retries++;
     assert.equal(message.id, job.id);
     await pending;
     Object.assign(job, {status:'running', stage:'reanalysis', can_retry:false});
    }
    const data = message.type === 'state'
     ? {online:true, pageURL:url, lesson:{url, title:source.title, sources:[source, {id:'player', title:source.title}]}, jobs:[job]}
     : job;
    return {ok:true,data};
   }},
  };
  await window.eval('(async () => {'+panel+'\n})()');
  await new Promise(resolve => setImmediate(resolve));
  const field = id => window.document.getElementById(id);
  assert.equal(field('title').textContent, 'Hydrogen lesson');
  assert.equal(field('sources').hidden, true);
  assert.equal(field('saved'), null);
  assert.equal(field('generate').textContent, 'Повторить обработку');
  const started = field('generate').onclick();
  assert.equal(field('generate').disabled, true);
  assert.match(field('message').textContent, /Запускаем/);
  await field('generate').onclick();
  finishRetry();
  await started;
  assert.equal(retries, 1);
  assert.equal(field('generate').hidden, true);
  assert.equal(field('stage').textContent, 'Уточняем распознавание');
  Object.assign(job, {status:'failed', error_code:'inference_budget', exports:{docx:true}});
  await refresh();
  assert.match(field('job-error').textContent, /лимит запросов/);
  assert.equal(window.document.querySelector('[data-kind=docx]').hidden, false);
  assert.equal(window.document.querySelector('[data-kind=pptx]').hidden, true);
 } finally {
  window.close();
 }
});
