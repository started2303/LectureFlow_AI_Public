const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const {JSDOM} = require('../.runtime/ui-tests/node_modules/jsdom');
const code = fs.readFileSync(require('node:path').join(__dirname,'../extension/content.js'),'utf8');
function setup(html) {
  const dom = new JSDOM(html,{url:'https://stepik.org/lesson/816014/step/3',runScripts:'outside-only'});
  const w=dom.window;let listener;
  w.chrome={runtime:{onMessage:{addListener:fn=>listener=fn},sendMessage:()=>{}}};
  w.setInterval=()=>0;w.AbortSignal.timeout=()=>undefined;
  w.fetch=async()=>({ok:true,json:async()=>({lessons:[{id:816014,title:'Actual API envelope fixture',steps:[]}]})});
  for(const file of ['detector.js','adapters.js'])w.eval(fs.readFileSync(require('node:path').join(__dirname,'../extension',file),'utf8'));w.eval(code);
  return {w,close:()=>w.close(),detect:()=>new Promise(resolve=>listener({type:'detect'},{},resolve))};
}
test('player URLs and signed download links do not become downloadable sources',async()=>{
  const t=setup('<video src="https://stepik.org/media/a.mp4"></video><a download href="https://stepik.org/media/a.mp4?signature=secret">video</a>');
  try {const l=await t.detect();assert.equal(l.videos.length,1);assert.equal(l.downloads.length,0);assert.ok(!JSON.stringify(l).includes('secret'));}finally{t.close();}
});
test('only explicit unsigned same-origin media downloads qualify; captions are detected',async()=>{
  const t=setup('<video><track kind="captions" src="captions.vtt"></video><a download href="https://stepik.org/media/a.mp4">video</a>');
  try {const l=await t.detect();assert.equal(l.downloads[0].url,'https://stepik.org/media/a.mp4');assert.equal(l.videos[0].tracks.length,1);}finally{t.close();}
});
test('encrypted event blocks capture and direct download',async()=>{
  const t=setup('<video></video><a download href="https://stepik.org/media/a.mp4">video</a>');
  try {t.w.document.querySelector('video').dispatchEvent(new t.w.Event('encrypted'));const l=await t.detect();assert.equal(l.videos[0].protectedMedia,true);}finally{t.close();}
});
test('SPA movement cannot reuse another lesson title or button',async()=>{
  const t=setup('<h1>Lesson</h1>');
  try {assert.equal((await t.detect()).lessonId,'816014');t.w.history.replaceState({},'', '/course/127714/promo');assert.equal((await t.detect()).url,'https://stepik.org/course/127714/promo');}finally{t.close();}
});
