// One listener per accessible frame, injected only after user activation/site grant.
(() => {
  if(globalThis.LFContent)return;
  globalThis.LFContent=true;
  async function detect(){return globalThis.LFAdapters.detect(globalThis.LFDetector.scan());}
  chrome.runtime.onMessage.addListener((m,sender,reply)=>{
    if(m.type==='detect'){detect().then(reply).catch(()=>reply(null));return true;}
  });
  if(window===window.top){
    const button=document.createElement('button');button.id='lectureflow-open';button.textContent='LectureFlow AI';
    button.style.cssText='position:fixed;right:24px;bottom:24px;z-index:2147483646;background:#292b29;color:#fff9ed;border:1px solid #ddd1bd;border-radius:18px;padding:14px 20px;font:600 14px system-ui;cursor:pointer';
    button.onclick=()=>chrome.runtime.sendMessage({type:'open'});document.body.append(button);
  }
})();
