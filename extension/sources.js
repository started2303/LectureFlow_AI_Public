export function publicURL(value) {
  try {
    const u=new URL(value);
    if(!['https:','http:'].includes(u.protocol) || u.username || u.password || u.hash)return null;
    if([...u.searchParams.keys()].some(k=>/token|signature|auth|key|credential|expires/i.test(k)))return null;
    return u;
  } catch{return null;}
}
export function classify(page, frames=[]) {
  const sources=[];
  let untimedTranscript = false;
  for(const frame of [page,...frames]) {
    const prefix=frame.frameId ? `frame-${frame.frameId}-` : '';
    const transcripts = (frame.transcripts || []).filter(transcript => parseCaptions(transcript.text).length);
    untimedTranscript ||= transcripts.length < (frame.transcripts || []).length;
    const transcript = transcripts.length === 1 ? transcripts[0] : null;
    for(const [i,v] of (frame.videos||[]).entries()) {
      const download=(frame.downloads||[]).find(d=>d.url===v.src) || ((frame.videos?.length===1)?frame.downloads?.[0]:null);
      sources.push({...v,id:prefix+v.id,title:v.title||frame.title||`Видео ${i+1}`,frameURL:frame.url,tabVideo:true,
        download:download?.url||null,basis:download?'explicit-download':null,restricted:frame.restricted,
        transcript:frame.videos.length === 1 ? transcript : null,adapter:frame.adapter});
    }
    if (!frame.videos?.length) {
      for (const [i, download] of (frame.downloads || []).entries()) {
        sources.push({id:prefix+`resource-${i}`,title:download.title||frame.title,download:download.url,
          basis:'explicit-download',frameURL:frame.url,tracks:[],restricted:frame.restricted});
      }
    }
    if (!frame.videos?.length || frame.videos.length > 1 || transcripts.length > 1) {
      for (const [i, entry] of transcripts.entries()) {
        sources.push({id:prefix+`transcript-${i}`,title:`${frame.title} · Транскрипт ${i+1}`,
          frameURL:frame.url,tracks:[],transcript:entry,restricted:frame.restricted});
      }
    }
    if(frame.original) sources.unshift({id:prefix+'commons-original',title:frame.title,download:frame.original.url,basis:'commons-license',frameURL:frame.url,tracks:[],area:1e9,attribution:frame.attribution});
  }
  if(!sources.length && page.apiVideo)sources.push({id:'stepik-video',title:page.title,tracks:[],frameURL:page.url,tabVideo:true});
  const embeddedYouTube=[page,...frames].some(frame=>(frame.frames||[]).some(f=>
    /(^|\.)(youtube\.com|youtube-nocookie\.com|youtu\.be)$/.test(publicURL(f.url)?.hostname||'')));
  if(!sources.length && (embeddedYouTube || page.restricted))sources.push({id:'restricted-player',title:page.title,restricted:true,tracks:[]});
  sources.sort((a,b)=>(b.area||0)-(a.area||0));
  return {...page,sources,video:sources.length>0,captions:sources.some(s=>s.tracks?.length||s.transcript),
    protectedMedia:!!sources.length&&sources.every(s=>s.protectedMedia),
    untimedTranscript,
    captureAllowed:!page.restricted&&!embeddedYouTube&&!frames.some(f=>f.restricted)&&!sources.some(s=>s.protectedMedia),
    attribution:page.attribution||{title:page.title,source:page.url,creator:'',license:''}};
}
export function sourceInputs(source, captureAllowed) {
  if (!source || source.protectedMedia || source.restricted) return [];
  const inputs = [];
  if (source.transcript) inputs.push('transcript');
  if (source.tracks?.length) inputs.push('captions');
  if (source.download) inputs.push('download');
  if (captureAllowed && source.tabVideo) inputs.push('tab_audio');
  return inputs;
}
export function parseCaptions(raw) {
  const segments=[];
  const time=s=>s.split(':').reduce((a,v)=>a*60+Number(v.replace(',','.')),0);
  for(const block of raw.replace(/\r/g,'').split(/\n\s*\n/)) {
    const lines=block.split('\n'),i=lines.findIndex(l=>/^\d{1,2}:\d{2}(?::\d{2})?[.,]\d{3}\s+-->/.test(l));if(i<0)continue;
    const m=lines[i].match(/([\d:.,]+)\s+-->\s+([\d:.,]+)/);if(!m)continue;
    const text=lines.slice(i+1).join(' ').replace(/<[^>]*>/g,'').trim();
    const start=time(m[1]),end=time(m[2]);if(text&&Number.isFinite(start)&&end>start)segments.push({start,end,text});
  }
  return segments;
}
