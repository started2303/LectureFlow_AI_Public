(() => {
  if(globalThis.LFAdapters)return;
  const text = html => { const d=new DOMParser().parseFromString(String(html||''),'text/html');return d.body.textContent.trim().slice(0,2000); };
  async function json(url) {const r=await fetch(url,{credentials:'same-origin',signal:AbortSignal.timeout(8000)});if(!r.ok)throw Error('Metadata unavailable');return r.json();}
  const adapters=[
    {name:'Wikimedia Commons',canDetect:u=>u.hostname==='commons.wikimedia.org' && /\/wiki\/File[:%]/.test(u.pathname),
      async detectLesson(base) {
        const title=decodeURIComponent(location.pathname.slice('/wiki/'.length));
        const query=new URLSearchParams({action:'query',format:'json',prop:'imageinfo',titles:title,iiprop:'url|size|mime|extmetadata'});
        const data=await json('/w/api.php?'+query), page=Object.values(data.query?.pages||{})[0], info=page?.imageinfo?.[0], ext=info?.extmetadata||{};
        const license=text(ext.LicenseShortName?.value), licenseURL=ext.LicenseUrl?.value;
        const reusable=/^(CC BY|CC0|Public domain)/i.test(license) && !/NC|ND/i.test(license);
        const url=globalThis.LFDetector.cleanURL(info?.url);
        return {site:'Wikimedia Commons',title:title.replace(/^File:/,''), adapter:'commons',
          attribution:{title,creator:text(ext.Artist?.value),license,license_url:licenseURL||'',source:base.url},
          original:reusable && url && new URL(url).hostname==='upload.wikimedia.org' && /video\/(webm|mp4)/.test(info.mime) ? {url,mime:info.mime,bytes:info.size} : null};
      }},
    {name:'Stepik',canDetect:u=>u.hostname==='stepik.org',async detectLesson(base) {
      const m=location.pathname.match(/^\/lesson\/(\d+)\/step\/(\d+)/);if(!m)return {site:'Stepik',adapter:'stepik'};
      const data=await json('/api/lessons/'+m[1]), lesson=data.lessons?.[0], id=lesson?.steps?.[Number(m[2])-1];
      let apiVideo=false,captions=false;
      if(Number.isSafeInteger(id)){const step=(await json('/api/steps/'+id)).steps?.[0];if(step?.lesson===Number(m[1]) && step.position===Number(m[2])){apiVideo=step.block?.name==='video';captions=!!step.block?.video?.subtitles?.length;}}
      return {url:`https://stepik.org/lesson/${m[1]}/step/${m[2]}`,site:'Stepik',adapter:'stepik',title:lesson?.title||base.title,lessonId:m[1],stepId:id,apiVideo,captions,access:lesson?.steps?.length?'available':'unknown'};
    }},
    {name:'YouTube',canDetect:u=>/(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com)$/.test(u.hostname),async detectLesson(base) {
      const u=new URL(location.href),videoId=u.searchParams.get('v') || u.pathname.match(/\/(?:shorts|embed)\/([^/]+)/)?.[1] || (u.hostname==='youtu.be'?u.pathname.slice(1):null);
      let title=base.title,creator='';
      if(videoId && u.hostname==='www.youtube.com')try{const metadata=await json('/oembed?format=json&url='+encodeURIComponent('https://www.youtube.com/watch?v='+videoId));title=metadata.title||title;creator=metadata.author_name||'';}catch{}
      return {title,site:'YouTube',adapter:'youtube',videoId,restricted:true,attribution:{title,creator,source:base.url,license:''},
        reason:'Метаданные доступны. Разрешённый маршрут получения содержимого YouTube не подключён; скачивание и запись отключены.'};
    }}
  ];
  let cache;
  globalThis.LFAdapters={adapters,async detect(base){
    const adapter=adapters.find(a=>a.canDetect(new URL(location.href)));if(!adapter)return {...base,adapter:'generic'};
    const url = location.href;
    if(cache?.url===url && Date.now()-cache.time<30000)return {...base,...cache.metadata};
    try {
      const metadata = await adapter.detectLesson(base);
      cache = {url, time: Date.now(), metadata};
      return {...base, ...metadata};
    }
    catch{return {...base,adapter:adapter.name==='YouTube'?'youtube':'generic',site:adapter.name,metadataUnavailable:true,restricted:adapter.name==='YouTube'};}
  }};
})();
