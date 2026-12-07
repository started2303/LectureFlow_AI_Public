import {detectTab} from './permissions.js';
import {classify,publicURL,parseCaptions,sourceInputs} from './sources.js';
import {chunks, clear, put} from './db.js';
import {saveExport} from './exports.js';
const BASE = 'http://127.0.0.1:8000/api/extension';
const own = chrome.runtime.getURL('');
let operation, downloadBusy = false, creatingOffscreen;
chrome.sidePanel.setPanelBehavior({openPanelOnActionClick: false}).catch(() => {});
chrome.action.onClicked.addListener(tab => {
  chrome.sidePanel.open({windowId: tab.windowId}).catch(() => {});
});
chrome.storage.local.setAccessLevel({accessLevel: 'TRUSTED_CONTEXTS'});

async function exclusive(fn, wait = false) {
  while (operation) {
    if (!wait) throw new Error('Действие уже выполняется.');
    await operation.catch(() => {});
  }
  const pending = Promise.resolve().then(fn);
  operation = pending;
  try { return await pending; }
  finally { operation = null; }
}

async function api(path, options = {}) {
  let r;
  try { r = await fetch(BASE + path, {...options, headers: {'X-LectureFlow-Extension': '1',...options.headers},
    signal: AbortSignal.timeout(options.body ? 120000 : 12000)}); }
  catch { throw new Error('Сервер недоступен. Запустите LectureFlow AI на 127.0.0.1:8000 и повторите.'); }
  if (!r.ok) throw new Error(r.status === 409 ? 'Файл ещё не готов или проверка не разрешила экспорт.' :
    r.status === 413 ? 'Размер записи превышает допустимый.' :
    r.status === 422 ? 'Сервер отклонил источник или формат файла. Выберите другой источник.' :
    'Не удалось выполнить запрос. Проверьте сервер и повторите.');
  return r;
}
async function context(windowId) {
  const window = Number.isInteger(windowId) ? {windowId} : {lastFocusedWindow: true};
  const [tab] = await chrome.tabs.query({active: true, ...window});
  if (!Number.isInteger(tab?.id)) return {lesson: null, pageURL: null};
  if (tab.url && !/^https?:/.test(tab.url)) return {lesson: null, pageURL: null};
  try {
    const frames=await detectTab(tab),top=frames.find(f=>f.frameId===0);
    if (top) return {tabId:tab.id, pageURL:tab.url || top.url, lesson:classify(top,frames.filter(f=>f.frameId!==0))};
  } catch {
    // The panel can request permission even when Chrome withholds the tab URL.
  }
  return {tabId:tab.id, pageURL:tab.url || null, lesson:null, accessRequired:true};
}
async function state(windowId) {
  const ctx = await context(windowId);
  let {transfer} = await chrome.storage.local.get('transfer');
  if (transfer?.phase === 'recording' && !operation) {
    const contexts = await chrome.runtime.getContexts({contextTypes: ['OFFSCREEN_DOCUMENT']});
    const recording = contexts.length && (await sendRecording({type: 'status'}).catch(() => null))?.recording;
    if (!recording && !operation) {
      transfer = {...transfer, phase: 'interrupted'};
      await chrome.storage.local.set({transfer});
    }
  }
  if (transfer && ['fetching','uploading'].includes(transfer.phase) && !operation) {
    // An interrupted network operation never starts itself again after a worker restart.
    transfer = {...transfer, phase: transfer.phase === 'fetching' ? 'incomplete' : 'interrupted'}; await chrome.storage.local.set({transfer});
  }
  try {
    const health = await (await api('/ready')).json();
    const jobs = await (await api('/jobs')).json();
    return {...ctx, transfer, health, jobs, online: true};
  } catch (e) { return {...ctx, transfer, jobs: [], online: false, error: e.message}; }
}
async function offscreen() {
  if (creatingOffscreen) return creatingOffscreen;
  creatingOffscreen = (async () => {
    if (!await chrome.offscreen.hasDocument()) await chrome.offscreen.createDocument({url: 'offscreen.html',
      reasons: ['USER_MEDIA', 'BLOBS'], justification: 'Explicit tab audio recording and local export blob downloads.'});
  })();
  try { await creatingOffscreen; } finally { creatingOffscreen = null; }
}
async function sendRecording(message) {
  const result = await chrome.runtime.sendMessage({target: 'recorder', ...message});
  if (!result?.ok) throw new Error('Запись недоступна. Нажмите значок расширения на вкладке урока и повторите.');
  return result;
}
async function upload() {
  const {transfer} = await chrome.storage.local.get('transfer');
  if (!transfer || !['ready','interrupted','uploading'].includes(transfer.phase)) throw new Error('Сначала завершите запись.');
  const parts = await chunks();
  if (!parts.length) throw new Error('Запись прервана. Начните новую запись.');
  const data = new FormData();
  const title = transfer.lesson.title.replace(/\.(mp4|webm)$/i, '')
    .replace(/[\\/:*?"<>|\x00-\x1f]/g, ' ').trim().slice(0, 100) || 'lesson';
  const suffix = transfer.filename?.endsWith('.mp4') ? 'mp4' : 'webm';
  data.append('file', new Blob(parts, {type: transfer.mime || 'audio/webm'}), `${title}.${suffix}`);
  data.append('source_lesson', transfer.lesson.url); data.append('request_key', transfer.key);
  data.append('media_kind', transfer.kind);
  data.append('source_id',transfer.sourceId||'');data.append('attribution',JSON.stringify(transfer.attribution||transfer.lesson.attribution||{}));
  await chrome.storage.local.set({transfer: {...transfer, phase: 'uploading'}});
  try {
    const result = await (await api('/jobs', {method: 'POST', body: data})).json();
    // Commit the binding before deleting recoverable media.
    await chrome.storage.local.set({['lesson:' + transfer.lesson.url]: result.job_id, transfer: null});
    await clear(); return result;
  } catch (e) {
    await chrome.storage.local.set({transfer: {...transfer, phase: 'ready'}}); throw e;
  }
}
async function resourceFetch(page,resource,basis,maxBytes) {
  const u=publicURL(resource);if(!u)throw new Error('Недопустимый адрес источника.');
  await api('/validate-source',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({page,resource:u.href,basis})});
  if(!await chrome.permissions.contains({origins:[u.origin+'/*']}))throw new Error('Разрешите доступ к сайту источника и повторите попытку.');
  const r=await fetch(u.href,{credentials:'omit',redirect:'error',signal:AbortSignal.timeout(120000)});
  if(!r.ok || Number(r.headers.get('content-length')||0)>maxBytes)throw new Error('Источник недоступен или превышает допустимый размер.');
  if(basis==='captions'){
    const reader=r.body.getReader(),parts=[];let size=0;
    while(true){const {done,value}=await reader.read();if(done)break;size+=value.length;if(size>maxBytes){await reader.cancel();throw new Error('Размер субтитров превышает допустимый.');}parts.push(value);}
    return new Response(new Blob(parts),{headers:r.headers});
  }
  return r;
}
async function start(kind, expectedURL, sourceId, windowId) {
  const {lesson, tabId} = await context(windowId);
  const source = sourceId ? lesson?.sources.find(s => s.id === sourceId) : lesson?.sources[0];
  if (!lesson || lesson.url !== expectedURL || !sourceInputs(source, lesson.captureAllowed).includes(kind))
    throw new Error('Выберите доступный источник урока. Возможно, страница изменилась.');
  const health = await (await api('/ready')).json();
  const existing = (await (await api('/jobs')).json()).find(j => j.source_lesson === lesson.url && (j.source_id||'')===source.id);
  if (existing) return {job_id: existing.id};
  const {transfer} = await chrome.storage.local.get('transfer');
  if (transfer) throw new Error('Завершите, отправьте или удалите предыдущую запись.');
  const attribution = source.attribution || lesson.attribution;
  const record = {lesson, sourceId:source.id, attribution, tabId, key: crypto.randomUUID(), kind, phase: kind === 'tab_audio' ? 'recording' : 'fetching'};
  if (kind === 'transcript' || kind === 'captions') {
    const transcript = source.transcript;
    const track = source.tracks?.[0];
    const original = kind === 'transcript' ? transcript.text :
      await (await resourceFetch(source.frameURL || lesson.url, track.url, 'captions', 2000000)).text();
    const language = (kind === 'transcript' ? transcript.language : track.language) || lesson.language || '';
    const segments = parseCaptions(original);
    if (!segments.length) throw new Error('Не удалось прочитать временные метки транскрипта или субтитров.');
    return (await api('/transcripts',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
      source_lesson:lesson.url,source_id:source.id,request_key:record.key,language,original,segments,attribution
    })})).json();
  }
  await clear();
  if (kind === 'tab_audio') {
    await offscreen();
    let streamId;
    try { streamId = await chrome.tabCapture.getMediaStreamId({targetTabId: tabId}); }
    catch { throw new Error('Нажмите значок LectureFlow AI на вкладке урока и повторите запись.'); }
    await chrome.storage.local.set({transfer: record});
    try { await sendRecording({type: 'start', streamId, key: record.key, maxBytes: health.max_bytes, maxSeconds: health.max_seconds}); }
    catch (e) { await chrome.storage.local.set({transfer: null}); throw e; }
  } else {
    const u = publicURL(source.download);
    if (!u || !/\.(mp4|webm)$/i.test(u.pathname))
      throw new Error('Разрешённая ссылка скачивания не обнаружена. Используйте запись вкладки.');
    await chrome.storage.local.set({transfer: record});
    try {
      const response = await resourceFetch(source.frameURL||lesson.url,u.href,source.basis,health.max_bytes);
      if (!response.ok || !/^video\/(mp4|webm)/i.test(response.headers.get('content-type') || '')) throw new Error();
      const reader = response.body.getReader(); let size = 0, index = 0;
      while (true) {
        const {done, value} = await reader.read(); if (done) break;
        size += value.length;
        if (size > health.max_bytes) { await reader.cancel(); throw new Error(); }
        await put(index++, new Blob([value]));
      }
      if (!size) throw new Error();
      await chrome.storage.local.set({transfer: {...record, phase: 'ready', filename: /\.mp4$/i.test(u.pathname) ? 'lesson.mp4' : 'lesson.webm', mime: response.headers.get('content-type')}});
    } catch {
      await clear(); await chrome.storage.local.set({transfer: null});
      throw new Error('Прямое скачивание недоступно. Можно явно включить запись звука вкладки.');
    }
    return await upload();
  }
  return {};
}
async function handle(m) {
  if (m.type === 'state') return state(m.windowId);
  if (m.type === 'detail' && /^[a-f0-9-]{36}$/.test(m.id)) return (await api('/jobs/' + m.id)).json();
  if (m.type === 'preview' && /^[a-f0-9-]{36}$/.test(m.id) && Number.isInteger(m.index) && m.index>=0 && m.index<144) {
    const version=/^[a-f0-9]{64}$/.test(m.revision||'') ? `?v=${m.revision}` : '';
    const response=await api(`/jobs/${m.id}/preview/${m.index}.png${version}`,{cache:'no-store'});
    const bytes=new Uint8Array(await response.arrayBuffer());
    if(bytes.length>4*1024*1024) throw new Error('Не удалось показать слайд.');
    let binary='';
    for(let offset=0;offset<bytes.length;offset+=8192)binary+=String.fromCharCode(...bytes.subarray(offset,offset+8192));
    return btoa(binary);
  }
  if (m.type === 'download' && /^[a-f0-9-]{36}$/.test(m.id) && ['pptx','pdf','docx'].includes(m.kind)) {
    if (downloadBusy) throw new Error('Дождитесь завершения текущего скачивания.');
    downloadBusy = true;
    try {
    // Validate through the same existing gated export route, then download a local blob.
    const response = await api(`/jobs/${m.id}/file/${m.kind}`);
    const draftLabel = response.headers.get('X-LectureFlow-Verification') === 'draft-not-verified' ? '-DRAFT-NOT-VERIFIED' : '';
    const data = await response.arrayBuffer();
    await offscreen();
    // Store export separately from recording chunks, avoiding large runtime messages.
    await saveExport(new Blob([data], {type: response.headers.get('content-type')}));
    const r = await sendRecording({type: 'export-url'});
    await chrome.downloads.download({url: r.url, filename: `LectureFlow-${m.id}-${m.kind === 'docx' ? 'notes' : 'presentation'}${draftLabel}.${m.kind}`, saveAs: true});
    return {};
    } finally { downloadBusy = false; }
  }
  return exclusive(async () => {
    if (m.type === 'start') return start(m.kind, m.url, m.sourceId, m.windowId);
    if (m.type === 'retry' && /^[a-f0-9-]{36}$/.test(m.id))
      return (await api(`/jobs/${m.id}/retry`, {method: 'POST'})).json();
    if (m.type === 'stop') { await sendRecording({type: 'stop'}); return {}; }
    if (m.type === 'upload') return await upload();
    if (m.type === 'discard') {
      if (await chrome.offscreen.hasDocument()) await sendRecording({type: 'cancel'});
      await clear(); await chrome.storage.local.set({transfer: null}); return {};
    }
    throw new Error('Неизвестное действие.');
  });
}
chrome.runtime.onMessage.addListener((m, sender, reply) => {
  if (m.target === 'recorder') return;
  if (m.type === 'open' && sender.tab && /^https?:/.test(sender.url||'')) {
    chrome.sidePanel.open({tabId: sender.tab.id}); return;
  }
  if (!sender.url?.startsWith(own) || sender.id !== chrome.runtime.id) return;
  if (m.type === 'recorded' && sender.url === own + 'offscreen.html') {
    exclusive(async () => {
      const {transfer} = await chrome.storage.local.get('transfer');
      if (!transfer || transfer.key !== m.key || !['recording', 'interrupted'].includes(transfer.phase)) return;
      await chrome.storage.local.set({transfer: {...transfer, phase: 'ready'}});
      await upload();
    }, true).then(() => reply({ok: true})).catch(() => reply({ok: false}));
    return true;
  }
  handle(m).then(data => reply({ok: true, data})).catch(e => reply({ok: false, error:
    /[А-Яа-я]/.test(e.message) ? e.message : 'Действие недоступно. Откройте урок, нажмите значок LectureFlow AI и повторите.'})); return true;
});
// Never continue recording a different lesson after SPA navigation or tab closure.
async function stopOnNavigation(tabId) {
  const {transfer} = await chrome.storage.local.get('transfer');
  if (transfer?.tabId === tabId && transfer.phase === 'recording') await sendRecording({type: 'stop'}).catch(() => {});
}
chrome.tabs.onRemoved.addListener(stopOnNavigation);
chrome.tabs.onUpdated.addListener((id, change) => { if (change.url) stopOnNavigation(id); });
