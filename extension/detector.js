// Isolated-world generic detector. Bounded scans; no network interception.
(() => {
  if (globalThis.LFDetector) return;
  const encrypted = new WeakSet(); let dirty = true, snapshot, last = 0, lastURL;
  document.addEventListener('encrypted', e => { encrypted.add(e.target); dirty = true; }, true);
  const cleanURL = value => {
    if(typeof value!=='string' || !value.trim())return null;
    try { const u = new URL(value, location.href); if (!/^https?:$/.test(u.protocol) || u.username || u.password) return null;
      if ([...u.searchParams.keys()].some(k => /token|signature|auth|key|credential|expires/i.test(k))) return null;
      u.hash = ''; return u.href;
    } catch { return null; }
  };
  function scan() {
    if (!dirty && lastURL === location.href && Date.now()-last < 3000) return snapshot;
    dirty = false; last = Date.now(); lastURL = location.href;
    const roots = [document], videos = [], frames = [], downloads = [], transcripts = [];
    let visited = 0;
    for (let i=0; i<roots.length && i<40; i++) {
      const root = roots[i];
      for (const node of root.querySelectorAll('*')) {
        if (++visited > 12000) break;
        if (node.shadowRoot) roots.push(node.shadowRoot);
      }
      for (const video of root.querySelectorAll('video')) {
        if (videos.length >= 24) break;
        const rect = video.getBoundingClientRect(), raw = video.currentSrc || video.src || video.querySelector('source')?.src;
        const src = cleanURL(raw), tracks = [...video.querySelectorAll('track[kind="captions"],track[kind="subtitles"]')].slice(0,8).map(t=>({url:cleanURL(t.src),language:t.srclang,label:t.label})).filter(t=>t.url);
        videos.push({id:`video-${videos.length}`,title:video.getAttribute('aria-label') || video.title || '',src,
          blob:raw?.startsWith('blob:') || false, protectedMedia:!!video.mediaKeys || encrypted.has(video),
          tracks,area:Math.max(0,rect.width*rect.height),duration:Number.isFinite(video.duration)?video.duration:null});
      }
      for (const a of root.querySelectorAll('a[href]')) {
        if (downloads.length>=24) break;
        const url=cleanURL(a.href);
        if (url && /\.(mp4|webm)$/i.test(new URL(url).pathname) && (a.hasAttribute('download') || /download|скачать|original file/i.test(a.textContent))) downloads.push({url,title:a.textContent.trim().slice(0,200)});
      }
      for (const f of root.querySelectorAll('iframe[src]')) { if(frames.length<16)frames.push({url:cleanURL(f.src),title:f.title}); }
      for (const t of root.querySelectorAll('[itemprop="transcript"],[data-lectureflow-transcript]')) {
        if(transcripts.length<4 && t.textContent.trim().length>=100)transcripts.push({text:t.textContent.trim().slice(0,200000),language:t.lang || document.documentElement.lang});
      }
    }
    const metadata=[];
    for(const node of [...document.querySelectorAll('script[type="application/ld+json"]')].slice(0,8)) {
      if(node.textContent.length>100000)continue;
      try { const j=JSON.parse(node.textContent); for(const obj of (Array.isArray(j)?j:[j,...(j['@graph']||[])]))
        if(obj['@type']==='VideoObject')metadata.push({name:obj.name,description:obj.description,license:cleanURL(obj.license),url:cleanURL(obj.contentUrl)});
      } catch {}
    }
    snapshot={url:cleanURL(location.href),title:(document.querySelector('meta[property="og:title"]')?.content || document.querySelector('h1')?.textContent || document.title).trim().slice(0,300),
      site:document.querySelector('meta[property="og:site_name"]')?.content || location.hostname,language:document.documentElement.lang,
      videos,downloads,frames,transcripts,metadata};
    return snapshot;
  }
  new MutationObserver(()=>{dirty=true;}).observe(document.documentElement,{subtree:true,childList:true});
  globalThis.LFDetector={scan,cleanURL};
})();
