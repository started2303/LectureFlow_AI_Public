import json
import httpx
import pytest
from app.config import settings
from app.models.schemas import Transcript,Segment
from app.models.claims import AtomicClaim
from app.models.content import VerifiedLecture,EducationalContent,Review
from app.services import academic_notes,llm,slide_critic


def source():
    texts=[
        'An alphabet is a finite collection of distinct symbols used to encode a message. A message is a sequence whose symbols come from the selected alphabet.',
        'Alphabet size counts distinct symbols rather than positions in a message. Repeating a symbol in a message does not introduce a new alphabet symbol.',
        'A fixed length code assigns the same number of bits to every symbol. Encoded length follows from the number of codewords used in the message.']
    transcript=Transcript(language='en',model='fixture',device='fixture',segments=[Segment(start=i*10,end=i*10+8,text=t) for i,t in enumerate(texts)])
    claims=[AtomicClaim(id=i,text=t,topic='Alphabet',kind='definition',source_ids=[i],source_quotes=[t],source_timestamps=[i*10]) for i,t in enumerate(texts)]
    return transcript,VerifiedLecture(language='en',claims=claims,concepts=[],excluded_segments=[]),EducationalContent(language='en')


def test_notes_use_full_passages_and_resume_verified_sections(monkeypatch,tmp_path):
    from app.services import notes_coverage
    transcript,content,education=source();calls=[]
    names={settings.academic_writer_model or settings.ollama_model,settings.verification_model,settings.scientific_critic_model or settings.verification_model}
    monkeypatch.setattr(httpx.Client,'get',lambda self,*a,**k:httpx.Response(200,
        json={'models':[dict(name=n,digest=n) for n in names]},request=httpx.Request('GET',settings.ollama_url+'/api/tags')))
    def request(schema,prompt,validator,**kwargs):
        assert schema is academic_notes.NotesSection
        assert transcript.segments[-1].text in prompt
        value=schema(title='Alphabet size and message structure',paragraphs=[dict(
            text=' '.join(s.text for s in transcript.segments[:2]),source_ids=[0,1])])
        validator(value);calls.append('write');return value
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(llm,'review_claims',lambda *a,**k:(calls.append('source') or Review(issues=[])))
    monkeypatch.setattr(academic_notes,'bind_sources',lambda value,*a:(calls.append('source') or (value,Review(issues=[]))))
    monkeypatch.setattr(slide_critic,'inspect_claims',lambda *a,**k:{'findings':[]})
    audits=[]
    def coverage(notes,*a,**k):
        audits.append(notes)
        return dict(status='passed',passages=[],missing=[],invalid=[],unresolved=[],errors=[])
    monkeypatch.setattr(notes_coverage,'audit',coverage)
    notes=academic_notes.build(content,transcript,education,'Lecture',tmp_path)
    assert len(notes['sections'][0]['text'][0])>180
    assert notes['sections'][0]['source_timestamps']==[0,10]
    assert academic_notes.build(content,transcript,education,'Lecture',tmp_path)==notes
    assert calls==['write','source']
    assert len(audits)==1 and (tmp_path/'notes.docx').is_file()
    transcript.segments[0].text='Edited source.'
    with pytest.raises(ValueError,match='sources changed'):
        academic_notes.validate_saved(notes,content,transcript,education)


def test_notes_cannot_invent_calculation_or_cite_uncertain_segment():
    section=academic_notes.NotesSection(title='A changed number',paragraphs=[dict(
        text='This message contains 33 different symbols. '*5,source_ids=[0])])
    with pytest.raises(ValueError):academic_notes.validate_section(section,{0:'This message contains 13 different symbols.'},'en')
    with pytest.raises(ValueError,match='source IDs'):
        academic_notes.validate_section(section,{1:'Different source.'},'en')


def test_notes_start_before_first_claim_and_cover_end():
    transcript,content,_=source()
    content.claims=content.claims[1:]
    batches=academic_notes.source_sections(content,transcript)
    assert [r['source_id'] for b in batches for r in b]==[0,1,2]


def test_notes_numeric_title_does_not_change_unrelated_paragraph_proof():
    section=academic_notes.NotesSection(title='The example with 33 symbols',paragraphs=[dict(
        text='An alphabet is a finite collection of distinct symbols used to encode a message. Repetition in a message does not add a new symbol to that alphabet.',
        source_ids=[0])])
    academic_notes.validate_section(section,{0:section.paragraphs[0].text,1:'This alphabet has 33 symbols.'},'en')
    section.paragraphs[0].text+=' [33]'
    with pytest.raises(ValueError):
        academic_notes.validate_section(section,{0:section.paragraphs[0].text},'en')


def test_completeness_audits_actual_prose_and_rejects_missing_as_passed(monkeypatch,tmp_path):
    from app.services import notes_coverage
    transcript,content,_=source()
    notes={'sections':[{'origin':'lecture','text':['The definition only.'], 'paragraph_source_ids':[[0]]}]}
    def request(schema,prompt,validator,**kwargs):
        if schema is notes_coverage.GapComparisons:
            value=schema(decisions=[dict(gap_id=0,verdict='missing',source_quote=transcript.segments[2].text,
                notes_quote='The definition only.',comparison='Notes contain only the definition, not the fixed length rule.')])
            validator(value);return value
        raise AssertionError('Unexpected request')
    def compare(source,nearby,*a):
        assert source[2]==transcript.segments[-1].text and nearby[0]['text']=='The definition only.'
        bad=notes_coverage.PassageCoverage(audit_reasoning='The code explanation is absent.',covered=[],noneducational_source_ids=[0,1],missing=[dict(source_ids=[2],source_quote=transcript.segments[2].text,closest_note_quote='The definition only.',explanation='The fixed length code explanation is absent.')],
                   unresolved=[],invalid=[],verdict='substantive')
        with pytest.raises(ValueError,match='incomplete'):notes_coverage.validate_comparison(bad,source,nearby)
        bad.verdict='incomplete';return bad
    monkeypatch.setattr(llm,'request_json',request)
    monkeypatch.setattr(notes_coverage,'compare_passage',compare)
    report=notes_coverage.audit(notes,transcript,academic_notes.source_sections(content,transcript),tmp_path,model_identity='fixture')
    assert report['status']=='needs_review' and report['missing'][0]['source_ids']==[2]


def test_failed_gap_repair_preserves_accepted_explanation(monkeypatch,tmp_path):
    from app.services import notes_coverage
    transcript,content,education=source()
    text=' '.join(s.text for s in transcript.segments[:2])
    notes=dict(origin='deep_academic_notes',title='Alphabet',language='en',
        source_sha256=academic_notes.digest(transcript.model_dump()),
        content_sha256=academic_notes.digest(content.model_dump()),sections=[dict(
        title='Definition',origin='lecture',text=[text],paragraph_source_ids=[[0,1]],
        source_excerpts=[s.text for s in transcript.segments[:2]],source_timestamps=[0,10],
        citations=[],formula='',matrix=[],result_matrix=[])])
    notes['key']=academic_notes.digest(notes)
    report=dict(status='needs_review',passages=[dict(source_ids=[0,1,2],missing=[dict(
        source_ids=[2],explanation='Fixed length code explanation is missing.')])],unresolved=[])
    monkeypatch.setattr(notes_coverage,'audit',lambda *a,**k:report)
    def request(*a,**k):raise ValueError('Rejected invented calculation')
    monkeypatch.setattr(llm,'request_json',request)
    repaired=notes_coverage.complete(notes,content,transcript,education,tmp_path,rounds=1,model_identity='fixture')
    assert repaired['sections']==notes['sections']
    assert repaired['notes_quality']=='needs_review'
    academic_notes.validate_saved(repaired,content,transcript,education)


def test_reviewed_notes_resume_without_model_and_reject_changed_sources(monkeypatch,tmp_path):
    transcript,content,education=source()
    text=' '.join(s.text for s in transcript.segments[:2])
    notes=dict(origin='deep_academic_notes',title='Alphabet',language='en',review_method='editorial_source_review',
        source_sha256=academic_notes.digest(transcript.model_dump()),content_sha256=academic_notes.digest(content.model_dump()),
        sections=[dict(title='Definition',origin='source_note',text=[text],paragraph_source_ids=[[0,1]],
            source_excerpts=[s.text for s in transcript.segments[:2]],source_timestamps=[0,10],
            citations=[],formula='',matrix=[],result_matrix=[])])
    notes['key']=academic_notes.digest(notes)
    (tmp_path/'manual-notes.json').write_text(json.dumps(notes),encoding='utf8')
    def forbidden(*a,**k):raise AssertionError('No model access for reviewed notes')
    monkeypatch.setattr(llm,'request_json',forbidden)
    monkeypatch.setattr(httpx.Client,'get',forbidden)
    assert academic_notes.build(content,transcript,education,'Alphabet',tmp_path)==notes
    transcript.segments[0].text='Changed source'
    with pytest.raises(ValueError,match='sources changed'):
        academic_notes.build(content,transcript,education,'Alphabet',tmp_path)


def test_failed_slides_do_not_roll_back_ready_notes():
    from app.services.jobs import preserve_notes
    old=dict(transcript={'language':'en'},deck={'title':'Previous deck'},notes={'text':'Early notes'})
    current=dict(transcript={'language':'en'},deck=None,notes={'text':'New verified notes'},notes_stale=False,
                 notes_source_content={'claims':[]},notes_education={'additions':[]})
    restored=preserve_notes(old,current)
    assert restored['deck']==old['deck'] and restored['notes']==current['notes']
    assert restored['notes_source_content']==current['notes_source_content']
    current['transcript']={'language':'kk'}
    assert preserve_notes(old,current)['notes']==old['notes']
