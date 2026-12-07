import pytest
from app.models.schemas import Transcript,Segment
from app.models.content import CleanBatch,Review,QualityError,SemanticDeck
from app.services.cleaning import clean_transcript,normalize_spelling
from app.services.content import structural_quality,validate_semantics


def test_cleaning_preserves_raw_and_timestamps(monkeypatch):
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=10,end=20,text='Бұл мағызды анықтама.')])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        assert 'Тіл: kk' in prompt and prompt.count('Тіл:')==1 and '[анықталмады]' in prompt
        value=CleanBatch(segments=[dict(source_id=0,text='Бұл маңызды анықтама.',uncertain=False,reason='Орфография')]) if schema==CleanBatch else Review(issues=[])
        validator(value);return value
    monkeypatch.setattr('app.services.cleaning.request_json',request)
    monkeypatch.setattr('app.services.cleaning.review_claims',lambda *a,**k:Review(issues=[]))
    cleaned,audit=clean_transcript(raw)
    assert raw.segments[0].text=='Бұл мағызды анықтама.'
    assert cleaned.segments[0].text=='Бұл маңызды анықтама.'
    assert (cleaned.segments[0].start,cleaned.segments[0].end)==(10,20)
    assert audit[0]['original']!=audit[0]['clean']
    assert audit[0]['draft_text']=='Бұл маңызды анықтама.'
    assert not audit[0]['draft_uncertain'] and not audit[0]['review_rejected']


def test_cleaner_cannot_invent_number(monkeypatch):
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Екі баған.')])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=CleanBatch(segments=[dict(source_id=0,text='Матрицада 900 баған бар.',uncertain=False,reason='')]);validator(value)
    monkeypatch.setattr('app.services.cleaning.request_json',request)
    with pytest.raises(ValueError,match='digits'):clean_transcript(raw)


def test_cleaner_cannot_silently_omit_number(monkeypatch):
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Екі баған және үш жол.')])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=CleanBatch(segments=[dict(source_id=0,text='Үш жол.',uncertain=False,reason='')]);validator(value)
    monkeypatch.setattr('app.services.cleaning.request_json',request)
    with pytest.raises(ValueError,match='omit source numbers'):clean_transcript(raw)


def test_rejected_correction_is_marked_not_fabricated(monkeypatch):
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Бұл белгі түсініксіз.')])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=CleanBatch(segments=[dict(source_id=0,text='Бұл белгі дәлелденді.',uncertain=False,reason='')]) if schema==CleanBatch else Review(issues=[dict(item_id=0,reason='Мағына өзгерген')])
        validator(value);return value
    monkeypatch.setattr('app.services.cleaning.request_json',request)
    monkeypatch.setattr('app.services.cleaning.review_claims',lambda *a,**k:Review(issues=[dict(item_id=0,reason='Мағына өзгерген')]))
    clean,_=clean_transcript(raw)
    assert clean.segments[0].text==raw.segments[0].text and clean.segments[0].needs_review


def test_orthography_lexicon_is_not_content_template():
    assert normalize_spelling('Бұл мағызды. Матрица мен деректер.')=='Бұл маңызды. Матрица мен деректер.'
    assert normalize_spelling('Биология және жасуша.')=='Биология және жасуша.'


def test_inflected_numbers_remain_evidence_but_new_values_do_not():
    from app.services.llm import numbers
    from app.services.content import evidence_guard
    assert numbers('Бірден екіге, төрттің үшінші элементі.')=={'1','2','3','4'}
    assert numbers('Матрицаның бір түрі.')==set()
    assert numbers('Қандай да бір матрица.')==set()
    assert numbers('Матрицаның 1 түрі.')=={'1'}
    assert numbers('минус бір, −2, minus three')=={'-1','-2','-3'}
    with pytest.raises(ValueError,match='unsupported numbers'):
        evidence_guard('1','минус бір')
    evidence_guard('Бір элементті екіге көбейтеді.','Бірден екіге көбейтеміз.')
    with pytest.raises(ValueError,match='unsupported numbers'):
        evidence_guard('Тоғыз элемент.','Екі элемент.')


def test_short_unknown_markers_cannot_hide_majority_lost_content():
    from app.services.cleaning import transcript_gate
    segments=[Segment(start=i*10,end=(i+1)*10,text='[анықталмады]',needs_review=True,words=[dict(word='сөз '*100)]) for i in range(8)]
    segments.extend(Segment(start=i*10,end=(i+1)*10,text='Дәрістегі анық түсінікті мазмұн. '*5) for i in range(8,11))
    with pytest.raises(QualityError):
        transcript_gate(Transcript(language='kk',model='fixture',device='fixture',segments=segments))


def test_invalid_concept_is_excluded_without_discarding_supported_concepts(monkeypatch):
    from app.models.content import ConceptBatch
    from app.services.content import extract_content
    source=['Матрица — сандардан тұратын кесте. Бұл дәрісте матрица ұғымы түсіндіріледі.',
            'Жолдар көлденең орналасады. Матрицада жолдар бар және олардың саны анықталады.',
            'Бағандар тігінен орналасады. Матрицада бағандар бар және олардың саны анықталады.']
    transcript=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=i*10,end=i*10+8,text=t) for i,t in enumerate(source)])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        if schema==ConceptBatch:
            value=ConceptBatch(concepts=[dict(name=n,explanation=source[i],source_ids=[i]) for i,n in enumerate(['Матрица','Көлденең жолдар','Тік бағандар'])]+[dict(name='Жалған сан',explanation='Матрицада 999 элемент бар.',source_ids=[0]),dict(name='Қате таңба',explanation='Қосу амалы.',formula='A-B',source_ids=[0]),dict(name='Қате әріп',explanation='Қосу амалы.',formula='a+b',source_ids=[0])])
        else:
            assert '999' not in prompt
            value=Review(issues=[])
        validator(value);return value
    monkeypatch.setattr('app.services.content.request_json',request)
    def review(data,purpose=''):
        assert all('999' not in str(item) for item in data)
        return Review(issues=[])
    monkeypatch.setattr('app.services.content.review_claims',review)
    result=extract_content(transcript)
    assert len(result.concepts)==3 and all('999' not in c.explanation for c in result.concepts)
    assert any('unsupported numbers' in finding for finding in result.review_findings)
    assert sum('preserve operators and letter case' in finding for finding in result.review_findings)==2


def test_bad_quality_job_does_not_render(tmp_path,monkeypatch):
    from uuid import uuid4
    from app import storage
    from app.config import settings
    from app.services import jobs
    monkeypatch.setattr(settings,'data_dir',tmp_path);storage.initialize()
    job_id=str(uuid4());folder=storage.folder(job_id);folder.mkdir()
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='[анықталмады]',needs_review=True)])
    storage.save(dict(id=job_id,status='queued',presentation_language='kk',video_file='input.mp4'))
    storage.write_json(folder/'result.json',dict(transcript=raw.model_dump(),edited=True,slides_stale=True))
    monkeypatch.setattr(jobs,'render',lambda *a:pytest.fail('Bad content reached PPTX generation'))
    jobs.process(job_id,True)
    assert storage.get(job_id)['status']=='needs_review'
    assert not (folder/'presentation.pptx').exists()


def test_verifier_cannot_accept_an_invented_evidence_id(monkeypatch):
    from app.services.llm import review_claims
    from app.models.content import GroundedDecisions
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=GroundedDecisions(decisions=[dict(item_id=0,verdict='supported',reason='Қолдау бар',evidence_ids=[99])])
        validator(value);return value
    monkeypatch.setattr('app.services.llm.request_json',request)
    review=review_claims([dict(item_id=0,claim='Тұжырым',evidence=['Тек бастапқы мәтін.'])])
    assert [i.item_id for i in review.issues]==[0]
    assert 'evidence_ids' in review.issues[0].reason


def test_missing_verifier_candidate_is_explicitly_unverified(monkeypatch):
    from app.services.llm import review_claims
    from app.models.content import GroundedDecisions
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=GroundedDecisions(decisions=[dict(item_id=0,verdict='unsupported',reason='Дәлел жоқ',evidence_ids=[])])
        validator(value);return value
    monkeypatch.setattr('app.services.llm.request_json',request)
    review=review_claims([dict(item_id=i,claim='Тұжырым',evidence=['Мәтін.']) for i in range(2)])
    assert {issue.item_id for issue in review.issues}=={0,1}
    assert 'Missing' in next(issue.reason for issue in review.issues if issue.item_id==1)


def test_diagnostic_resume_requires_identical_input_and_revalidates(tmp_path):
    import json
    from app.services import llm
    directory=tmp_path/'llm-audit';directory.mkdir()
    messages=[dict(role='user',content='Exact original request')]
    (directory/'real-call.json').write_text(json.dumps(dict(schema='Review',model='fixture-model',messages=messages,generation=dict(think=False),response=dict(message=dict(content='{"issues":[]}')))),encoding='utf-8')
    location=llm.AUDIT_DIRECTORY.set(tmp_path);mode=llm.REUSE_GENERATED.set(True)
    calls=[]
    try:
        value=llm.generated_response(Review,'fixture-model',messages,lambda value:calls.append('validated'))
        assert value.issues==[] and calls==['validated']
        assert llm.generated_response(Review,'other-model',messages,lambda _:None) is None
        assert llm.generated_response(Review,'fixture-model',[dict(role='user',content='Changed source')],lambda _:None) is None
        def reject(value):raise ValueError('New validation rule rejects old output')
        assert llm.generated_response(Review,'fixture-model',messages,reject) is None
        assert llm.generated_response(Review,'fixture-model',messages,lambda _:None,dict(think=False)) is not None
        assert llm.generated_response(Review,'fixture-model',messages,lambda _:None,dict(think=True)) is None
    finally:
        llm.AUDIT_DIRECTORY.reset(location);llm.REUSE_GENERATED.reset(mode)


def test_evidence_is_resolved_from_source_without_model_rewriting(tmp_path,monkeypatch):
    import json
    from app.services.llm import review_claims,AUDIT_DIRECTORY
    from app.models.content import GroundedDecisions
    selections=iter([[0],[1],[],[-1]])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=GroundedDecisions(decisions=[dict(item_id=0,verdict='supported',reason='Дәйексөз',evidence_ids=next(selections))])
        validator(value);return value
    monkeypatch.setattr('app.services.llm.request_json',request)
    candidate=[dict(item_id=0,claim='Үшке',evidence=['үшке'])]
    token=AUDIT_DIRECTORY.set(tmp_path)
    try:
        assert review_claims(candidate).issues==[]
        for _ in range(3):assert len(review_claims(candidate).issues)==1
        audit=[json.loads(line) for line in (tmp_path/'review-evidence.jsonl').read_text(encoding='utf-8').splitlines()]
        assert audit[0]['decisions'][0]['evidence_quotes']==['үшке']
        assert all(row['decisions'][0]['evidence_quotes']==[] for row in audit[1:])
    finally:AUDIT_DIRECTORY.reset(token)


def test_uncertainty_must_be_located_in_text_not_erase_entire_segment(monkeypatch):
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Түсінікті ой. Белгісіз дыбыс.')])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=CleanBatch(segments=[dict(source_id=0,text=raw.segments[0].text,uncertain=True,reason='Белгісіз дыбыс')])
        validator(value);return value
    monkeypatch.setattr('app.services.cleaning.request_json',request)
    with pytest.raises(ValueError,match='locate the unrecoverable phrase'):
        clean_transcript(raw)


def test_localized_unknown_keeps_clear_text_but_is_not_presentation_evidence(monkeypatch):
    from app.services.cleaning import transcript_gate
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[Segment(start=0,end=2,text='Түсінікті ой. Белгісіз дыбыс.')])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=CleanBatch(segments=[dict(source_id=0,text='Түсінікті ой. [анықталмады]',uncertain=True,reason='Белгісіз дыбыс')])
        validator(value);return value
    monkeypatch.setattr('app.services.cleaning.request_json',request)
    monkeypatch.setattr('app.services.cleaning.review_claims',lambda *a,**k:Review(issues=[]))
    clean,audit=clean_transcript(raw)
    assert clean.segments[0].text=='Түсінікті ой. [анықталмады]'
    assert clean.segments[0].needs_review and audit[0]['draft_uncertain']
    assert raw.segments[0].text=='Түсінікті ой. Белгісіз дыбыс.'
    with pytest.raises(QualityError):transcript_gate(clean)


def test_failed_local_inference_is_audited_and_never_reused(tmp_path,monkeypatch):
    import httpx,json
    from app.services import llm
    monkeypatch.setattr('httpx.Client.post',lambda *a,**k:httpx.Response(500,
        json={'error':'CUDA test failure'},request=httpx.Request('POST','http://127.0.0.1:11434/api/chat')))
    location=llm.AUDIT_DIRECTORY.set(tmp_path);mode=llm.REUSE_GENERATED.set(True)
    try:
        with pytest.raises(llm.LocalInferenceError) as failure:llm.request_json(Review,'test',model='fixture')
        assert failure.value.code=='model_device' and failure.value.retryable
        records=list((tmp_path/'llm-audit').glob('*.json'))
        assert len(records)==1
        record=json.loads(records[0].read_text(encoding='utf-8'))
        assert record['response']['http_status']==500 and 'CUDA test failure' in record['response']['error']
        assert llm.generated_response(Review,'fixture',record['messages'],lambda _:None) is None
    finally:
        llm.AUDIT_DIRECTORY.reset(location);llm.REUSE_GENERATED.reset(mode)


def test_verifier_cannot_borrow_another_candidates_evidence(monkeypatch):
    from app.services.llm import review_claims
    from app.models.content import GroundedDecisions
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=GroundedDecisions(decisions=[dict(item_id=i,verdict='supported',reason='Source selected',evidence_ids=[0]) for i in range(2)])
        validator(value);return value
    monkeypatch.setattr('app.services.llm.request_json',request)
    review=review_claims([dict(item_id=0,claim='Topic',evidence=['Topic evidence']),dict(item_id=1,claim='Other topic',evidence=['Unrelated evidence'])])
    assert [finding.item_id for finding in review.issues]==[1]


def test_uncertainty_selection_preserves_other_math_symbols():
    from app.models.content import CleanItem
    from app.services.cleaning import annotated_text
    item=CleanItem(source_id=0,text='a және a1, a2.',uncertain=True,reason='Unclear symbol',uncertain_spans=['a'])
    assert annotated_text(item)=='[анықталмады] және a1, a2.'
    item=item.model_copy(update={'uncertain_spans':['a3']})
    with pytest.raises(ValueError,match='verbatim whole words'):annotated_text(item)


def test_editing_context_is_adjacent_bounded_and_preserves_exact_source():
    from app.services.cleaning import editing_context
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[
        Segment(start=0,end=3,text='Бұрынғы тақырып.'),
        Segment(start=10,end=12,text='Бұл мағызды ой.'),
        Segment(start=12,end=14,text='Жалғасы.',needs_review=True),
        Segment(start=14,end=20,text='Ұзын мәтін. '*70)])
    assert editing_context(raw,0)==[]  # A pause separates the sources.
    context=editing_context(raw,1)
    assert context==[dict(source_id=2,start=12,end=14,text='Жалғасы.',asr_needs_review=True)]
    assert editing_context(raw,2)==[dict(source_id=1,start=10,end=12,text='Бұл мағызды ой.',asr_needs_review=False)]
    assert editing_context(raw,3)[0]['source_id']==2


def test_cleaning_context_crosses_batches_without_becoming_claim_evidence(monkeypatch):
    import json
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[
        Segment(start=0,end=5,text='Алдыңғы сөз. '*120),
        Segment(start=5,end=8,text='Бұл мағызды ой.'),
        Segment(start=8,end=10,text='Келесі сөйлем.')])
    before=raw.model_dump();seen=[];claims=[]
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        data=json.loads(prompt[prompt.index('[{"source_id"'):]);seen.append(data)
        grammar=kwargs['format_schema']
        targets=[row['source_id'] for row in data]
        assert grammar['$defs']['CleanItem']['properties']['source_id']['enum']==targets
        assert grammar['properties']['segments']['minItems']==grammar['properties']['segments']['maxItems']==len(targets)
        value=CleanBatch(segments=[dict(source_id=row['source_id'],text=row['editing_text'],uncertain=False,reason='') for row in data])
        validator(value);return value
    def review(data,*args,**kwargs):
        claims.extend(data);return Review(issues=[])
    monkeypatch.setattr('app.services.cleaning.request_json',request)
    monkeypatch.setattr('app.services.cleaning.review_claims',review)
    clean,audit=clean_transcript(raw)
    assert len(seen)==2 and seen[0][0]['context_only'][0]['source_id']==1
    assert seen[1][0]['context_only'][0]['source_id']==2
    assert [claim['evidence'] for claim in claims]==[[s.text] for s in raw.segments]
    assert raw.model_dump()==before
    assert [(s.start,s.end,s.words) for s in clean.segments]==[(s.start,s.end,s.words) for s in raw.segments]
    assert audit[0]['context_only']==seen[0][0]['context_only']
    assert audit[1]['original']=='Бұл мағызды ой.' and audit[1]['clean']=='Бұл маңызды ой.'
    assert audit[1]['source_start']==5 and audit[1]['source_end']==8


def test_context_number_cannot_be_borrowed_by_cleaning_target(monkeypatch):
    raw=Transcript(language='kk',model='fixture',device='fixture',segments=[
        Segment(start=0,end=2,text='Бағандар туралы.'),
        Segment(start=2,end=4,text='999 жол.')])
    def request(schema,prompt,validator=lambda x:None,**kwargs):
        value=CleanBatch(segments=[
            dict(source_id=0,text='999 баған.',uncertain=False,reason=''),
            dict(source_id=1,text='999 жол.',uncertain=False,reason='')])
        validator(value);return value
    monkeypatch.setattr('app.services.cleaning.request_json',request)
    with pytest.raises(ValueError,match='added=.*999'):clean_transcript(raw)


def test_targeted_takeaway_repair_keeps_bullets_and_citations(monkeypatch):
    from types import SimpleNamespace as NS
    from app.models.content import SlideIdeas
    from app.services.content import repair_duplicate_ideas
    bullet=NS(text='The elements describe the structure.',concept_ids=[0])
    repeated=NS(title='Elements',main_idea=bullet.text,bullets=[bullet])
    distinct=NS(title='Operations',main_idea='Operations form the next topic.',bullets=[NS(text='Each element is scaled.',concept_ids=[0])])
    plan=NS(slides=[repeated,distinct])
    content=NS(concepts=[NS(id=0,model_dump=lambda:{'explanation':bullet.text})])
    before=(bullet.text,list(bullet.concept_ids),distinct.main_idea)
    def request(schema,prompt,validator,**kwargs):
        assert schema==SlideIdeas
        assert kwargs['format_schema']['$defs']['SlideIdea']['properties']['slide_index']['enum']==[0]
        value=SlideIdeas(ideas=[dict(slide_index=0,main_idea='Structure is explained through its constituent elements.')])
        validator(value);return value
    monkeypatch.setattr('app.services.content.request_json',request)
    repair_duplicate_ideas(plan,content,'en')
    assert repeated.main_idea!=bullet.text
    assert (bullet.text,bullet.concept_ids,distinct.main_idea)==before


def test_targeted_takeaway_repair_rejects_another_copy(monkeypatch):
    from types import SimpleNamespace as NS
    from app.models.content import SlideIdeas
    from app.services.content import repair_duplicate_ideas
    text='The same definition repeated verbatim.'
    slide=NS(title='Definition',main_idea=text,bullets=[NS(text=text,concept_ids=[0])])
    def request(schema,prompt,validator,**kwargs):
        value=SlideIdeas(ideas=[dict(slide_index=0,main_idea=text)])
        validator(value);return value
    monkeypatch.setattr('app.services.content.request_json',request)
    with pytest.raises(ValueError,match='still repeats'):
        repair_duplicate_ideas(NS(slides=[slide]),NS(concepts=[NS(id=0,model_dump=lambda:{})]),'en')
    assert slide.main_idea==text
