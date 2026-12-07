// Real unpacked Chromium extension + local FastAPI + copies of real saved jobs.
// The accessible lesson scenario below is a DOM/API fixture, never an ASR claim.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '..');
process.env.PLAYWRIGHT_BROWSERS_PATH = path.join(root,'.runtime/extension-tests/browsers');
delete process.env.SSLKEYLOGFILE;
const {chromium} = require('../.runtime/extension-tests/node_modules/playwright');
const id = 'bbpkpcoehnchmhhnlfddefmoobimafob';
const origin = `chrome-extension://${id}`;
const report = {date:'2026-11-27', inference:false, checks:[]};
const record = (name, details) => report.checks.push({name,details});
(async()=>{
  const profile = fs.mkdtempSync(path.join(root,'.runtime/extension-profile-'));
  const downloads=path.join(root,'.runtime/extension-integration/downloads');fs.mkdirSync(downloads,{recursive:true});
  fs.mkdirSync(path.join(profile,'Default'));
  fs.writeFileSync(path.join(profile,'Default/Preferences'),JSON.stringify({download:{default_directory:downloads,prompt_for_download:false},extensions:{ui:{developer_mode:true}}}));
  const launchOptions = {
    executablePath:process.env.LECTUREFLOW_TEST_CHROME || (fs.existsSync(path.join(root,'.runtime/extension-tests/chrome/chrome-win64/chrome.exe')) ? path.join(root,'.runtime/extension-tests/chrome/chrome-win64/chrome.exe') : chromium.executablePath()),headless:true,acceptDownloads:true,
    ignoreDefaultArgs:['--disable-extensions'],args:['--enable-unsafe-extension-debugging']};
  let context = await chromium.launchPersistentContext(profile,launchOptions);
  context.setDefaultTimeout(30000);
  const installation=await (await context.browser().newBrowserCDPSession()).send('Extensions.loadUnpacked',{path:path.join(root,'extension')});
  assert.equal(installation.id,id);
  try {
    const panel = await context.newPage();
    const errors=[];panel.on('pageerror',e=>errors.push(e.message));
    await panel.setViewportSize({width:400,height:850});
    await panel.goto(origin+'/panel.html');
    const worker = context.serviceWorkers()[0] || await context.waitForEvent('serviceworker');
    assert.equal(worker.url(),origin+'/background.js'); record('unpacked-install',worker.url());
    await panel.locator('#connection').filter({hasText:'подключён'}).waitFor();
    record('backend-from-extension',await panel.locator('#connection').innerText());
    const lesson = await context.newPage();
    await lesson.goto('https://stepik.org/lesson/816014/step/3?unit=819351');
    await lesson.waitForTimeout(7000);
    record('real-stepik', {url:lesson.url(),title:await lesson.title(),videoCount:await lesson.locator('video').count()});
    record('real-stepik-api',await lesson.evaluate(async()=>{
      const r=await fetch('/api/lessons/816014');const value=await r.json();
      return {status:r.status,title:value.lessons?.[0]?.title,steps:value.lessons?.[0]?.steps?.length};
    }));
    // Exercise detection against the same API envelope, explicitly marked fixture.
    await context.route('https://stepik.org/lesson/999999/step/*',r=>r.fulfill({contentType:'text/html',body:'<!doctype html><h1>Integration fixture</h1><video></video>'}));
    await context.route('https://stepik.org/api/lessons/999999',r=>r.fulfill({json:{lessons:[{id:999999,title:'Integration fixture',steps:[999998]}]}}));
    await context.route('https://stepik.org/api/steps/999998',r=>r.fulfill({json:{steps:[{id:999998,lesson:999999,position:1,block:{name:'video',video:{subtitles:[]}}}]}}));
    await lesson.goto('https://stepik.org/lesson/999999/step/1');
    await lesson.locator('#lectureflow-open').waitFor();
    await lesson.locator('#lectureflow-open').click();
    const detection=await worker.evaluate(async()=>{
      const tabs=await chrome.tabs.query({url:'https://stepik.org/lesson/999999/step/1'});
      return chrome.tabs.sendMessage(tabs[0].id,{type:'detect'});
    });
    assert.equal(detection.title,'Integration fixture'); assert.equal(detection.video,true); assert.equal(detection.download,null);
    record('fixture-detection-and-sidepanel-button',detection);
    const opts=await worker.evaluate(()=>chrome.sidePanel.getPanelBehavior());
    assert.equal(opts.openPanelOnActionClick,true);record('sidepanel-action',opts);
    const panelContexts=await worker.evaluate(()=>chrome.runtime.getContexts({contextTypes:['SIDE_PANEL']}));
    record('native-sidepanel-context',{count:panelContexts.length});
    assert.ok(panelContexts.length>0,'Side Panel API did not create its native panel context');
    const capturePermission=await worker.evaluate(async()=>{
      const [tab]=await chrome.tabs.query({url:'https://stepik.org/lesson/999999/step/1'});
      try {await chrome.tabCapture.getMediaStreamId({targetTabId:tab.id});return {streamIdGranted:true,recorded:false};}
      catch(e){return {streamIdGranted:false,recorded:false,reason:e.message};}
    });record('tab-capture-without-toolbar-invocation',capturePermission);
    const jobs=await panel.evaluate(async()=> (await chrome.runtime.sendMessage({type:'state'})).data.jobs);
    assert.ok(jobs.length >= 2);
    const saved=jobs.find(j=>j.id==='1022d49b-234c-4176-b599-7e94b7731914');
    await panel.locator('summary').click();
    await panel.locator('#saved').selectOption(saved.id);
    await panel.locator('#job:not([hidden])').waitFor();
    await panel.locator('.slide').first().waitFor({state:'attached'});
    assert.match(await panel.locator('#badge').innerText(),/DRAFT/);
    assert.ok((await panel.locator('#transcript').innerText()).length>100);
    await panel.locator('[data-tab=slides]').click();
    assert.equal(await panel.locator('.slide').count(),7);
    record('saved-job', {id:saved.id,slides:await panel.locator('.slide').count(),badge:await panel.locator('#badge').innerText()});
    const files=await worker.evaluate(async(job)=>{
      const output={};
      for(const kind of ['pptx','pdf','docx']){
        const r=await fetch(`http://127.0.0.1:8000/api/extension/jobs/${job}/file/${kind}`,{headers:{'X-LectureFlow-Extension':'1'}});
        output[kind]={status:r.status,bytes:(await r.arrayBuffer()).byteLength,mime:r.headers.get('content-type')};
      }return output;
    },saved.id);record('real-saved-download-endpoints',files);
    assert.equal(files.pptx.status,200);assert.equal(files.pdf.status,200);assert.equal(files.docx.status,200);
    for (const kind of ['pptx','pdf','docx']) {
    const beforeDownload=await worker.evaluate(()=>chrome.downloads.search({limit:100}));
    const previousIDs=beforeDownload.map(x=>x.id);
    await panel.locator(`[data-kind=${kind}]`).click();
    let downloaded, downloadsState;
    for(let attempt=0;attempt<50;attempt++) {
      downloadsState=await worker.evaluate(()=>chrome.downloads.search({limit:10,orderBy:['-startTime']}));
      downloaded=downloadsState.find(x=>x.byExtensionId===id && x.state==='complete' && !previousIDs.includes(x.id));
      if(downloaded)break;
      await new Promise(resolve=>setTimeout(resolve,200));
    }
    assert.ok(downloaded?.fileSize>1000,JSON.stringify({downloadsState,message:await panel.locator('#message').innerText()}));
    assert.equal(downloaded.fileSize,files[kind].bytes);
    assert.equal(fs.readFileSync(downloaded.filename).subarray(0,2).toString(),kind==='pdf' ? '%P' : 'PK');
    record('sidepanel-download-button',{kind,state:downloaded.state,bytes:downloaded.fileSize});
    }
    await panel.reload();await panel.locator('#connection').filter({hasText:'подключён'}).waitFor();
    await panel.locator('#job:not([hidden])').waitFor();
    await panel.locator('.slide').first().waitFor({state:'attached'});
    assert.match(await panel.locator('#job-title').innerText(),/сохранённое задание/);
    record('panel-reload-saved-job',true);
    const denied=await lesson.evaluate(async()=>{
      try {const r=await fetch('http://127.0.0.1:8000/api/extension/ready',{headers:{'X-LectureFlow-Extension':'1'}});return r.status;} catch{return 'browser-blocked';}
    });assert.notEqual(denied,200);record('web-origin-rejected',denied);
    assert.deepEqual(errors,[]);record('panel-script-errors',errors);
    await context.setOffline(true);
    await panel.locator('#refresh').click();
    await panel.locator('#connection').filter({hasText:'Сервер недоступен'}).waitFor();
    record('offline-message',await panel.locator('#connection').innerText());
    await context.setOffline(false);
    await panel.locator('#refresh').click();
    await panel.locator('#connection').filter({hasText:'подключён'}).waitFor();
    record('offline-recovery',true);
    // Real MediaRecorder bytes from our own synthetic tone, never a lecture/ASR claim.
    // The test-only backend validates media but blocks all model submissions.
    const testEvidence=await worker.evaluate(async()=>{
      const r=await fetch('http://127.0.0.1:8000/api/extension/test-evidence',{headers:{'X-LectureFlow-Extension':'1'}});
      if(!r.ok)throw Error('Use scripts/verify_extension.py: upload tests require the no-inference test server');
      return r.json();
    });
    assert.equal(testEvidence.inference,false);
    const position=100+Math.floor(Math.random()*800000);
    const source=`https://stepik.org/lesson/999999/step/${position}`;
    const audioUpload=await panel.evaluate(async(source)=>{
      const audio=new AudioContext();await audio.resume();
      const oscillator=audio.createOscillator(), sink=audio.createMediaStreamDestination();
      oscillator.connect(sink);oscillator.start();
      const parts=[],recorder=new MediaRecorder(sink.stream,{mimeType:'audio/webm;codecs=opus'});
      recorder.ondataavailable=e=>parts.push(e.data);
      const stopped=new Promise(resolve=>recorder.onstop=resolve);
      recorder.start(100);await new Promise(resolve=>setTimeout(resolve,1800));recorder.stop();await stopped;
      oscillator.stop();sink.stream.getTracks().forEach(t=>t.stop());await audio.close();
      const blob=new Blob(parts,{type:'audio/webm'});
      const db=await import(chrome.runtime.getURL('db.js'));await db.clear();await db.put(0,blob);
      const transfer={lesson:{url:source,title:'Owned synthetic WebM test'},key:crypto.randomUUID(),kind:'tab_audio',phase:'ready'};
      await chrome.storage.local.set({transfer});
      const uploaded=await chrome.runtime.sendMessage({type:'upload'});
      // Restore the same recorded bytes under a new request key: still the same lesson.
      await db.put(0,blob);await chrome.storage.local.set({transfer:{...transfer,key:crypto.randomUUID()}});
      const duplicate=await chrome.runtime.sendMessage({type:'upload'});
      return {bytes:blob.size,uploaded,duplicate};
    },source);
    assert.equal(audioUpload.uploaded.ok,true,JSON.stringify(audioUpload));
    assert.equal(audioUpload.duplicate.data.job_id,audioUpload.uploaded.data.job_id);
    record('real-browser-webm-upload-and-deduplication',audioUpload);
    // A permitted explicit download fixture uses real browser-produced video+audio.
    const videoBytes=await panel.evaluate(async()=>{
      const audio=new AudioContext();await audio.resume();const oscillator=audio.createOscillator();
      const sink=audio.createMediaStreamDestination();oscillator.connect(sink);oscillator.start();
      const canvas=document.createElement('canvas');canvas.width=64;canvas.height=64;
      const stream=canvas.captureStream(10);stream.addTrack(sink.stream.getAudioTracks()[0]);
      const drawing=setInterval(()=>{const c=canvas.getContext('2d');c.fillStyle='#30332f';c.fillRect(0,0,64,64);},50);
      const parts=[],recorder=new MediaRecorder(stream,{mimeType:'video/webm;codecs=vp8,opus'});
      recorder.ondataavailable=e=>parts.push(e.data);const done=new Promise(r=>recorder.onstop=r);
      recorder.start();await new Promise(r=>setTimeout(r,1800));recorder.stop();await done;
      clearInterval(drawing);oscillator.stop();stream.getTracks().forEach(t=>t.stop());await audio.close();
      return Array.from(new Uint8Array(await new Blob(parts).arrayBuffer()));
    });
    // MediaRecorder WebM lacks a finalized duration: remux the owned fixture locally.
    const videoPath=path.join(root,'.runtime/extension-integration/owned-video.webm');fs.writeFileSync(videoPath,Buffer.from(videoBytes));
    require('node:child_process').execFileSync(path.join(root,'.venv/Scripts/python.exe'),['-c',
      'import av,sys; a=av.open(sys.argv[1]); b=av.open(sys.argv[2],"w",format="webm"); streams={s.index:b.add_stream_from_template(s) for s in a.streams}; [(setattr(p,"stream",streams[p.stream.index]),b.mux(p)) for p in a.demux() if p.dts is not None]; b.close(); a.close()',videoPath,videoPath+'.final.webm'],{windowsHide:true});
    await context.route('https://stepik.org/media/lectureflow-owned.webm',r=>r.fulfill({contentType:'video/webm',body:fs.readFileSync(videoPath+'.final.webm')}));
    await lesson.goto(`https://stepik.org/lesson/999999/step/${position+1}`);await lesson.bringToFront();
    await lesson.evaluate(()=>{const a=document.createElement('a');a.download='owned.webm';a.href='/media/lectureflow-owned.webm';a.textContent='Download video';document.body.append(a);});
    const imported=await panel.evaluate(async(url)=>chrome.runtime.sendMessage({type:'start',kind:'download',url}),`https://stepik.org/lesson/999999/step/${position+1}`);
    assert.equal(imported.ok,true,JSON.stringify(imported));record('permitted-download-fixture',imported);
    await lesson.goto(`https://stepik.org/lesson/999999/step/${position+2}`);await lesson.bringToFront();
    await lesson.evaluate(()=>{const a=document.createElement('a');a.download='missing.webm';a.href='/media/lectureflow-missing.webm';document.body.append(a);});
    await context.route('https://stepik.org/media/lectureflow-missing.webm',r=>r.fulfill({status:403,body:'Private error: fixture token must never appear in panel'}));
    const unavailable=await panel.evaluate(async(url)=>chrome.runtime.sendMessage({type:'start',kind:'download',url}),`https://stepik.org/lesson/999999/step/${position+2}`);
    assert.equal(unavailable.ok,false);assert.ok(!unavailable.error.includes('token'));record('unavailable-media-safe-error',unavailable);
    const submissions=await worker.evaluate(async()=> (await fetch('http://127.0.0.1:8000/api/extension/test-evidence',{headers:{'X-LectureFlow-Extension':'1'}})).json());
    assert.equal(submissions.submissions.length,2);record('no-inference-media-validation',submissions);
    await panel.screenshot({path:path.join(root,'.runtime/extension-integration/panel.png'),fullPage:true});
    // Exercise Chrome's actual extension-card Reload operation in this isolated profile.
    const manager=await context.newPage();await manager.goto('chrome://extensions/');
    const reloadResult=await manager.evaluate(async(id)=>new Promise(resolve=>{
      chrome.developerPrivate.reload(id,{failQuietly:true},()=>resolve({error:chrome.runtime.lastError?.message || null}));
    }),id);
    assert.equal(reloadResult.error,null,JSON.stringify(reloadResult));
    const reloadedPanel=await context.newPage();await reloadedPanel.goto(origin+'/panel.html');
    await reloadedPanel.locator('.slide').first().waitFor({state:'attached'});
    assert.equal(await reloadedPanel.locator('.slide').count(),7);
    record('chrome-extension-card-reload-reconnect',true);
    // Reload the extension in a fresh browser process using its persisted profile.
    await context.close();
    context=await chromium.launchPersistentContext(profile,launchOptions);
    const restored=await context.newPage();await restored.goto(origin+'/panel.html');
    await restored.locator('#connection').filter({hasText:'подключён'}).waitFor();
    await restored.locator('#job:not([hidden])').waitFor();
    await restored.locator('.slide').first().waitFor({state:'attached'});
    assert.equal(await restored.locator('.slide').count(),7);
    record('extension-browser-restart-reconnect',true);
  } finally {
    await context.close();
    fs.writeFileSync(path.join(root,'.runtime/extension-integration/browser-report.json'),JSON.stringify(report,null,2));
  }
  console.log(JSON.stringify(report,null,2));
})().catch(e=>{console.error(e);process.exitCode=1;});
