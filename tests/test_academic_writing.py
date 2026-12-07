from app.services.academic_writing import editorial_problems,editorial_gate
from app.models.schemas import Deck,Slide


def test_editorially_clean_source_checkpoint_is_preserved_without_new_inference(monkeypatch,tmp_path):
    import pytest
    from app.services import academic_writing as writer,pipeline_cache
    from test_atomic_content import fixture
    transcript,content=fixture()
    pipeline_cache.write(tmp_path,'validated-source',content)
    from app import storage
    storage.write_json(tmp_path/'scientific-critic.json', {'clear_claim_evidence':[
        claim.model_dump(include={'text','source_ids','source_quotes','source_timestamps'}) for claim in content.claims]})
    monkeypatch.setattr(writer.llm,'request_json',lambda *a,**k:pytest.fail('Unchanged validated assertions need no generative rewrite'))
    output=writer.write_claims(content,transcript,tmp_path,source_signature='validated-source')
    assert output.model_dump()==content.model_dump()
    # A post-validation change cannot reuse the checkpoint authorization.
    changed=content.model_copy(deep=True);changed.claims[0].text='A matrix has 13 rows.'
    pipeline_cache.write(tmp_path,'validated-source',changed)
    with pytest.raises(pytest.fail.Exception):
        writer.write_claims(changed,transcript,tmp_path,source_signature='validated-source')


def test_optional_recovery_budget_preserves_only_the_reviewed_claims(monkeypatch, tmp_path):
    import json
    import pytest
    from app.models.content import Review
    from app.models.schemas import Segment
    from app.services import academic_writing as writer, atomic_content
    from app.services.slide_critic import CriticDecisions
    from test_atomic_content import fixture

    transcript, content = fixture()
    transcript.segments.append(Segment(start=30, end=38, text='A rectangular matrix has unequal side dimensions.'))

    def review(schema, prompt, validate, **options):
        if schema is writer.WrittenBatch:
            response = schema(claims=[dict(claim_id=c.id, text=c.text) for c in content.claims])
        else:
            assert schema is CriticDecisions
            ids = options['format_schema']['$defs']['CriticDecision']['properties']['item_id']['enum']
            response = schema(decisions=[dict(item_id=i, verdict='clear', reason='') for i in ids])
        validate(response)
        return response

    def exhausted(speech, *, audit, focus_ids):
        assert speech is transcript and focus_ids == {3}
        raise writer.llm.LocalInferenceError('inference_budget', 'Request limit reached.', False)

    monkeypatch.setattr(writer.llm, 'request_json', review)
    monkeypatch.setattr(writer.llm, 'review_claims', lambda *args, **options: Review(issues=[]))
    monkeypatch.setattr(atomic_content, 'coverage_gaps', lambda *args: [3])
    monkeypatch.setattr(atomic_content, 'extract_content', exhausted)
    with pytest.raises(writer.AcademicRecoveryBudgetExhausted) as stopped:
        writer.write_claims(content, transcript, tmp_path)
    assert stopped.value.reviewed_content == content
    assert not (tmp_path / 'academic-content.json').exists()
    report = json.loads((tmp_path / 'academic-writing.json').read_text(encoding='utf-8'))
    assert report['recovery']['status'] == 'budget_exhausted'
    assert report['recovery']['source_ids'] == [3]
    assert writer.llm.AUDIT_DIRECTORY.get() is None


def test_budget_during_reconsideration_keeps_only_clear_claims(monkeypatch,tmp_path):
    import json
    import pytest
    from app.models.content import Review
    from app.models.schemas import Segment
    from app.services import academic_writing as writer
    from app.services.slide_critic import CriticDecisions
    from test_atomic_content import fixture

    transcript,content=fixture()
    text='A square matrix has an equal number of rows and columns.'
    transcript.segments.append(Segment(start=30,end=38,text=text))
    content.claims.append(content.claims[0].model_copy(update=dict(
        id=3,text=text,source_ids=[3],source_timestamps=[30],source_quotes=[text])))

    def request(schema,prompt,validate,**options):
        if schema is writer.WrittenBatch:
            response=schema(claims=[dict(claim_id=c.id,text=c.text) for c in content.claims])
        else:
            assert schema is CriticDecisions
            if prompt.startswith('Independently judge'):
                raise writer.llm.LocalInferenceError('inference_budget','Request limit reached.',False)
            ids=options['format_schema']['$defs']['CriticDecision']['properties']['item_id']['enum']
            response=schema(decisions=[dict(item_id=i,verdict='incorrect' if i==3 else 'clear',
                reason='Disputed fixture claim' if i==3 else '') for i in ids])
        validate(response)
        return response

    monkeypatch.setattr(writer.llm,'request_json',request)
    monkeypatch.setattr(writer.llm,'review_claims',lambda *a,**k:Review(issues=[]))
    with pytest.raises(writer.AcademicRecoveryBudgetExhausted) as stop:
        writer.write_claims(content,transcript,tmp_path)
    assert [claim.id for claim in stop.value.reviewed_content.claims]==[0,1,2]
    report=json.loads((tmp_path/'academic-writing.json').read_text(encoding='utf-8'))
    assert report['scientific_hold_ids']==[3]
    assert report['reconsideration_budget']['pending_claim_ids']==[3]
    assert not (tmp_path/'academic-content.json').exists()


def test_observed_teacher_narration_is_not_publishable():
    assert editorial_problems('Хартли формуласы арқылы табамыз иә мыналарды өшіріп тастайын артық нәрселерді.')
    assert editorial_problems('Килобайтты байтқа айналдырғанда қаншаға көбейтеміз?')
    assert editorial_problems('Әрбір әріп қанша бит көлемі алады соны да есептеуге болады.')
    assert editorial_problems('Хабар - бұл бізде қандай мәтін хабарлама барлығы бірдейді.')
    assert editorial_problems('Мәтіндегі символ саны, осы жерден шатасып кетпеңіздер, хабарламадағы символдар саны.')
    assert editorial_problems('Ақпараттың өлшемі оның мазмұнына емес мәтіннің көлеміне байланысты.')
    assert not editorial_problems('Алфавит қуаттылығы символдар санын көрсетеді.')


def test_sparse_slide_and_mechanical_recap_are_reported():
    deck=Deck(lecture_title='Ақпарат мөлшері',language='kk',keywords=['ақпарат'],slides=[
        Slide(title='Ақпарат мөлшері',layout='title',source_timestamps=[1]),
        Slide(title='Алфавит',bullets=['Алфавит символдар жиынтығы.'],claim_ids=[1],source_timestamps=[1]),
        Slide(title='Қорытынды',layout='conclusion',recap=True,bullets=['Ақпаратты өлшеу тәсілдері қарастырылады.'],source_timestamps=[1])])
    report=editorial_gate(deck)
    assert report['status']=='needs_review'
    assert {i['reason'] for i in report['issues']} >= {'isolated short assertion needs grouping','mechanically repeated conclusion'}


def test_observed_unsolved_twenty_symbol_problem_is_flagged():
    deck=Deck(lecture_title='Ақпарат мөлшері',language='kk',keywords=['ақпарат'],slides=[
        Slide(title='Ақпарат мөлшері',layout='title',source_timestamps=[1]),
        Slide(title='Алфавит мысалы',bullets=['Жиырма символдан тұратын хабар қандай ақпарат мөлшерін көрсетеді дейді енді жиырма'],claim_ids=[1],source_timestamps=[1])])
    assert any(i['reason']=='unfinished calculation' for i in editorial_gate(deck)['issues'])


def test_lecture_worked_example_requires_explicit_roles_and_calculates():
    from app.models.claims import AtomicClaim
    from app.models.content import VerifiedLecture,KnowledgeCitation
    from app.services.education import lecture_alphabet_example
    quote='жиырма символдан тұратын хабар алпыс төрт символдық алфавиттің әріптерімен жазылған'
    claim=AtomicClaim(id=1,text='Жиырма символдан тұратын хабар алпыс төрт символдық алфавитпен жазылған.',topic='Алфавит есебі',kind='example',source_ids=[0],source_quotes=[quote],source_timestamps=[865.94])
    content=VerifiedLecture(language='kk',concepts=[],claims=[claim],excluded_segments=[])
    citation=KnowledgeCitation(source_id='information',title='Source',url='https://example.org',snapshot_sha256='abc',excerpt='Binary coding',license='test')
    example=lecture_alphabet_example(content,citation,'kk')
    assert example and '20 × 6 = 120 бит' in example.formula and '865.94' in example.verification
    content.claims[0].source_quotes=['жиырма және алпыс төрт символ айтылды']
    assert lecture_alphabet_example(content,citation,'kk') is None


def test_critic_number_view_disambiguates_without_changing_stored_text():
    from app.services.academic_writing import critic_number_view
    original='Орыс алфавиті отыз үш символдан, ағылшын алфавиті жиырма алты символдан тұрады.'
    assert critic_number_view(original)=='Орыс алфавиті 33 символдан, ағылшын алфавиті 26 символдан тұрады.'
    assert critic_number_view('бір де бес килобайт')=='бір де бес килобайт'
    assert critic_number_view('мың жиырма төртке көбейтеміз')=='1024-ке көбейтеміз'
    assert 'отыз үш' in original


def test_writer_does_not_invent_case_sensitive_variables():
    import pytest
    from app.services.academic_writing import check_symbol_case
    with pytest.raises(ValueError,match='upper and lower'):
        check_symbol_case('K алфавиттегі символ саны; k мәтіндегі символ саны.',
                          'к дегеніміз мәтіндегі символ саны алфавиттегі символдар саны н')
    check_symbol_case('K және k екі түрлі айнымалы.', 'K және k белгіленген')


def test_binary_example_requires_size_power_and_matching_bit_count():
    from app.services.academic_writing import recover_binary_example,verify_binary_example_math
    from app.models.schemas import Transcript,Segment
    transcript=Transcript(language='kk',model='fixture',device='fixture',segments=[
        Segment(start=0,end=1,text='Қуаттылық н тең алпыс төрт.'),
        Segment(start=2,end=3,text='Екінің алты дәрежесі алпыс төрт алфавит.'),
        Segment(start=4,end=5,text='Бір символ алты бит алады.')])
    result=recover_binary_example(transcript,[0,1,2],7)
    assert result and result.source_ids==[0,1,2] and '64' in result.text and '6 бит' in result.text
    assert verify_binary_example_math(result)
    result.text=result.text.replace('6 бит','5 бит')
    assert not verify_binary_example_math(result)
    transcript.segments[2].text='Бір символ бір бит алады.'
    assert recover_binary_example(transcript,[0,1,2],7) is None


def test_writer_retries_changed_number_and_records_both_outcomes(monkeypatch,tmp_path):
    import json
    from app.models.claims import AtomicClaim
    from app.models.content import VerifiedLecture,Review
    from app.services import academic_writing as writer
    from app.services.slide_critic import CriticDecisions
    originals=['A matrix has 33 rows.','A matrix has 26 columns.','A matrix has 5 elements.']
    claims=[AtomicClaim(id=i,text=t,topic='Matrix',kind='property',source_ids=[i],source_quotes=[t],source_timestamps=[i]) for i,t in enumerate(originals)]
    content=VerifiedLecture(language='en',concepts=[],claims=claims,excluded_segments=[])
    def request(schema,prompt,validator,**kwargs):
        if schema is writer.WrittenBatch:
            if 'previous draft failed' in prompt:
                result=writer.WrittenBatch(claims=[dict(claim_id=0,text=originals[0])])
            else:
                result=writer.WrittenBatch(claims=[dict(claim_id=i,text=('A matrix has 13 rows.' if i==0 else t)) for i,t in enumerate(originals)])
        else:
            assert schema is CriticDecisions
            ids=kwargs['format_schema']['$defs']['CriticDecision']['properties']['item_id']['enum']
            result=CriticDecisions(decisions=[dict(item_id=i,verdict='clear',reason='') for i in ids])
        validator(result)
        return result
    monkeypatch.setattr(writer.llm,'request_json',request)
    monkeypatch.setattr(writer.llm,'review_claims',lambda *args,**kwargs:Review(issues=[]))
    output=writer.write_claims(content,None,tmp_path)
    audit=json.loads((tmp_path/'academic-writing.json').read_text(encoding='utf8'))
    assert output.claims[0].text==originals[0]
    assert audit['repairs'][0]['draft']=='A matrix has 13 rows.'
    assert audit['repairs'][0]['decision']=='accepted'
def test_core_definition_loss_is_detected_inside_covered_time_window():
    from app.models.claims import AtomicClaim
    from app.models.content import VerifiedLecture
    from app.services.academic_writing import missing_core_sources
    claims=[AtomicClaim(id=i,text=text,topic='Information',kind=kind,source_ids=[i],
                        source_quotes=[text],source_timestamps=[i]) for i,text,kind in [
        (0,'An alphabet is a finite set of symbols.','definition'),
        (1,'A message has twenty symbols in this example.','example'),
        (2,'The number of distinct symbols is its cardinality.','definition')]]
    original=VerifiedLecture(language='en',claims=claims,concepts=[],excluded_segments=[])
    retained=original.model_copy(update={'claims':claims[1:]})
    assert missing_core_sources(original,retained)==[0]

