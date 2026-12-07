import {sourceInputs} from './sources.js';

const $ = id => document.getElementById(id);
let state, selected, submitting = false, refreshing = false, pageIdentity;
let gallery, galleryPage=0, galleryRequest, galleryUrl;
const windowId = (await chrome.windows.getCurrent()).id;
async function send(message) {
  const r = await chrome.runtime.sendMessage({...message, windowId});
  if (!r?.ok) throw new Error(r?.error || 'Расширение перезапущено. Закройте и снова откройте панель.');
  return r.data;
}
function text(id, value) {
  if ($(id).textContent !== (value || '')) $(id).textContent = value || '';
}
const active = new Set(['queued', 'running', 'cancelling']);
const stages = {
  queued:'В очереди', validation:'Проверяем видео', audio:'Подготавливаем звук',
  transcription:'Распознаём речь', reanalysis:'Уточняем распознавание',
  cleaning:'Готовим транскрипт', visual:'Анализируем видеоряд', concepts:'Выделяем основные темы',
  education:'Структурируем материал', notes:'Пишем конспект', pptx:'Собираем презентацию',
  quality:'Проверяем результат', study:'Готовим учебные материалы', completed:'Готово',
  draft:'Черновик готов', needs_review:'Результат требует проверки',
  failed:'Обработка не завершилась', interrupted:'Обработка прервалась',
  cancelling:'Останавливаем обработку', cancelled:'Обработка остановлена',
};
function readableTitle(value) {
  return value.replace(/(?:\.(?:webm|mp4|mov))+$/i, '').replaceAll('_', ' ').trim();
}
function noteText(value) {
  if (typeof value === 'string') return value;
  if (Array.isArray(value)) return value.map(noteText).filter(Boolean).join('\n\n');
  if (!value || typeof value !== 'object') return '';
  return ['title','heading','text','content','paragraphs','sections','body','items','bullets','summary'].map(k => noteText(value[k])).filter(Boolean).join('\n\n');
}
async function showJob(id) {
  const job = await send({type:'detail',id});
  if (selected !== id) return;
  const nextGallery=job.preview ? {id,...job.preview} : null;
  if (gallery?.id!==nextGallery?.id || gallery?.revision!==nextGallery?.revision) {
    galleryPage=0;
    galleryRequest=null;
    clearGalleryImage();
  }
  gallery=nextGallery;
  $('job').hidden = false;
  const stage = job.status === 'running' ? stages[job.stage] : stages[job.status];
  text('stage', stage || 'Обработка лекции…');
  const jobIssue = job.status === 'failed' && job.error_code === 'inference_budget'
    ? 'Достигнут лимит запросов к локальной модели. Доступные результаты сохранены.'
    : job.can_retry && job.error_code === 'validation'
      ? 'Видео сохранено. Сервер не смог обработать файл.' : '';
  text('job-error', jobIssue);
  text('transcript',job.transcript?.segments?.map(s=>`[${Math.floor(s.start/60)}:${String(Math.floor(s.start%60)).padStart(2,'0')}] ${s.text}`).join('\n\n'));
  text('notes',noteText(job.notes));
  $('slides').replaceChildren();
  for (const [i, slide] of (job.deck?.slides || []).entries()) {
    const card = document.createElement('article'); card.className = 'slide';
    const title = document.createElement('h3'); title.textContent = `${i+1}. ${slide.title}`;
    const body = document.createElement('p'); body.textContent = [slide.summary,...(slide.bullets || [])].filter(Boolean).join('\n');
    card.append(title,body); $('slides').append(card);
  }
  const available = {transcript: !!$('transcript').textContent, notes: !!$('notes').textContent, slides: !!$('slides').children.length};
  const tabs = [...document.querySelectorAll('[data-tab]')];
  for (const button of tabs) button.hidden = !available[button.dataset.tab];
  const visible = tabs.find(button => !button.hidden && button.getAttribute('aria-pressed') === 'true')
    || tabs.find(button => !button.hidden);
  document.querySelector('nav').hidden = !visible;
  showResult(visible?.dataset.tab);
  const exports = job.exports || {pptx:false,pdf:false,docx:false};
  const exportIssues = [exports.pptx_issue, exports.pdf_issue].filter(Boolean).join(' ');
  if (exportIssues && !job.can_retry) text('job-error',[jobIssue,exportIssues].filter(Boolean).join(' '));
  for (const button of document.querySelectorAll('[data-kind]'))
    button.hidden = active.has(job.status) || !exports[button.dataset.kind];
  const hasExport = !active.has(job.status) && ['pptx','pdf','docx'].some(kind=>exports[kind]);
  document.querySelector('.downloads').hidden = !hasExport;
  $('badge').hidden = !hasExport || !job.verification;
  text('badge', job.verification);
}
async function refresh() {
  if (refreshing) return; refreshing = true;
  try {
    state = await send({type:'state'});
    text('connection',state.online ? '' : state.error);
    if (state.health) text('capture-limits', `Сервер принимает записи от ${state.health.min_seconds / 60} до ${state.health.max_seconds / 60} минут.`);
    const l = state.lesson;
    if(pageIdentity !== l?.url){selected=null;$('capture').hidden=true;}
    pageIdentity=l?.url;
    text('title',l?.title ? readableTitle(l.title) : 'Откройте страницу с видеоуроком');
    const chosen=$('sources').value;
    const sources = l?.sources || [];
    const choices = sources[0]?.basis === 'commons-license' ? sources.slice(0, 1) : sources;
    $('sources').replaceChildren(...choices.map(v => new Option(readableTitle(v.title || v.id), v.id)));
    if(choices.some(v=>v.id===chosen))$('sources').value=chosen;
    $('sources').hidden = choices.length < 2;
    const source=currentSource();
    const inputs = sourceInputs(source, l?.captureAllowed);
    const currentJob = jobForSource();
    text('detection',!l ? (state.accessRequired ? 'Разрешите доступ к сайту, чтобы проверить видео и субтитры.' :
      'Откройте урок на обычной веб-странице и нажмите значок LectureFlow AI.') :
      l.restricted ? l.reason || 'Обработка материалов с этого сайта недоступна.' :
      !source ? (l.untimedTranscript ? 'Обнаружен текст без временных меток. Для импорта нужен размеченный транскрипт, субтитры или доступное видео.' :
        'На доступной части страницы видео и субтитры не найдены.') :
      source.protectedMedia || source.restricted ? 'Обработка защищённого источника недоступна.' :
      inputs.length || currentJob ? '' : 'Нет доступного источника для обработки.');
    const attribution = source?.attribution || l?.attribution;
    text('attribution',attribution?.license ? [attribution.creator, attribution.license].filter(Boolean).join(' · ') : '');
    $('grant').disabled = !state.pageURL && !state.accessRequired;
    $('grant').hidden = !state.accessRequired;
    if (state.pageURL || !state.accessRequired) $('site-access').hidden = true;
    const canStart = !currentJob && inputs.length > 0;
    $('generate').hidden = !canStart && !currentJob?.can_retry;
    $('generate').disabled = submitting || !state.online || !!state.transfer;
    text('generate', currentJob?.can_retry ? 'Повторить обработку' : 'Конспект пен презентация жасау');
    $('from-captions').hidden = !canStart || $('generate').disabled || !inputs.slice(1).includes('captions');
    $('from-video').hidden = !canStart || $('generate').disabled || !inputs.slice(1).includes('download');
    const t = state.transfer;
    $('transfer').hidden = !t;
    if (t) {
      text('transfer-label', `${t.phase === 'recording' ? '● Записывается звук' : t.phase === 'uploading' ? 'Отправка на локальный сервер' : t.phase === 'incomplete' ? 'Скачивание прервано. Удалите неполный файл и повторите.' : t.phase === 'interrupted' ? 'Запись прервана. Можно отправить сохранённую часть или удалить её.' : 'Запись сохранена для отправки'} · ${t.lesson.title}`);
      $('stop').hidden = t.phase !== 'recording'; $('upload').hidden = !['ready','interrupted'].includes(t.phase);
    }
    if (t || !inputs.includes('tab_audio')) $('capture').hidden = true;
    selected = currentJob?.id;
    $('job').hidden = !selected;
    if (selected) await showJob(selected);
  } catch (e) {
    text('connection',e.message);
    $('generate').disabled = true;
    $('from-captions').hidden = $('from-video').hidden = true;
  }
  finally { refreshing = false; }
}
async function action(fn) {
  text('message','');
  try { await fn(); } catch (e) { text('message',e.message); }
  await refresh();
}
function currentSource(){return state?.lesson?.sources.find(s=>s.id===$('sources').value)||state?.lesson?.sources[0];}
function jobForSource() {
  const lesson = state?.lesson;
  const source = currentSource();
  return lesson && source ? state.jobs.find(job => job.source_lesson === lesson.url && (job.source_id || '') === source.id) : null;
}
$('sources').onchange=()=>{selected=null;$('capture').hidden=true;refresh();};
async function requestSiteAccess(address) {
  let site;
  try { site = new URL(address); } catch { throw new Error('Введите адрес сайта, начиная с https:// или http://.'); }
  if (!['https:', 'http:'].includes(site.protocol) || site.username || site.password)
    throw new Error('Введите обычный адрес сайта без имени пользователя и пароля.');
  if (!await chrome.permissions.request({origins: [site.origin + '/*']}))
    throw new Error('Доступ к сайту не предоставлен.');
}
$('grant').onclick = () => {
  if (state?.pageURL) return action(() => requestSiteAccess(state.pageURL));
  if (!state?.accessRequired) return;
  $('site-access').hidden = false;
  $('site-address').focus();
};
$('site-access').onsubmit = event => {
  event.preventDefault();
  return action(() => requestSiteAccess($('site-address').value));
};
async function generate(requestedKind) {
  const source=currentSource();if(!source)return;
  const existing = jobForSource();
  if (existing) {
    if (existing.can_retry) {
      text('message', 'Запускаем повторную обработку…');
      await send({type:'retry', id:existing.id});
      text('message', '');
    }
    selected = existing.id;
    await showJob(selected);
    return;
  }
  const lesson = state.lesson;
  const inputs = sourceInputs(source, lesson.captureAllowed);
  const kind = requestedKind || inputs[0];
  if (!inputs.includes(kind)) return;
  if (kind === 'tab_audio') {
    $('capture').hidden = false;
    return;
  }
  const resource = kind === 'captions' ? source.tracks[0].url : kind === 'download' ? source.download : null;
  try {
    if (resource && !await chrome.permissions.request({origins:[new URL(resource).origin+'/*']}))
      throw new Error('Доступ к источнику не предоставлен.');
    text('message', kind === 'download' ? 'Загрузка видео…' : 'Импорт текста с временными метками…');
    const result = await send({type:'start', kind, url:lesson.url, sourceId:source.id});
    selected = result.job_id;
    text('message','');
  } catch (e) {
    $('capture').hidden = state.lesson?.url !== lesson.url || !inputs.includes('tab_audio');
    throw e;
  }
}
async function submit(kind) {
  if (submitting) return;
  submitting = true;
  $('generate').disabled = true;
  try { await action(() => generate(kind)); }
  finally { submitting = false; await refresh(); }
}
$('generate').onclick = () => submit();
$('from-captions').onclick = () => submit('captions');
$('from-video').onclick = () => submit('download');
$('consent').onchange = () => { $('record').disabled = !$('consent').checked; };
$('record').onclick = () => action(async()=>{
  if (!$('consent').checked) return;
  await send({type:'start',kind:'tab_audio',url:state.lesson.url,sourceId:currentSource()?.id}); $('capture').hidden = true;
  $('consent').checked = false; $('record').disabled = true;
});
for (const type of ['stop','upload','discard']) $(type).onclick = () => action(()=>send({type}));
function showResult(tab) {
  document.querySelectorAll('[data-tab]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.tab === tab)));
  for (const id of ['transcript','notes','slides']) $(id).hidden = id !== tab;
  $('slide-gallery').hidden = tab!=='slides' || !gallery;
  if (!$('slide-gallery').hidden) showGallery();
}
function clearGalleryImage() {
  if (galleryUrl) URL.revokeObjectURL(galleryUrl);
  galleryUrl=null;
  $('slide-image').removeAttribute('src');
  $('slide-image').hidden=true;
}
async function showGallery() {
  const {id,revision,titles}=gallery;
  const index=galleryPage;
  text('slide-count',`${index+1} / ${titles.length}`);
  $('slide-previous').disabled=index===0;
  $('slide-next').disabled=index===titles.length-1;
  const key=`${id}:${revision}:${index}`;
  if(galleryRequest===key)return;
  galleryRequest=key;
  clearGalleryImage();
  try {
    const encoded=await send({type:'preview',id,index,revision});
    if(galleryRequest!==key || selected!==id)return;
    const bytes=Uint8Array.from(atob(encoded),char=>char.charCodeAt(0));
    galleryUrl=URL.createObjectURL(new Blob([bytes],{type:'image/png'}));
    $('slide-image').src=galleryUrl;
    $('slide-image').alt=titles[index];
    $('slide-image').hidden=false;
  } catch {
    if(galleryRequest===key)text('slide-count',`${index+1} / ${titles.length} · Предпросмотр недоступен`);
  }
}
$('slide-previous').onclick=()=>{if(galleryPage>0){galleryPage--;showGallery();}};
$('slide-next').onclick=()=>{if(galleryPage+1<gallery?.titles.length){galleryPage++;showGallery();}};
document.querySelectorAll('[data-tab]').forEach(button => button.onclick = () => showResult(button.dataset.tab));
document.querySelectorAll('[data-kind]').forEach(button => button.onclick = () => action(()=>send({type:'download',id:selected,kind:button.dataset.kind})));
refresh(); setInterval(refresh,3000);
