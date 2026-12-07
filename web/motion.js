'use strict';
(()=>{
  const root=document.documentElement;
  const preference=()=>{try{return localStorage.getItem('lectureflow-motion')!=='off';}catch{return true;}};
  let enabled=preference();
  const control=document.createElement('button');
  control.type='button';control.className='motion-toggle';
  const text=()=>window.LF?.t('motion.background')||'Background motion';
  function sync(){
    root.dataset.motion=enabled&&!document.hidden&&root.dataset.processing!=='true'?'on':'off';
    control.textContent=text();control.setAttribute('aria-pressed',String(enabled));
  }
  control.addEventListener('click',()=>{
    enabled=!enabled;
    try{localStorage.setItem('lectureflow-motion',enabled?'on':'off');}catch{}
    sync();
  });
  document.querySelector('.workspace-footer,.site-footer')?.append(control);
  document.addEventListener('visibilitychange',sync);
  document.addEventListener('DOMContentLoaded',sync,{once:true});
  window.addEventListener('lectureflow:language',sync);
  window.addEventListener('storage',event=>{if(event.key==='lectureflow-motion'){enabled=preference();sync();}});
  new MutationObserver(sync).observe(root,{attributes:true,attributeFilter:['data-processing']});
  sync();
})();
