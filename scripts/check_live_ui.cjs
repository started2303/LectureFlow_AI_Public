// Read the actual local API through the real app JS; no fixture results.
const fs=require('node:fs');
const assert=require('node:assert/strict');
const path=require('node:path');
const {JSDOM}=require('../.runtime/ui-tests/node_modules/jsdom');

(async()=>{
  const id=process.argv[2];assert(/^[a-f0-9-]{36}$/.test(id),'Provide a real job UUID');
  const base='http://127.0.0.1:8000';
  const html=await(await fetch(base+'/workspace')).text();
  const script=await(await fetch(base+'/static/app.js')).text();
  const dom=new JSDOM(html,{url:base+'/workspace?job='+id,runScripts:'outside-only'});
  const w=dom.window;w.structuredClone=structuredClone;w.AbortController=AbortController;
  const reconnect=process.argv.includes('--disconnect');let disconnected=false,posts=0;
  let closedPort;
  if(reconnect){
    const net=require('node:net');const server=net.createServer();
    await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));closedPort=server.address().port;
    await new Promise(resolve=>server.close(resolve));
  }
  w.fetch=(url,options)=>{
    if(options?.method==='POST')posts++;
    if(reconnect&&!disconnected&&url===`/api/jobs/${id}`){disconnected=true;return fetch(new URL(url,`http://127.0.0.1:${closedPort}`),options);}
    return fetch(new URL(url,base),options);
  };
  try{
    w.eval(script);
    const deadline=Date.now()+20000;
    while(Date.now()<deadline){
      const state=w.document.querySelector('#progress-panel').dataset.state;
      if(state!=='idle'&&(!reconnect||disconnected&&state!=='offline')&&w.document.querySelector('#connection').dataset.state)break;
      await new Promise(resolve=>setTimeout(resolve,30));
    }
    // Wait for the terminal result fetch to finish, if there is one.
    await new Promise(resolve=>setTimeout(resolve,150));
    const panel=w.document.querySelector('#progress-panel');
    const active=panel.dataset.state==='running';
    assert.equal(panel.getAttribute('aria-busy'),String(active));
    const report={job_id:id,state:panel.dataset.state,status:w.document.querySelector('#status').textContent,
      error_visible:!w.document.querySelector('#error').hidden,error:w.document.querySelector('#error-text').textContent,
      retry_visible:!w.document.querySelector('#retry-job').hidden,
      transcript_rows:w.document.querySelectorAll('.segment').length,pptx_visible:!w.document.querySelector('#pptx').hidden,
      verification:'DOM and real HTTP; no visual browser rendering'};
    if(reconnect){assert(disconnected);assert.notEqual(panel.dataset.state,'offline');assert.equal(posts,0);
      if(['running','completed'].includes(report.state))assert.equal(report.error_visible,false);
      else assert(!report.error.includes('Сервермен байланыс үзілді'),'Recovered connection must show the actual job issue');
      report.connection_recovery='Actual failed TCP GET, automatic retry to real API, no POST';}
    if(!active)assert.notEqual(panel.dataset.state,'idle');
    const file=path.resolve(__dirname,'../data/quality/ui-live-'+id+(reconnect?'-reconnect':'')+'.json');
    fs.mkdirSync(path.dirname(file),{recursive:true});fs.writeFileSync(file,JSON.stringify(report,null,2));
    console.log(JSON.stringify(report,null,2));
  }finally{w.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
