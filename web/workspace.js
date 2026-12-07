'use strict';
const wt=(key)=>window.LF.t(key);
let projectEpoch=0,projectOffset=0,projectSearchTimer=null,projectsTimer=null,studyData=null,studyRequest=null,studyToken='',quizAnswers={},quizGrade=null;
const node=(tag,text,className)=>{const el=document.createElement(tag);if(text!==undefined)el.textContent=text;if(className)el.className=className;return el;};
function view(){
  const active=['projects','settings'].includes(location.hash.slice(1))?location.hash.slice(1):'analysis';
  document.querySelectorAll('.workspace-view').forEach(el=>el.hidden=el.id!==active+'-view');
  document.querySelectorAll('[data-view]').forEach(el=>{el.classList.toggle('active',el.dataset.view===active);if(el.dataset.view===active)el.setAttribute('aria-current','page');else el.removeAttribute('aria-current');});
  $('#view-title').dataset.i18n='nav.'+active;$('#view-title').textContent=wt('nav.'+active);
  clearInterval(projectsTimer);projectsTimer=null;
  if(active==='projects'){loadProjects();projectsTimer=setInterval(()=>loadProjects(true),15000);}
}
document.querySelector('.app-nav').addEventListener('click',event=>{
  if((transcriptDirty||slidesDirty)&&event.target.closest('a')){event.preventDefault();showEditorNotice(wt('save.before.navigate'));}
});
window.addEventListener('hashchange',view);
async function loadProjects(silent=false,append=false){
  const epoch=++projectEpoch,root=$('#projects-list');
  if(!append)projectOffset=0;
  if(!silent&&!append){root.replaceChildren(node('p',wt('projects.loading'),'study-placeholder'));}
  try{
    const params=new URLSearchParams({limit:'30',offset:String(projectOffset),search:$('#project-search').value,status:$('#project-filter').value});
    const data=await api('/api/jobs?'+params);
    if(epoch!==projectEpoch)return;
    if(!append)root.replaceChildren();
    const counts=data.counts||{},stats=$('#project-counts');stats.replaceChildren();
    for(const [key,value] of [['count.all',Object.values(counts).reduce((a,b)=>a+b,0)],['count.ready',counts.completed||0],['count.active',(counts.queued||0)+(counts.running||0)]]){
      const card=node('div',undefined,'project-stat');card.append(node('strong',String(value)),node('span',wt(key)));stats.append(card);
    }
    for(const job of data.items){
      const link=node('a',undefined,'project-item');link.href='/workspace?job='+encodeURIComponent(job.id);
      const title=node('div');title.append(node('h2',job.name||'Lecture / '+job.id.slice(0,8)));
      const date=job.created?new Intl.DateTimeFormat(LF.language,{day:'numeric',month:'short',year:'numeric'}).format(new Date(job.created*1000)):'';
      title.append(node('p',[date,wt(job.verification_mode==='quick_draft'?'verification.quick':'verification.full'),job.speech_language?.toUpperCase(),job.duration?timestamp(job.duration):''].filter(Boolean).join(' · ')));
      const status=node('span',wt('status.'+job.status),'project-status');status.dataset.status=job.status;
      link.append(title,status,node('span','↗','project-arrow'));root.append(link);
    }
    projectOffset+=data.items.length;$('#projects-more').hidden=projectOffset>=data.total;
    if(!data.items.length&&!append)root.append(node('p',wt($('#project-search').value||$('#project-filter').value?'projects.none':'projects.empty'),'study-placeholder'));
  }catch(error){if(epoch===projectEpoch)root.replaceChildren(node('p',error.message,'notice'));}
}
$('#projects-refresh').onclick=()=>loadProjects();$('#projects-more').onclick=()=>loadProjects(false,true);
$('#project-filter').onchange=()=>loadProjects();$('#project-search').oninput=()=>{clearTimeout(projectSearchTimer);projectSearchTimer=setTimeout(()=>loadProjects(),250);};
let preferences={};try{preferences=JSON.parse(localStorage.getItem('lectureflow-preferences')||'{}');}catch{}
for(const [key,preferred,actual] of [['speech','preferred-speech','speech-language'],['output','preferred-output','presentation-language'],['theme','preferred-theme','template']]){
  if([...$('#'+preferred).options].some(o=>o.value===preferences[key])){$('#'+preferred).value=preferences[key];if(!jobId)$('#'+actual).value=preferences[key];}
}
$('#preferences-form').onsubmit=event=>{
  event.preventDefault();const value={speech:$('#preferred-speech').value,output:$('#preferred-output').value,theme:$('#preferred-theme').value};
  try{localStorage.setItem('lectureflow-preferences',JSON.stringify(value));$('#preferences-status').textContent=wt('preferences.saved');}
  catch{$('#preferences-status').textContent=wt('preferences.unavailable');}
  if(!jobId){$('#speech-language').value=value.speech;$('#presentation-language').value=value.output;$('#template').value=value.theme;}
};
$('#video').addEventListener('loadedmetadata',()=>{
  const file=$('#file').files[0];if(!file)return;
  const metadata=$('#file-metadata');metadata.hidden=false;
  metadata.textContent=[file.name.split('.').pop().toUpperCase(),(file.size/1024**2).toFixed(1)+' MB',Number.isFinite($('#video').duration)?timestamp($('#video').duration):''].filter(Boolean).join(' · ');
});
function studyAvailable(){return !!(jobId&&result?.deck&&!result.current_quality_issues?.length&&result.quality?.status==='passed'&&!result.slides_stale&&!busy&&!slidesDirty&&!transcriptDirty&&(result.quality.manual_edits||result.quality.content_engine==='atomic-v1'&&result.quality.language_report?.status==='passed'));}
async function syncStudy(force=false){
  if(!studyAvailable()){
    if(result?.notes?.sections?.length&&!result.notes_stale&&!transcriptDirty){studyData={...result.notes,notes_error:result.notes_error};renderStudy(true);return;}
    $('#tab-quiz').hidden=true;$('#result-notes').hidden=true;
    syncAdditionalMenu();
    $('#notes-download').hidden=true;
    for(const id of ['notes-content','quiz-content'])$('#'+id).replaceChildren(node('p',wt('study.unavailable'),'study-placeholder'));
    syncResultTabs();
    return;
  }
  const token=jobId+':'+previewRevision;
  if(studyData&&studyToken===token&&!force){renderStudy();return;}
  if(studyRequest===token)return;
  studyRequest=token;
  for(const id of ['notes-content','quiz-content'])$('#'+id).replaceChildren(node('p',wt('study.loading'),'study-placeholder'));
  try{
    const data=await api(`/api/jobs/${jobId}/study`);
    if(token!==jobId+':'+previewRevision||!studyAvailable())return;
    studyData=data;studyToken=token;quizAnswers={};quizGrade=null;
    try{const saved=JSON.parse(localStorage.getItem('lectureflow-quiz-'+jobId)||'null');if(saved?.key===data.key){quizAnswers=saved.answers||{};quizGrade=saved.grade||null;}}catch{}
    renderStudy();
  }catch(error){for(const id of ['notes-content','quiz-content'])$('#'+id).replaceChildren(node('p',error.message,'notice'));}
  finally{if(studyRequest===token)studyRequest=null;}
}
function renderStudy(notesOnly=false){
  if(!studyData||!notesOnly&&!studyAvailable())return;
  const notes=$('#notes-content');notes.replaceChildren(node('p',studyData.scope,'study-intro'));
  if(studyData.notes_quality==='needs_review'||studyData.notes_error)notes.append(node('p',wt('notes.partial'),'notice'));
  const gaps=studyData.coverage?.units?.filter(unit=>unit.status==='missing')||[];
  if(gaps.length)notes.append(node('p',wt('coverage.missing')+': '+[...new Set(gaps.map(unit=>unit.title))].join('; '),'notice'));
  $('#tab-quiz').hidden=notesOnly||!studyData.questions?.length;
  syncAdditionalMenu();
  const notesReady=result?.exports?.docx ?? !!studyData.sections?.length;
  $('#result-notes').hidden=!notesReady;$('#result-notes').href=`/api/jobs/${jobId}/notes.docx`;
  $('#notes-download').hidden=!notesReady;$('#notes-download').href=`/api/jobs/${jobId}/notes.docx`;
  for(const section of studyData.sections){
    const article=node('article',undefined,'note-section');article.append(node('p',wt(section.origin==='supplement'?'Қосымша түсіндірме':'Дәрістен алынған ақпарат'),'origin-label'),node('h3',section.title));
    for(const text of section.text)article.append(node('p',text));
    if(section.formula)article.append(node('p',section.formula,'math-formula'));
    for(const matrix of [section.matrix,section.result_matrix])if(matrix.length){const table=node('table',undefined,'educational-matrix');for(const row of matrix){const tr=table.insertRow();for(const value of row)tr.insertCell().textContent=value;}article.append(table);}
    const sources=node('div',undefined,'sources');
    for(const time of section.source_timestamps)sources.append(button(timestamp(time),()=>seek(time)));
    for(const citation of section.citations){const link=node('a',wt('Дереккөз'));link.href=citation;link.target='_blank';link.rel='noopener noreferrer';sources.append(link);}
    article.append(sources);notes.append(article);
  }
  if(!notesOnly)renderQuiz();
  syncResultTabs();
}
function renderQuiz(){
  const root=$('#quiz-content');root.replaceChildren(node('p',wt('quiz.intro'),'study-intro'));
  if(!studyData.questions.length){root.append(node('p',wt('quiz.empty'),'study-placeholder'));return;}
  const form=node('form');form.id='quiz-form';
  for(const [index,question] of studyData.questions.entries()){
    const field=node('fieldset',undefined,'quiz-question');field.dataset.question=question.id;
    field.append(node('legend',String(index+1).padStart(2,'0')+' / '+question.prompt));
    for(const [choice,text] of question.choices.entries()){
      const label=node('label');const radio=node('input');radio.type='radio';radio.name='question-'+question.id;radio.value=choice;radio.required=true;radio.checked=quizAnswers[question.id]===choice;radio.disabled=!!quizGrade;
      radio.onchange=()=>{quizAnswers[question.id]=choice;};label.append(radio,node('span',text));field.append(label);
    }
    const checked=quizGrade?.questions?.find(q=>q.id===question.id);
    if(checked){field.classList.add(checked.correct?'correct':'incorrect');field.append(node('p',checked.explanation,'quiz-explanation'));}
    form.append(field);
  }
  const actions=node('div',undefined,'quiz-actions');
  if(quizGrade){root.append(node('p',wt('quiz.result')+' / '+quizGrade.score+' → '+quizGrade.total,'quiz-score'));actions.append(button(wt('quiz.retry'),()=>{quizAnswers={};quizGrade=null;try{localStorage.removeItem('lectureflow-quiz-'+jobId);}catch{}renderQuiz();}));}
  else{const submit=node('button',wt('quiz.check'),'button blue');submit.type='submit';actions.append(submit);}
  form.append(actions);form.onsubmit=async event=>{
    event.preventDefault();if(Object.keys(quizAnswers).length!==studyData.questions.length){actions.append(node('p',wt('quiz.all'),'notice'));return;}
    const submit=actions.querySelector('button');submit.disabled=true;
    try{quizGrade=await api(`/api/jobs/${jobId}/quiz/grade`,jsonOptions('POST',{answers:quizAnswers}));try{localStorage.setItem('lectureflow-quiz-'+jobId,JSON.stringify({key:studyData.key,answers:quizAnswers,grade:quizGrade}));}catch{}renderQuiz();}
    catch(error){actions.append(node('p',error.message,'notice'));submit.disabled=false;}
  };root.append(form);
}
function profile(){
  const target=$('#profiling');target.replaceChildren();if(!currentJob)return;
  if(result?.deck){
    const used=new Set(result.deck.slides.flatMap(slide=>slide.claim_ids||[]));
    const sources=new Set(result.deck.slides.flatMap(slide=>[...(slide.citations||[]),...(slide.teaching?.citations||[])]));
    const facts=node('div',undefined,'quality-facts');
    for(const [label,value] of [['quality.claims',used.size],['quality.sources',sources.size]]){
      const cell=node('div');cell.append(node('strong',String(value)),node('span',wt(label)));facts.append(cell);
    }
    target.append(facts);
    const pages=result.quality?.design_report?.pages?.filter(page=>page.issues?.length)||[];
    if(pages.length)target.append(node('p',wt('quality.design.review')+' '+pages.map(page=>page.index+1).join(', '),'notice'));
    target.append(node('p',wt('quality.limit'),'muted'));
  }
  target.append(node('p',wt('mode')+' / '+wt('mode.'+(currentJob.mode||'academic')),'muted'));
  for(const [stage,seconds] of Object.entries(currentJob.stage_durations||{})){const row=node('div',undefined,'profiling-row');row.append(node('span',t(stageNames[stage]||stage)),node('span',seconds.toFixed(1)+' s'));target.append(row);}
  if(currentJob.cache_hits?.length)target.append(node('p',wt('Кештен алынған талдау'),'muted'));
}
let workspaceMode='';
function syncWorkspaceMode(){
  const next=jobId?'project':'create';
  if(workspaceMode===next)return;
  workspaceMode=next;document.body.dataset.workspaceMode=next;
  const source=$('#source-panel');if(source)source.open=next==='create';
}
window.addEventListener('lectureflow:result',()=>{syncStudy();profile();syncWorkspaceMode();});
window.addEventListener('lectureflow:state',()=>{syncStudy();syncWorkspaceMode();});
window.addEventListener('lectureflow:tab',()=>syncStudy());
document.addEventListener('input',event=>{if(event.target.closest('.slide,.segment'))syncStudy();});
window.addEventListener('lectureflow:language',()=>{
  checkHealth();if(result){captureSlide();renderResult();}if(currentJob)renderProgress(currentJob);else setBusy(busy);
  if(!$('#projects-view').hidden)loadProjects(true);$('#view-title').textContent=wt($('#view-title').dataset.i18n);profile();syncStudy();
});
LF.apply();view();syncStudy();syncWorkspaceMode();
