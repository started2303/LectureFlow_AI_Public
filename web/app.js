'use strict';
const t=(key,values)=>window.LF?.t(key,values)??key;
const $ = selector => document.querySelector(selector);
let jobId = null, result = null, currentSlide = 0, timer = null, busy = false, blobUrl = null;
let transcriptDirty = false, slidesDirty = false;
let currentJob = null;
let rawView = false;
let elapsedTimer=null, pollEpoch=0, renderedJob=null;
let partialShown=false;
let previewRevision=Date.now();
let connectionFailures=0;
let loadedResultRevision=null;
let videoLimits={min:300,max:3600};
const API_TIMEOUT_MS=15000, UPLOAD_TIMEOUT_MS=120000;
const replaceableJobStates=new Set(['interrupted','cancelled','failed']);
function savedJob(value){try{if(value===undefined)return localStorage.getItem('lectureflow-job');if(value)localStorage.setItem('lectureflow-job',value);else localStorage.removeItem('lectureflow-job');}catch{}return null;}
const requestedTime=Number(new URLSearchParams(location.search).get('t'));
if(Number.isFinite(requestedTime)&&requestedTime>0)$('#video').addEventListener('loadedmetadata',()=>{$('#video').currentTime=requestedTime;},{once:true});
const stageNames = {queued:'Бейне жүктелді · кезекте',validation:'Бейне тексерілуде',audio:'Дыбыс бөлінуде',transcription:'Сөйлеу танылуда',cleaning:'Мәтін өңделуде · түзетулер тексерілуде',concepts:'Негізгі ұғымдар дереккөзбен салыстырылуда',quality:'Слайд мазмұны мен тіл сапасы тексерілуде',analysis:'Мәтін талдануда',pptx:'Презентация жасалуда',completed:'Дайын',failed:'Өңдеу тоқтады'};
Object.assign(stageNames,{reanalysis:'Күмәнді дыбыс қайта танылуда',education:'Қосымша түсіндірмелер тексерілуде'});
stageNames.study='Конспект пен жаттығулар дайындалуда';
stageNames.visual='stage.visual';
stageNames.notes='stage.notes';
const studyStep=document.createElement('li');studyStep.dataset.stage='study';studyStep.dataset.i18n='stage.study.short';studyStep.textContent=t('stage.study.short');$('#stages').append(studyStep);
for(const [id,label,before] of [['reanalysis','Қайта тану','cleaning'],['education','Түсіндірме','quality'],['notes','stage.notes','quality']]){
  const step=document.createElement('li');step.dataset.stage=id;step.textContent=t(label);step.dataset.i18n=label;
  $(`#stages [data-stage="${before}"]`).before(step);
}
async function api(url, options={}) {
  const controller=new AbortController();
  const uploading=options.body instanceof FormData;
  const longOperation=options.method==='PUT'&&url.endsWith('/slides');
  const timeout=setTimeout(()=>controller.abort(),uploading||longOperation?UPLOAD_TIMEOUT_MS:API_TIMEOUT_MS);
  try{
  const response = await fetch(url, {...options,signal:controller.signal});
  if (!response.ok) {
    let message = `HTTP ${response.status}`;
    try { const body = await response.json(); message = typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail); } catch {}
    const error=new Error(message);error.status=response.status;throw error;
  }
  return await response.json();
  }catch(error){if(error.name==='AbortError'){const timed=new Error(uploading?t('Бейнені жүктеу уақыты аяқталды. Қосылымды тексеріп, қайта жүктеңіз.'):t('Күй сұрауына жауап келмеді. Байланыс автоматты түрде қайта тексеріледі.'));timed.timeout=true;throw timed;}throw error;}
  finally{clearTimeout(timeout);}
}
function showError(error,{connection=false,upload=false}={}) {
  const detail=error.message||String(error);
  if(upload){
    $('#error-title').textContent=t('Бейне жүктелмеді');
    $('#error-text').textContent=error.timeout?t('upload.unconfirmed'):
      error.status===403?t('upload.origin'):error.status===413?t('upload.size'):
      error.status===503?t('upload.unavailable'):!error.status?t('upload.unconfirmed'):t('upload.rejected');
    $('#error-detail').textContent=detail;
    $('#error-details').hidden=!detail;
    for(const id of ['retry-job','refresh-job','view-text-error'])$('#'+id).hidden=true;
    $('#error').hidden=false;
    return;
  }
  let message=detail;
  if(!connection&&currentJob?.error_code==='language_quality')message=t('language.review.message');
  else if(!connection&&currentJob?.error_code==='artifact_review')message=t('Презентация мазмұны тексеруден өтпеді. Дереккөзсіз тезистер мен қайталанулар бар; бастапқы мәтін сақталған.');
  else if(!connection&&currentJob?.error_code==='slide_structure')message=t('error.structure.message');
  else if(!connection&&currentJob?.status==='needs_review')message=t('Мәтіндегі түсініксіз тұстарды бейнемен салыстырып түзетіңіз. Содан кейін слайдтарды қайта жасаңыз.');
  else if(!connection&&detail.includes('data/app.log'))message=t('Өңдеу тоқтады. Сақталған мәтінді ашуға немесе өңдеуді қайта көруге болады.');
  else if(connection&&!error.timeout)message=t('Сервермен байланыс үзілді. Тапсырманың күйі автоматты түрде қайта тексеріледі.');
  $('#error-title').textContent=connection?t('Байланыс үзілді'):currentJob?.error_code==='artifact_review'?t('Презентацияны тексеру қажет'):currentJob?.status==='needs_review'?t('Мәтінді тексеру қажет'):t('Өңдеу тоқтады');
  if(!connection&&currentJob?.error_code==='slide_structure')$('#error-title').textContent=t('error.structure.title');
  if(!connection&&currentJob?.error_code==='content_quality'){$('#error-title').textContent=t('error.facts.title');message=t('error.facts.message');}
  if(!connection&&currentJob?.error_code==='notes_quality'){$('#error-title').textContent=t('error.notes.title');message=t('error.notes.message');}
  if(!connection&&['transcription','transcription_quality'].includes(currentJob?.error_code)){$('#error-title').textContent=t('error.transcript.title');message=t('error.transcript.message');}
  if(!connection&&['model_unavailable','model_timeout'].includes(currentJob?.error_code)){$('#error-title').textContent=t('error.ollama.title');message=t('error.ollama.message');}
  if(!connection&&currentJob?.error_code==='pptx'){$('#error-title').textContent=t('error.pptx.title');message=t('error.pptx.message');}
  if(!connection&&currentJob?.error_code==='language_quality')$('#error-title').textContent=t('language.review.title');
  $('#error-text').textContent=message;$('#error').hidden=false;
  $('#error-details').hidden=connection||!detail;$('#error-detail').textContent=detail;
  $('#retry-job').hidden=!jobId||!(['failed','interrupted','cancelled'].includes(currentJob?.status)||currentJob?.status==='needs_review'&&currentJob?.error_code==='slide_structure')||currentJob?.retryable===false;
  $('#refresh-job').hidden=!jobId||!connection;
  $('#view-text-error').hidden=!result?.transcript;
}
function clearError() { $('#error').hidden = true; }
function syncAdditionalMenu(){const menu=$('.additional-results');if(menu)menu.hidden=![...menu.querySelectorAll('button')].some(button=>!button.hidden);}
function showEditorNotice(message){
  const target=$('#editor-status');
  if(target){target.textContent=message;target.hidden=false;target.dataset.state='unsaved';}
}
function syncEditorState(){
  const target=$('#editor-status');if(!target)return;
  target.hidden=!result?.deck||busy||!slidesDirty;
  target.textContent=t(slidesDirty?'editor.unsaved':'editor.saved');
  target.dataset.state=slidesDirty?'unsaved':'saved';
  const image=$('.pptx-preview');if(image)image.dataset.stale=String(slidesDirty);
  const badge=$('.preview-status');if(badge){badge.hidden=!slidesDirty;badge.textContent=t('editor.preview.saved');}
  for(const kind of ['pptx','pdf'])if($(`#${kind}`))$(`#${kind}`).setAttribute('aria-disabled',String(slidesDirty||transcriptDirty));
}
window.addEventListener('lectureflow:state',syncEditorState);
function jsonOptions(method, data) { return {method, headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)}; }
function timestamp(seconds) { return `${Math.floor(seconds/60).toString().padStart(2,'0')}:${Math.floor(seconds%60).toString().padStart(2,'0')}`; }
function seek(seconds) { $('#video').currentTime=seconds; $('#video').scrollIntoView({behavior:'smooth',block:'center'}); }
function button(text, action) { const el=document.createElement('button'); el.type='button'; el.textContent=text; el.onclick=action; return el; }
const stopJob=button(t('job.stop'),async()=>{
  if(!jobId)return;stopJob.disabled=true;stopJob.textContent=t('job.stopping');
  try{await api(`/api/jobs/${jobId}/cancel`,{method:'POST'});await poll();}
  catch(error){if(error.status===409){await poll();return;}stopJob.disabled=false;showError(error,{connection:true});}
});
stopJob.id='stop-job';stopJob.className='button secondary compact stop-job';stopJob.hidden=true;
$('#progress-panel .progress-heading').append(stopJob);
function setBusy(value) {
  document.documentElement.dataset.processing=String(!!value);
  busy=value;const total=result?.deck?.slides.length||0;
  [...document.querySelectorAll('.slide-toolbar button')].forEach((el,i)=>{
    const selected=result?.deck?.slides[currentSlide];
    el.disabled=value||(i===0?currentSlide<=1:i===1?currentSlide===0||currentSlide>=total-1:i===2?currentSlide===0||total<=2:currentSlide===0||selected?.layout==='references'||selected?.recap);
  });
  document.querySelectorAll('input[name=mode]').forEach(el=>el.disabled=value||!!jobId);
  document.querySelectorAll('.slide select').forEach(el=>el.disabled=value);
  for(const id of ['start','save-transcript','save-slides','regenerate','file','speech-language','presentation-language','template','retry-job','refresh-job']) $(`#${id}`).disabled=value;
  document.querySelectorAll('#transcript textarea').forEach(el=>el.readOnly=value||rawView);
  document.querySelectorAll('.slide input,.slide textarea').forEach(el=>el.readOnly=value);
  if(value&&result)$('#transcript-caption').textContent=t('Мәтін өңделіп жатыр. Өңдеу аяқталған соң түзетуге болады.');
  if(jobId)for(const id of ['start','file','speech-language','presentation-language','template'])$('#'+id).disabled=true;
  $('#file').disabled=value||!!jobId&&!replaceableJobStates.has(currentJob?.status);
  $('#verification-mode').disabled=value||!!jobId;
  $('#start').textContent=value?t('Өңделуде…'):jobId?t('Бейне қосылды'):t('Презентация жасау ↗');
  window.dispatchEvent(new CustomEvent('lectureflow:state'));
}
function stopProgress(state='offline'){$('#progress-panel').dataset.state=state;$('#progress-panel').setAttribute('aria-busy','false');clearInterval(elapsedTimer);elapsedTimer=null;}
function renderProgress(job){
  $('#verification-mode').value=job.verification_mode||'full';
  $('#job-mode').textContent=t('verification.label')+': '+t(job.verification_mode==='quick_draft'?'verification.quick':job.verification_mode==='automatic'?'verification.automatic':'verification.full');
  $('#verification-mode').disabled=!!jobId;
  $('#copy-project-link').hidden=!jobId;
  if(job.name){$('#file-label').removeAttribute('data-i18n');$('#file-label').textContent=job.name;}
  if(job.duration){$('#upload-caption').removeAttribute('data-i18n');$('#upload-caption').textContent=timestamp(job.duration);}
  for(const [field,id] of [['speech_language','speech-language'],['presentation_language','presentation-language'],['template','template']])if(job[field])$('#'+id).value=job[field];
  if(job.mode)document.querySelectorAll('input[name=mode]').forEach(el=>el.checked=el.value===job.mode);
  const active=['queued','running','cancelling'].includes(job.status);
  if(jobId){
    const url=new URL(location.href);url.pathname=active?'/processing':'/workspace';url.searchParams.set('job',jobId);
    history.replaceState(null,'',url.pathname+url.search+url.hash);
  }
  document.documentElement.dataset.view=active?'processing':'workspace';
  const details=$('.pipeline-details');if(active&&details)details.open=true;
  stopProgress(active?'running':job.status);$('#progress-panel').hidden=false;$('#new-video').hidden=false;
  $('#progress-panel').setAttribute('aria-busy',String(active));
  $('#status').textContent=job.status==='needs_review'?(job.error_code==='artifact_review'?t('Презентацияны тексеру қажет'):t('Мәтінді тексеру қажет')):job.status==='failed'?t('Өңдеу тоқтады'):t(stageNames[job.stage]||'')||t('Өңдеу барысы');
  if(job.status==='needs_review'&&job.error_code==='slide_structure')$('#status').textContent=t('error.structure.title');
  if(job.status==='needs_review'&&job.error_code==='content_quality')$('#status').textContent=t('error.facts.title');
  if(job.status==='draft')$('#status').textContent=t('status.draft');
  if(active)$('#status').textContent=t(stageNames[job.stage]||'Өңдеу барысы');
  document.title=$('#status').textContent+' — LectureFlow AI';
  if(job.status==='cancelling')$('#status').textContent=t('job.stopping');
  if(job.status==='cancelled')$('#status').textContent=t('job.cancelled');
  if(job.status==='interrupted')$('#status').textContent=t('job.interrupted');
  if(job.status==='queued'&&job.blocking_job_id)$('#status').textContent=t('job.queue.wait',{position:job.queue_position||1});
  stopJob.hidden=!active;stopJob.disabled=job.status==='cancelling';stopJob.textContent=t(job.status==='cancelling'?'job.stopping':'job.stop');
  $('#device').textContent=`Whisper ${job.recognition?.model||job.asr_model||''} · ${job.device==='cpu'?t('CPU · өңдеу көбірек уақыт алуы мүмкін'):job.device||''}`;
  $('#warning').hidden=!job.warning||!active;$('#warning').textContent=job.warning||'';
  if(active&&job.performance?.over_target){$('#warning').hidden=false;$('#warning').textContent=[job.warning,t('job.over_target',{stage:t(stageNames[job.stage]||job.stage)})].filter(Boolean).join(' ');}
  const elements=[...document.querySelectorAll('#stages li')];const at=elements.findIndex(el=>el.dataset.stage===(active?job.stage:job.failed_stage||job.stage));
  elements.forEach((el,i)=>{el.classList.toggle('active',active&&i===at);el.classList.toggle('done',job.status==='completed'||at>=0&&i<at);});
  const phases={queued:0,validation:0,audio:0,transcription:1,reanalysis:1,cleaning:1,concepts:2,education:2,notes:2,quality:3,study:3,pptx:4,completed:5};
  const phase=phases[active?job.stage:job.failed_stage||job.stage]??0;
  const draftDone=job.status==='draft'&&result?.draft_presentation?.status==='draft_needs_review';
  document.querySelectorAll('#workflow li').forEach((el,i)=>{el.classList.toggle('done',i<phase||job.status==='completed'||draftDone);el.classList.toggle('active',active&&i===phase);});
  $('#stage-count').textContent=job.status==='completed'?'✓':active&&at>=0?`${at+1} / ${elements.length}`:'';
  const paint=()=>{const start=job.started_at||job.created;const end=active?Date.now()/1000:job.finished_at;$('#elapsed').textContent=start&&end?`${t('Өткен уақыт')} · ${timestamp(Math.max(0,end-start))}`:'';};
  paint();if(active)elapsedTimer=setInterval(paint,1000);
}
async function checkHealth() {
  try {
    const h=await api('/api/health');
    videoLimits={min:h.min_duration_seconds??300,max:h.max_duration_seconds};
    $('#limits').textContent=`MP4, MOV, WEBM · ${h.max_upload_mb} MB · ${t('video.range',{min:videoLimits.min/60,max:videoLimits.max/60})}`;
    const missing=[];
    if(!h.ffmpeg || !h.ffprobe) missing.push(t('FFmpeg/ffprobe жоқ'));
    if(h.slide_renderer_ready===false)missing.push(t('Слайдтарды тексеру құралы дайын емес'));
    if(!h.asr.model_ready) missing.push(`Whisper ${h.asr.model} моделі жоқ`);
    if(h.asr.kazakh_model&&!h.asr.kazakh_model_ready) missing.push(`${h.asr.kazakh_model} қазақша моделі жоқ`);
    if(!h.ollama.available) missing.push(t('Ollama қолжетімсіз'));
    else if(!h.ollama.model_ready) missing.push(`${h.ollama.model} моделі жоқ`);
    if(h.ollama.available&&h.ollama.verification_model_ready===false) missing.push(`${h.ollama.verification_model} тексеру моделі жоқ`);
    $('#health').textContent=missing.length ? t('Дайындау қажет: ')+missing.join(' · ') : `Whisper ${h.asr.model} · ${h.ollama.model}`;
    $('#connection').textContent=missing.length?t('Дайындау қажет'):t('Жергілікті өңдеу');$('#connection').dataset.state=missing.length?'offline':'ready';
  } catch(error) { $('#health').textContent=error.message;$('#connection').textContent=t('Сервер қолжетімсіз');$('#connection').dataset.state='offline'; }
}
function selectFile(file) {
  if(!file || busy) return;
  if(jobId) {
    if(!replaceableJobStates.has(currentJob?.status)) {
      showError(new Error(t('Алдымен «Жаңа бейне жүктеу» түймесін басыңыз.')));
      return;
    }
    if((transcriptDirty||slidesDirty)&&!confirm(t('Сақталмаған түзетулер жоғалады. Жалғастыру керек пе?'))){$('#file').value='';return;}
    pollEpoch++;clearTimeout(timer);savedJob(null);
    jobId=null;currentJob=null;result=null;renderedJob=null;loadedResultRevision=null;
    partialShown=false;transcriptDirty=false;slidesDirty=false;rawView=false;draftSlide=0;
    const url=new URL(location.href);
    url.pathname='/workspace';url.searchParams.delete('job');url.searchParams.delete('t');url.searchParams.set('new','1');
    history.replaceState(null,'',url.pathname+url.search+url.hash);
    $('#copy-project-link').hidden=true;$('#new-video').hidden=true;stopJob.hidden=true;
    $('#tab-concepts').hidden=true;$('#tab-quiz').hidden=true;syncAdditionalMenu();
    activeResultTab='transcript-pane';setBusy(false);syncResultTabs();
    $('#verification-mode').value='automatic';
  }
  if($('#file').files[0]!==file){const data=new DataTransfer();data.items.add(file);$('#file').files=data.files;}
  clearError();stopProgress('idle');$('#progress-panel').hidden=true;$('#file-metadata').hidden=true;
  $('#file-label').removeAttribute('data-i18n');$('#upload-caption').removeAttribute('data-i18n');$('#file-label').textContent=file.name;
  $('#upload-caption').textContent=`${(file.size/1024**2).toFixed(1)} MB · ${t('файл таңдалды')}`;
  if(blobUrl) URL.revokeObjectURL(blobUrl);
  blobUrl=URL.createObjectURL(file); $('#video').preload='auto';$('#video').src=blobUrl; $('#video').hidden=false;$('.video-preview').hidden=false;
  $('.video-preview').open=true;
}
$('#file').addEventListener('change',()=>selectFile($('#file').files[0]));
$('#drop').addEventListener('dragover',event=>{event.preventDefault();$('#drop').classList.add('drag');});
$('#drop').addEventListener('dragleave',()=>$('#drop').classList.remove('drag'));
$('#drop').addEventListener('drop',event=>{event.preventDefault();$('#drop').classList.remove('drag');selectFile(event.dataTransfer.files[0]);});
$('#upload-form').addEventListener('submit', async event=>{
  event.preventDefault(); clearError();
  if(jobId||busy) return;
  const file=$('#file').files[0]; if(!file) return;
  const duration=$('#video').duration;
  if(Number.isFinite(duration)&&(duration<videoLimits.min||duration>videoLimits.max)){
    const error=new Error(t('video.range',{min:videoLimits.min/60,max:videoLimits.max/60}));
    error.status=422;showError(error,{upload:true});$('#error-text').textContent=error.message;return;
  }
  const form=new FormData(); form.append('file',file); form.append('speech_language',$('#speech-language').value); form.append('presentation_language',$('#presentation-language').value);form.append('domain_hint',$('#asr-hint').value);
  if($('#verification-mode').value==='full'&&!confirm(t('verification.warning')))return;
  form.append('template',$('#template').value);form.append('mode',document.querySelector('input[name=mode]:checked')?.value||'academic');
  form.append('verification_mode',$('#verification-mode').value);
  setBusy(true);
  $('#progress-panel').hidden=false;$('#progress-panel').dataset.state='running';$('#progress-panel').setAttribute('aria-busy','true');$('#status').textContent=t('Бейне жүктелуде…');
  try {
    const job=await api('/api/jobs',{method:'POST',body:form});
    if(typeof job.job_id!=='string'||!job.job_id)throw new Error('Missing job_id');
    jobId=job.job_id;
  }catch(error){
    stopProgress('failed');$('#status').textContent=t('Бейне жүктелмеді');showError(error,{upload:true});setBusy(false);
    return;
  }
  savedJob(jobId);
  const url=new URL(location.href);url.pathname='/processing';url.searchParams.set('job',jobId);url.searchParams.delete('new');
  history.replaceState(null,'',url.pathname+url.search+url.hash);
  $('#status').textContent=t('upload.accepted');
  await poll();
});
async function poll() {
  clearTimeout(timer);
  const expectedJob=jobId,epoch=++pollEpoch;
  try {
    const job=await api(`/api/jobs/${jobId}`);
    if(epoch!==pollEpoch||expectedJob!==jobId)return;
    currentJob=job;
    connectionFailures=0;clearError();
    renderProgress(job);
    if(['queued','running','cancelling'].includes(job.status)) {
      setBusy(true);
      if((!result||job.result_revision&&job.result_revision!==loadedResultRevision)&&['reanalysis','cleaning','concepts','education','notes','quality','pptx','study'].includes(job.stage)){
        try{
          const partial=await api(`/api/jobs/${jobId}/result`);
          if(epoch!==pollEpoch||expectedJob!==jobId)return;
          result=partial;loadedResultRevision=job.result_revision;partialShown=true;rawView=!partial.cleaning_complete;renderResult();
        }catch(error){if(error.status!==409)throw error;}
      }
      timer=setTimeout(poll,1800);return;
    }
    setBusy(false);
    if(partialShown){rawView=false;renderedJob=null;partialShown=false;}
    if(['failed','needs_review','interrupted','cancelled'].includes(job.status)) showError(new Error(job.error||$('#status').textContent));
    try {const value=await api(`/api/jobs/${jobId}/result`);if(epoch!==pollEpoch||expectedJob!==jobId)return;result=value;renderResult();$('#view-text-error').hidden=!result.transcript;} catch(error) {if(error.status!==409)throw error;}
  } catch(error) {
    if(epoch!==pollEpoch||expectedJob!==jobId)return;
    stopProgress('offline');
    if(error.status===404){savedJob(null);jobId=null;currentJob=null;setBusy(false);$('#status').textContent=t('Тапсырма табылмады. Бейнені қайта таңдаңыз.');}
    else {
      // A failed GET says nothing about the worker. Keep editors locked until
      // the server confirms a terminal status and reconnect without a POST.
      setBusy(true);$('#refresh-job').disabled=false;
      $('#status').textContent=t('Байланыс тексерілуде · фондық тапсырманың күйі қайта сұралады');
      timer=setTimeout(poll,Math.min(15000,1800*2**Math.min(connectionFailures++,3)));
    }
    showError(error,{connection:!!jobId});
  }
}
function renderDraftPlaces(mode){
  // Draft mode: "Draft: N places not verified" with a link to the list.
  const places=mode?.enabled?mode.unverified_places||[]:[];
  const count=$('#draft-count'),link=$('#draft-places-link'),list=$('#draft-places');
  if(!count||!link||!list)return;
  count.hidden=link.hidden=!places.length;list.replaceChildren();
  const message=$('#draft-box [data-i18n="draft.message"]');if(message)message.textContent=t(mode?.enabled?'draft.gate.message':'draft.message');
  if(!places.length){list.hidden=true;return;}
  count.textContent=t('draft.count',{count:places.length});
  for(const place of places){
    const time=(place.source_timestamps||[]).map(s=>`${String(Math.floor(s/60)).padStart(2,'0')}:${String(Math.floor(s%60)).padStart(2,'0')}`).join(', ');
    const item=document.createElement('li');item.textContent=`${time} · ${place.quote||''}`;list.append(item);
  }
  const toggle=event=>{event.preventDefault();list.hidden=!list.hidden;};
  count.onclick=toggle;link.onclick=toggle;
}
let draftSlide=0;
function renderExportStatus() {
  const status=$('#export-status');
  const presentation=result?.draft_presentation||result;
  const count=presentation?.render_report?.page_map?.length||presentation?.deck?.slides?.length;
  status.hidden=busy||!(result?.exports?.pptx||result?.exports?.pdf)||!result?.verification;
  status.textContent=[result?.verification,count?`${count} ${t('слайд')}`:null].filter(Boolean).join(' · ');
}
function renderDraftPreview(draft) {
  const report=draft?.render_report, deck=draft?.deck?.slides||[];
  const slides=report?.page_map?.map(page=>deck[page.slide_index])||deck;
  const available=report?.status==='passed'&&slides.length>0;
  const root=$('#draft-preview');root.hidden=!available;
  if(!available)return;
  const thumbnails=$('#draft-thumbnails');
  const revision=report.pdf_sha256 || draft.files?.pdf?.sha256;
  const version=revision?(`?v=${revision}`):'';
  const key=JSON.stringify([jobId,revision,slides.map(slide=>slide.title)]);
  if(thumbnails.dataset.key!==key){
    thumbnails.dataset.key=key;
    thumbnails.replaceChildren(...slides.map((slide,index)=>{
      const thumbnail=button(String(index+1),()=>{draftSlide=index;renderDraftPreview(draft);});
      thumbnail.setAttribute('aria-label',slide.title);
      const image=document.createElement('img');
      image.loading='lazy';image.alt='';image.src=`/api/jobs/${jobId}/draft-preview/${index}.png${version}`;
      thumbnail.prepend(image);
      return thumbnail;
    }));
  }
  draftSlide=Math.max(0,Math.min(draftSlide,slides.length-1));
  [...thumbnails.children].forEach((button,index)=>button.setAttribute('aria-current',String(index===draftSlide)));
  $('#draft-slide-count').textContent=t('draft.slide',{current:draftSlide+1,total:slides.length});
  $('#draft-slide-image').src=`/api/jobs/${jobId}/draft-preview/${draftSlide}.png${version}`;
  $('#draft-slide-image').alt=slides[draftSlide].title;
  $('#draft-previous').disabled=draftSlide===0;$('#draft-next').disabled=draftSlide===slides.length-1;
}
$('#draft-previous').onclick=()=>{draftSlide--;renderDraftPreview(result?.draft_presentation);};
$('#draft-next').onclick=()=>{draftSlide++;renderDraftPreview(result?.draft_presentation);};
function renderResult() {
  if(!result.cleaning_complete&&!result.edited&&result.raw_transcript)result.transcript=structuredClone(result.raw_transcript);
  $('#video').hidden=false;
  $('.video-preview').hidden=false;
  if(!blobUrl&&$('#video').getAttribute('src')!==`/api/jobs/${jobId}/media`) $('#video').src=`/api/jobs/${jobId}/media`;
  for(const kind of ['txt','srt','pptx','pdf']) $(`#${kind}`).href=`/api/jobs/${jobId}/download/${kind}`;
  $('#raw-download').href=`/api/jobs/${jobId}/download/raw`;
  const approved=!result.notes_error&&result.notes?.notes_quality!=='needs_review'&&!result.current_quality_issues?.length&&result.quality?.status==='passed'&&(result.quality?.manual_edits===true||result.quality?.content_engine==='atomic-v1'&&result.quality?.language_report?.status==='passed');
  $('#summary').hidden=!result.deck||!approved;
  const draft=result.draft_presentation,draftReady=!busy&&!approved&&draft?.status==='draft_needs_review';
  const pending=!!result.verification_pending?.length;
  $('#verification-pending').hidden=!pending||draftReady;
  $('#verify-draft').hidden=!draftReady||!pending||currentJob?.status!=='draft';
  $('#draft-box').hidden=!draftReady;
  $('#draft-pptx').hidden=!draftReady||!(result.exports?.pptx ?? draft?.files?.pptx);
  $('#draft-pptx').href=`/api/jobs/${jobId}/draft/pptx`;$('#draft-pdf').href=`/api/jobs/${jobId}/draft/pdf`;
  $('#draft-pdf').hidden=!draftReady||!(result.exports?.pdf ?? draft?.files?.pdf);
  renderDraftPreview(draftReady&&result.exports?.pdf!==false?draft:null);
  if(draftReady)document.querySelectorAll('#workflow li').forEach(el=>{el.classList.toggle('done',!pending||el.dataset.step!=='quality');el.classList.remove('active');});
  renderDraftPlaces(draftReady?result.draft_mode:null);
  if(draftReady&&pending)$('#draft-box [data-i18n="draft.message"]').textContent=t('verification.pending');
  $('#stale').hidden=!result.slides_stale;
  $('#pptx').hidden=busy||result.slides_stale||!approved||result.exports?.pptx===false;
  $('#pdf').hidden=busy||result.slides_stale||!approved||!(result.exports?.pdf ?? (result.render_report?.status==='passed'&&result.render_report?.pdf_sha256&&result.render_report?.pptx_sha256));
  const issues=[result.exports?.pptx_issue,result.exports?.pdf_issue].filter(Boolean);
  $('#export-issues').textContent=issues.join(' ');
  $('#export-issues').hidden=busy||!issues.length;
  renderExportStatus();
  $('#regenerate').disabled=busy;
  const quality=$('#quality-message');quality.hidden=draftReady||!!result.deck&&approved;quality.replaceChildren();
  if(!result.deck||!approved){const p=document.createElement('p');p.textContent=draftReady?t('draft.preview.ready'):busy?t('Мәтін өңделіп жатыр. Слайдтар дайын болғанда осында пайда болады.'):result.deck&&result.quality?.status==='passed'?t('Бұрынғы презентация жаңа тіл тексеруінен өтпеген. Слайдтарды қайта жасаңыз.'):result.deck?t('Презентация сапа тексеруінен өтпеді. Себебін өңдеу хабарламасынан қараңыз.'):t('Презентация әлі жасалған жоқ. Алдымен сақталған мәтінді тексеріңіз.');quality.append(p);if(!draftReady)quality.append(button(t('Мәтінді ашу'),()=>selectTab('transcript-pane')));}
  if(result.current_quality_issues?.length){quality.replaceChildren();const message=document.createElement('p');message.textContent=t('quality.current.review');quality.append(message);$('#status').textContent=t('Презентацияны тексеру қажет');}
  if(result.deck&&approved) {
    $('#lecture-title').textContent=result.deck.lecture_title;
    $('#keywords').textContent=result.deck.keywords.join(' · ');
    $('#model-info').textContent=`${result.deck.slides.length} ${t('слайд')} · ${result.deck.language} · Whisper ${result.transcript.model} (${result.transcript.device}) · ${result.quality?.generator_model||currentJob?.llm_model||'Qwen'} · ${result.quality?.manual_edits?t('Қолмен түзетілген слайдтар'):result.quality?.status==='passed'?t('Автоматты сапа тексеруі аяқталды'):t('Бұрынғы нәтиже: қайта тексеру қажет')}`;
    currentSlide=Math.min(currentSlide,result.deck.slides.length-1);renderSlide();
  }
  renderTranscript();
  renderConcepts();
  syncResultTabs();
  window.dispatchEvent(new CustomEvent('lectureflow:result'));
  if(renderedJob!==jobId){renderedJob=jobId;}
}
function captureSlide() {
  if(!result?.deck || !$('#slide-title')) return;
  const slide=result.deck.slides[currentSlide];
  slide.title=$('#slide-title').value;slide.summary=$('#slide-summary').value;slide.bullets=$('#slide-bullets').value.split('\n').filter(text=>text.trim());
  if(currentSlide===0&&slide.layout==='title')result.deck.lecture_title=slide.title;
  if($('#slide-layout'))slide.layout=$('#slide-layout').value;
}
function renderSlide() {
  $('#slide-nav').replaceChildren();
  result.deck.slides.forEach((slide,index)=>{
    const el=button(String(index+1).padStart(2,'0'),()=>{captureSlide();currentSlide=index;renderSlide();});
    el.classList.toggle('selected',index===currentSlide);el.setAttribute('aria-label',`Слайд ${index+1}: ${slide.title}`);$('#slide-nav').append(el);
  });
  const slide=result.deck.slides[currentSlide], root=$('#slide-editor');
  const actions=$('.editor-actions'),wasOpen=$('.presentation-editor')?.open||false;
  root.replaceChildren();
  const editor=document.createElement('details');editor.className='presentation-editor';editor.open=wasOpen;
  const editorLabel=document.createElement('summary');editorLabel.textContent=t('presentation.edit');editor.append(editorLabel);
  const toolbar=document.createElement('div');toolbar.className='slide-toolbar';
  const move=(direction)=>{captureSlide();const to=currentSlide+direction;[result.deck.slides[currentSlide],result.deck.slides[to]]=[result.deck.slides[to],result.deck.slides[currentSlide]];currentSlide=to;slidesDirty=true;renderSlide();window.dispatchEvent(new CustomEvent('lectureflow:state'));};
  const up=button(t('slide.up'),()=>move(-1));up.disabled=busy||currentSlide<=1;
  const down=button(t('slide.down'),()=>move(1));down.disabled=busy||currentSlide===0||currentSlide===result.deck.slides.length-1;
  const remove=button(t('slide.delete'),()=>{if(!confirm(t('slide.delete.confirm')))return;captureSlide();result.deck.slides.splice(currentSlide,1);currentSlide=Math.min(currentSlide,result.deck.slides.length-1);slidesDirty=true;renderSlide();window.dispatchEvent(new CustomEvent('lectureflow:state'));});
  remove.className='danger';remove.disabled=busy||currentSlide===0||result.deck.slides.length<=2;
  const regenerate=button(t('slide.regenerate'),async()=>{if(slidesDirty||transcriptDirty){showEditorNotice(t('save.before.navigate'));return;}clearError();setBusy(true);try{await api(`/api/jobs/${jobId}/slides/${currentSlide}/regenerate`,{method:'POST'});renderedJob=null;previewRevision++;result=null;await poll();}catch(error){setBusy(false);showError(error);}});regenerate.disabled=busy||currentSlide===0||slide.layout==='references'||slide.recap;regenerate.title=t('slide.regenerate.help');toolbar.append(up,down,remove,regenerate);root.append(toolbar);
  if(result.render_report?.status==='passed'&&result.exports?.pdf!==false){
    const report=result.render_report;
    const pages=report.page_map ? report.page_map.flatMap((page,index)=>page.slide_index===currentSlide?[index]:[]) : [currentSlide];
    for(const index of pages){
      const preview=document.createElement('img');preview.className='pptx-preview';preview.alt=t('Сақталған PowerPoint слайдының көрінісі');
      preview.src=`/api/jobs/${jobId}/preview/${index}.png?v=${report.pdf_sha256||previewRevision}`;
      preview.onerror=()=>preview.remove();root.append(preview);
    }
    const badge=document.createElement('p');badge.className='preview-status';badge.hidden=!slidesDirty;badge.textContent=t('editor.preview.saved');root.append(badge);
  }
  const card=document.createElement('div'); card.className='slide';
  const themeLabel=document.createElement('label');themeLabel.textContent=t('Дизайн үлгісі');
  const themeSelect=document.createElement('select');themeSelect.id='deck-theme';themeSelect.setAttribute('aria-label',t('Дизайн үлгісі'));
  for(const [value,label] of Object.entries({academic:'Modern Academic',scientific:'Scientific Minimal',premium:'Premium Editorial',dark:'Dark Research',mathematical:'Mathematical Lecture',technology:'Technology & AI',swiss:'Swiss Typography',university:'University Classic'})){
    const option=document.createElement('option');option.value=value;option.textContent=label;themeSelect.append(option);
  }
  themeSelect.value=result.deck.theme||'academic';themeSelect.disabled=busy;
  themeSelect.onchange=()=>{result.deck.theme=themeSelect.value;slidesDirty=true;clearError();window.dispatchEvent(new CustomEvent('lectureflow:state'));};
  themeLabel.append(themeSelect);card.append(themeLabel);
  const origin=document.createElement('p');origin.className='origin-label';origin.textContent=slide.origin==='supplement'?t('Қосымша түсіндірме'):t('Дәрістен алынған ақпарат');card.append(origin);
  const layout=document.createElement('select');layout.id='slide-layout';layout.setAttribute('aria-label',t('Слайд макеті'));
  for(const [value,label] of Object.entries({auto:t('Авто'),title:t('Титул'),definition:t('Анықтама'),explanation:t('Түсіндірме'),formula:t('Формула'),example:t('Мысал'),comparison:t('Салыстыру'),process:t('Кезеңдер'),takeaways:t('Негізгі ойлар'),conclusion:t('Қорытынды'),references:t('Дереккөз')})){
    const option=document.createElement('option');option.value=value;option.textContent=label;layout.append(option);
  }
  layout.value=slide.layout||'auto';layout.disabled=busy;layout.onchange=()=>{slidesDirty=true;window.dispatchEvent(new CustomEvent('lectureflow:state'));};card.append(layout);
  const title=document.createElement('input');title.id='slide-title';title.value=slide.title;title.maxLength=100;title.setAttribute('aria-label',t('Слайд тақырыбы'));
  const summary=document.createElement('textarea');summary.id='slide-summary';summary.className='slide-summary';summary.value=slide.summary;summary.maxLength=180;summary.setAttribute('aria-label',t('Қысқаша мазмұны'));
  const bullets=document.createElement('textarea');bullets.id='slide-bullets';bullets.className='slide-bullets';bullets.value=slide.bullets.join('\n');bullets.setAttribute('aria-label',t('Әр жолға бір тезис'));
  card.append(title,summary);
  card.append(bullets);
  if(slide.teaching){
    const detail=document.createElement('details');detail.className='claim-proof';
    const heading=document.createElement('summary');heading.textContent=t('Қосымша түсіндірме')+' · '+slide.teaching.title;detail.append(heading);
    for(const text of slide.teaching.bullets){const p=document.createElement('p');p.textContent=text;detail.append(p);}
    for(const url of slide.teaching.citations){const a=document.createElement('a');a.textContent=url;a.href=url;a.target='_blank';a.rel='noopener noreferrer';detail.append(a);}
    card.append(detail);
  }
  const registry=result.verified_content?.claims||[];
  if(slide.claim_ids?.length&&registry.length){
    const proof=document.createElement('details');proof.className='claim-proof';const label=document.createElement('summary');
    label.textContent=t('Тезистердің дереккөздері');proof.append(label);
    for(const id of slide.claim_ids){
      const claim=registry.find(c=>c.id===id);if(!claim)continue;
      const paragraph=document.createElement('p');paragraph.textContent=claim.text;proof.append(paragraph);
      for(const occurrence of registry.filter(c=>c.id===id||c.duplicate_of===id)){
        for(let i=0;i<occurrence.source_timestamps.length;i++){
          proof.append(button(timestamp(occurrence.source_timestamps[i]),()=>seek(occurrence.source_timestamps[i])));
          const quote=document.createElement('blockquote');quote.textContent=occurrence.source_quotes[i];proof.append(quote);
        }
      }
    }
    card.append(proof);
  }
  const sources=document.createElement('div');sources.className='sources';sources.append(document.createTextNode(t('Дереккөз: ')));
  slide.source_timestamps.forEach(t=>sources.append(button(timestamp(t),()=>seek(t))));
  for(const url of slide.citations||[]){const link=document.createElement('a');link.href=url;link.textContent=t('Дереккөз');link.target='_blank';link.rel='noopener noreferrer';sources.append(link);}
  if(slide.formula){const formula=document.createElement('p');formula.className='math-formula';formula.textContent=slide.formula;card.append(formula);}
  card.append(sources);editor.append(toolbar,card);if(actions)editor.append(actions);root.append(editor);
  for(const el of [title,summary,bullets]) el.addEventListener('input',()=>{slidesDirty=true;window.dispatchEvent(new CustomEvent('lectureflow:state'));});
  syncEditorState();
}
function renderTranscript() {
  $('#transcript').replaceChildren();
  const selected=rawView?(result.raw_transcript||result.transcript):result.transcript;
  $('#show-clean').setAttribute('aria-pressed',String(!rawView));$('#show-raw').setAttribute('aria-pressed',String(rawView));
  $('#transcript-caption').textContent=busy?t('Сөйлеу танылды. Мәтін өңделіп жатыр; бастапқы нұсқаны қазір оқуға болады.'):rawView?t('Бастапқы ASR нұсқасы өзгертілмейді. Түзету үшін түзетілген мәтінге ауысыңыз.'):!result.cleaning_complete&&!result.edited?t('Автоматты редактура аяқталмады. Бастапқы ASR көрсетілген; мәтінді бейнемен салыстырып түзетіңіз.'):t('Түзетілген нұсқа. [анықталмады] белгісі бар бөліктерді бейнемен салыстырып түзетіңіз.');
  selected.segments.forEach((segment,index)=>{
    const row=document.createElement('div');row.className='segment';row.dataset.index=index;
    const time=button(timestamp(segment.start),()=>seek(segment.start));time.className='timestamp';
    const text=document.createElement('textarea');text.value=segment.text;text.readOnly=rawView||busy;text.maxLength=4000;text.setAttribute('aria-label',`Мәтін ${timestamp(segment.start)}`);
    if(segment.needs_review){row.classList.add('needs-review');text.title=segment.review_reason||t('Тексеру қажет');}
    text.addEventListener('input',()=>{const s=result.transcript.segments[index];s.text=text.value;s.needs_review=text.value.includes('[анықталмады]');s.review_reason=s.needs_review?t('Тексеру қажет'):'';transcriptDirty=true;});
    row.append(time,text);$('#transcript').append(row);
    if(segment.needs_review&&(result.audio_review_indices||[]).includes(index)){
      const audio=document.createElement('audio');audio.controls=true;audio.preload='none';audio.className='segment-audio';
      audio.src=`/api/jobs/${jobId}/audio-review/${index}`;audio.setAttribute('aria-label',`Күмәнді фрагмент дыбысы ${timestamp(segment.start)}`);row.append(audio);
    }
  });
  $('#search').dispatchEvent(new Event('input'));
  void renderAsrReview();
}
async function renderAsrReview(){
  const host=$('#asr-review');if(!host||!jobId||busy){if(host)host.hidden=true;return;}
  const reviewedJob=jobId;
  let review;try{review=await api(`/api/jobs/${reviewedJob}/asr-review`);}catch{host.hidden=true;return;}
  if(jobId!==reviewedJob)return;
  if(!review.segments?.length){host.hidden=true;return;}
  const labels={
    kk:['Дыбысты тексеру','Бастапқы сөз','Күмәнді сөз','Бастапқыны растау','Түзету','Дыбыс түсініксіз','Сақтау'],
    ru:['Проверка аудио','Исходный текст','Неуверенное слово','Подтвердить исходный','Исправить','Аудио неразборчиво','Сохранить'],
    en:['Audio review','Original text','Uncertain word','Confirm original','Correct','Audio unclear','Save']
  }[document.documentElement.lang]||['Audio review','Original text','Uncertain word','Confirm original','Correct','Audio unclear','Save'];
  host.replaceChildren();host.hidden=false;
  const heading=document.createElement('h3');heading.textContent=labels[0];host.append(heading);
  for(const item of review.segments){
    const row=document.createElement('div');row.className='segment asr-review-row';
    const title=document.createElement('strong');title.textContent=`#${item.source_id} · ${timestamp(item.start)}–${timestamp(item.end)}`;
    const original=document.createElement('p');original.textContent=`${labels[1]}: ${item.text}`;
    const uncertain=document.createElement('p');uncertain.textContent=`${labels[2]}: ${item.uncertain_words.join(', ')||'—'}`;
    const audio=document.createElement('audio');audio.controls=true;audio.preload='none';audio.src=`/api/jobs/${jobId}/audio-review/${item.source_id}`;
    const alternatives=document.createElement('p');if(item.alternatives.length)alternatives.textContent=item.alternatives.join(' / ');
    const choice=document.createElement('select');choice.setAttribute('aria-label',labels[0]);
    for(const [value,label] of [['',labels[0]],['confirm_original',labels[3]],['correct',labels[4]],['unclear',labels[5]]]){
      const option=document.createElement('option');option.value=value;option.textContent=label;choice.append(option);
    }
    const correction=document.createElement('textarea');correction.value=item.text;correction.maxLength=4000;correction.hidden=true;correction.setAttribute('aria-label',labels[4]);
    const save=document.createElement('button');save.type='button';save.textContent=labels[6];save.disabled=!choice.value||busy;
    choice.onchange=()=>{correction.hidden=choice.value!=='correct';save.disabled=!choice.value;};
    save.onclick=async()=>{
      if(transcriptDirty){showEditorNotice(t('save.before.navigate'));return;}
      save.disabled=true;
      try{
        await api(`/api/jobs/${jobId}/asr-review/${item.source_id}`,{method:'POST',headers:{'Content-Type':'application/json'},
          body:JSON.stringify({decision:choice.value,original_sha256:review.original_sha256,
            current_sha256:item.current_sha256,text:correction.value})});
        result=await api(`/api/jobs/${jobId}/result`);renderTranscript();
      }catch(error){showError(error);save.disabled=false;}
    };
    row.append(title,original,uncertain,audio,alternatives,choice,correction,save);host.append(row);
  }
}
$('#copy-transcript').onclick=async()=>{
  const selected=rawView?(result?.raw_transcript||result?.transcript):result?.transcript;
  if(!selected)return;
  try{await navigator.clipboard.writeText(selected.segments.map(segment=>segment.text).join('\n\n'));$('#copy-status').textContent=t('transcript.copied');}
  catch(error){$('#copy-status').textContent=t('transcript.copy.failed');}
};
$('#search').addEventListener('input',()=>{const query=$('#search').value.toLocaleLowerCase();document.querySelectorAll('.segment').forEach(row=>row.hidden=!row.querySelector('textarea').value.toLocaleLowerCase().includes(query));});
let activeResultTab='transcript-pane';
function syncResultTabs(){
  const tabs=[...document.querySelectorAll('[data-tab]')];
  if(tabs.find(tab=>tab.dataset.tab===activeResultTab)?.hidden)activeResultTab='transcript-pane';
  const available=activeResultTab==='transcript-pane'?!!result?.transcript?.segments?.length:
    activeResultTab==='notes-pane'?(!$('#notes-download').hidden||!!result?.notes?.sections?.length&&!result.notes_stale&&!transcriptDirty):
    !!result;
  $('#empty-state').hidden=available;
  for(const tab of tabs){
    const selected=tab.dataset.tab===activeResultTab;
    tab.setAttribute('aria-selected',String(selected));
    tab.tabIndex=selected?0:-1;
    $('#'+tab.dataset.tab).hidden=!selected||!available;
  }
}
function selectTab(id){
  activeResultTab=id;
  syncResultTabs();
  window.dispatchEvent(new CustomEvent('lectureflow:tab'));
}
document.querySelectorAll('[data-tab]').forEach(el=>{
  el.onclick=()=>selectTab(el.dataset.tab);
  el.onkeydown=event=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;
    event.preventDefault();
    const tabs=[...document.querySelectorAll('[data-tab]')].filter(tab=>!tab.hidden&&(!tab.closest('details')||tab.closest('details').open));
    const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:(tabs.indexOf(el)+(event.key==='ArrowRight'?1:-1)+tabs.length)%tabs.length;
    selectTab(tabs[next].dataset.tab);
    tabs[next].focus();
  };
});
$('#show-clean').onclick=()=>{rawView=false;renderTranscript();};$('#show-raw').onclick=()=>{rawView=true;renderTranscript();};
function renderConcepts(){
  const root=$('#concepts');root.replaceChildren();const concepts=result.verified_content?.concepts||[];
  $('#tab-concepts').hidden=!concepts.length;
  syncAdditionalMenu();
  if(!concepts.length){root.textContent=t('Тексерілген ұғымдар әлі дайын емес.');return;}
  const heading=document.createElement('h3');heading.textContent=t('Дәрістен алынған ақпарат');root.append(heading);
  for(const item of concepts){
    const card=document.createElement('article');card.className='concept';
    const title=document.createElement('h3');title.textContent=item.name;
    const text=document.createElement('p');text.textContent=item.explanation;card.append(title,text);
    if(item.formula){const formula=document.createElement('p');formula.className='math-formula';formula.textContent=item.formula;card.append(formula);}
    if(item.example){const example=document.createElement('p');example.textContent=t('Мысал: ')+item.example;card.append(example);}
    const sources=document.createElement('div');sources.className='sources';item.source_timestamps.forEach(t=>sources.append(button(timestamp(t),()=>seek(t))));card.append(sources);root.append(card);
  }
  const additions=result.educational_content?.additions||[];
  if(additions.length){const title=document.createElement('h3');title.textContent=t('Қосымша түсіндірме');root.append(title);}
  for(const item of additions){
    const card=document.createElement('article');card.className='concept supplementary';
    const title=document.createElement('h3');title.textContent=item.topic;
    const text=document.createElement('p');text.textContent=item.text;card.append(title,text);
    if(item.formula){const formula=document.createElement('p');formula.className='math-formula';formula.textContent=item.formula;card.append(formula);}
    for(const matrix of [item.matrix,item.result_matrix])if(matrix?.length){
      const table=document.createElement('table');table.className='educational-matrix';
      for(const values of matrix){const row=table.insertRow();for(const value of values)row.insertCell().textContent=String(value);}card.append(table);
    }
    for(const citation of item.citations||[]){const link=document.createElement('a');link.href=citation.url;link.textContent=citation.title;link.target='_blank';link.rel='noopener noreferrer';card.append(link);}
    if(item.verification?.startsWith('SymPy')){const check=document.createElement('p');check.className='muted';check.textContent=t('Есептеу SymPy көмегімен тексерілді.');card.append(check);}
    root.append(card);
  }
}
async function saveTranscript() {
  await api(`/api/jobs/${jobId}/transcript`,jsonOptions('PUT',{segments:result.transcript.segments}));
  transcriptDirty=false;result.slides_stale=true;result.edited=true;result.cleaning_complete=true;$('#stale').hidden=false;$('#pptx').hidden=true;$('#pdf').hidden=true;
}
$('#save-transcript').onclick=async()=>{clearError();setBusy(true);try{await saveTranscript();$('#status').textContent=t('Мәтін сақталды. Презентацияны қайта жасаңыз.');}catch(error){showError(error);}finally{setBusy(false);renderTranscript();}};
$('#save-slides').onclick=async()=>{clearError();setBusy(true);captureSlide();try{const saved=await api(`/api/jobs/${jobId}/slides`,jsonOptions('PUT',result.deck));if(saved.deck){result.deck=saved.deck;currentSlide=Math.min(currentSlide,result.deck.slides.length-1);}if(saved.render_report)result.render_report=saved.render_report;if(saved.quality)result.quality=saved.quality;if(saved.exports)result.exports=saved.exports;if(saved.verification)result.verification=saved.verification;previewRevision++;slidesDirty=false;renderSlide();$('#status').textContent=t('Слайдтар мен PPTX сақталды.');}catch(error){showError(error);}finally{setBusy(false);renderExportStatus();}};
$('#regenerate').onclick=async()=>{
  clearError();
  if(slidesDirty&&!confirm(t('Слайдтарға енгізілген өзгерістер жаңа презентациямен ауыстырылады. Жалғастыру керек пе?')))return;
  setBusy(true);
  try{if(transcriptDirty)await saveTranscript();await api(`/api/jobs/${jobId}/regenerate`,{method:'POST'});slidesDirty=false;await poll();}catch(error){setBusy(false);showError(error);}
};
for(const kind of ['pptx','pdf'])$(`#${kind}`).onclick=event=>{if(slidesDirty||transcriptDirty){event.preventDefault();showEditorNotice(t('Алдымен өзгерістерді сақтаңыз. Мәтін өзгерсе, презентацияны қайта жасаңыз.'));}};
for(const kind of ['txt','srt']) $(`#${kind}`).onclick=event=>{if(transcriptDirty){event.preventDefault();showError(new Error(t('Алдымен мәтін түзетулерін сақтаңыз.')));}};
$('#retry-job').onclick=async()=>{clearError();setBusy(true);try{if(transcriptDirty)await saveTranscript();await api(`/api/jobs/${jobId}/retry`,{method:'POST'});await poll();}catch(error){setBusy(false);stopProgress('failed');if(error.status===409){await poll();return;}showError(error,{connection:!error.status});}};
$('#verify-draft').onclick=async()=>{
  if(!jobId||busy||currentJob?.status!=='draft')return;
  if(!confirm(t('verification.warning')))return;
  clearError();setBusy(true);$('#verify-draft').disabled=true;
  try{if(transcriptDirty)await saveTranscript();await api(`/api/jobs/${jobId}/retry?verification_mode=full`,{method:'POST'});await poll();}
  catch(error){setBusy(false);showError(error);}
  finally{$('#verify-draft').disabled=false;}
};
$('#refresh-job').onclick=async()=>{clearError();setBusy(true);await poll();};
$('#view-text-error').onclick=()=>{selectTab('transcript-pane');$('#results').scrollIntoView({behavior:'smooth',block:'start'});};
$('#new-video').onclick=()=>{if((transcriptDirty||slidesDirty)&&!confirm(t('Сақталмаған түзетулер жоғалады. Жалғастыру керек пе?')))return;pollEpoch++;clearTimeout(timer);stopProgress('idle');savedJob(null);transcriptDirty=false;slidesDirty=false;location.assign('/workspace?new=1');};
$('#copy-project-link').onclick=async()=>{if(!jobId)return;const url=new URL('/workspace?job='+encodeURIComponent(jobId),location.origin);try{await navigator.clipboard.writeText(url.href);$('#copy-project-link').textContent=t('project.copied');}catch(error){showError(error);}};
window.addEventListener('beforeunload',event=>{if(transcriptDirty||slidesDirty){event.preventDefault();event.returnValue='';}});
syncResultTabs();
checkHealth();
const saved=new URLSearchParams(location.search).get('job')||(new URLSearchParams(location.search).has('new')?null:savedJob());
if(saved&&/^[a-f0-9-]{36}$/.test(saved)){jobId=saved;savedJob(jobId);setBusy(true);poll();}
