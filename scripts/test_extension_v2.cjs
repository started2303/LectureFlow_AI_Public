const fs=require('fs'),path=require('path'),assert=require('assert/strict');
const {chromium}=require('../.runtime/extension-tests/node_modules/playwright');
const root=path.resolve(__dirname,'..'),id='bbpkpcoehnchmhhnlfddefmoobimafob',origin='chrome-extension://'+id;
delete process.env.SSLKEYLOGFILE;
const output=path.join(root,'.runtime/extension-v2');fs.mkdirSync(output,{recursive:true});
const report={inference:false,sites:[]};
const sitesForVerification = [
 ['local','http://127.0.0.1:8000/test-lesson'],
 ['commons','https://commons.wikimedia.org/wiki/File:Properties_of_Hydrogen_-_Chemistry_for_All_-_FuseSchool.webm'],
 ['generic-public','https://www.w3schools.com/html/html5_video.asp'],
 ['stepik','https://stepik.org/lesson/816014/step/3?unit=819351'],
 ['youtube','https://www.youtube.com/watch?v=U-MNKK20Z_g'],
];
(async()=>{
 const profile=fs.mkdtempSync(path.join(root,'.runtime/v2-profile-'));fs.mkdirSync(path.join(profile,'Default'));
 fs.writeFileSync(path.join(profile,'Default/Preferences'),JSON.stringify({extensions:{ui:{developer_mode:true}}}));
 const context=await chromium.launchPersistentContext(profile,{executablePath:path.join(root,'.runtime/extension-tests/chrome/chrome-win64/chrome.exe'),headless:true,ignoreDefaultArgs:['--disable-extensions'],args:['--enable-unsafe-extension-debugging']});
 context.setDefaultTimeout(30000);
 try{
  const cdp=await context.browser().newBrowserCDPSession();await cdp.send('Extensions.loadUnpacked',{path:path.join(root,'extension')});
  const manager=await context.newPage();await manager.goto('chrome://extensions/');
  const grants=['http://127.0.0.1/*','https://commons.wikimedia.org/*','https://upload.wikimedia.org/*','https://stepik.org/*','https://www.youtube.com/*','https://www.w3schools.com/*'];
  for(const host of grants)await manager.evaluate(({id,host})=>new Promise((resolve,reject)=>{
   chrome.developerPrivate.addHostPermission(id,host,()=>chrome.runtime.lastError?reject(Error(chrome.runtime.lastError.message)):resolve());
  }),{id,host});
  const panel=await context.newPage();await panel.setViewportSize({width:420,height:850});await panel.goto(origin+'/panel.html');
  report.permissionRequest=await panel.evaluate(async(origins)=>Promise.race([
    chrome.permissions.request({origins}),new Promise(resolve=>setTimeout(()=>resolve('prompt-pending'),5000))]),grants);
  const worker=context.serviceWorkers()[0]||await context.waitForEvent('serviceworker');
  report.permissions=await worker.evaluate(()=>chrome.permissions.getAll());
  const page=await context.newPage();
  for(const [site,url]of sitesForVerification){
   const entry={site,url};report.sites.push(entry);
   try{
    await page.goto(url,{waitUntil:'domcontentloaded',timeout:45000});await page.bringToFront();await page.waitForTimeout(3000);
    const reply=await panel.evaluate(()=>chrome.runtime.sendMessage({type:'state'}));assert.equal(reply.ok,true,JSON.stringify(reply));
    const state=reply.data;entry.finalURL=page.url();entry.detected=!!state.lesson;entry.lesson=state.lesson;entry.error=state.error;
    if(!state.lesson)entry.debug=await worker.evaluate(async()=>{const [tab]=await chrome.tabs.query({active:true,lastFocusedWindow:true});try{return {tab,inject:await chrome.scripting.executeScript({target:{tabId:tab.id},files:['detector.js','adapters.js','content.js']})};}catch(e){return {tab,error:e.message};}});
    if(site==='local'||site==='commons'){
     assert.ok(state.lesson?.sources.some(s=>s.download),'Expected an authorized download candidate');
     const source=state.lesson.sources.find(s=>s.download);
     const started=Date.now();const imported=await panel.evaluate(({url,sourceId})=>chrome.runtime.sendMessage({type:'start',kind:'download',url,sourceId}),{url:state.lesson.url,sourceId:source.id});
     entry.import=imported;entry.acquisition_seconds=(Date.now()-started)/1000;assert.equal(imported.ok,true,JSON.stringify(imported));
    }
   }catch(e){entry.failure=e.message;}
   fs.writeFileSync(path.join(output,'multisite.json'),JSON.stringify(report,null,2));
  }
  report.backend=await worker.evaluate(async()=> (await fetch('http://127.0.0.1:8000/api/extension/test-evidence',{headers:{'X-LectureFlow-Extension':'1'}})).json());
  await panel.screenshot({path:path.join(output,'panel.png'),fullPage:true});
 }finally{await context.close();fs.writeFileSync(path.join(output,'multisite.json'),JSON.stringify(report,null,2));}
 console.log(JSON.stringify(report,null,2));
 for (const [site] of sitesForVerification) {
  const entry = report.sites.find(s => s.site === site);
  assert.ok(entry?.detected && !entry.failure, JSON.stringify(entry));
 }
 for (const site of ['local', 'commons']) {
  const entry = report.sites.find(s => s.site === site);
  assert.ok(entry.import?.ok, JSON.stringify(entry));
  const submission = report.backend.submissions.find(s => s.job_id === entry.import.data.job_id);
  assert.ok(submission?.media_kind === 'download' && submission.bytes > 0 && submission.duration > 0,
    `Expected fresh validated media for ${site}`);
 }
 const commons = report.sites.find(s => s.site === 'commons');
 assert.match(commons.lesson.attribution.license, /CC BY/);
 assert.ok(commons.lesson.attribution.creator);
 const youtube = report.sites.find(s => s.site === 'youtube').lesson;
 assert.ok(youtube.videoId && youtube.restricted && !youtube.captureAllowed);
})().catch(e=>{console.error(e);process.exitCode=1;});

