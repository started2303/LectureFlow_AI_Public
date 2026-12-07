"""Offline grouping checks; no model or presentation export is invoked."""
import json
from pathlib import Path

import pytest

from app.models.claims import AtomicClaim
from app.models.content import VerifiedLecture
from app.models.schemas import Transcript,Segment
from app.services import atomic_content as engine
from app.services.presentation_design import group_claims_by_evidence
from scripts.audit_saved_presentation_plan import inspect_saved_plan,inspect_candidate_gates


ROOT=Path(__file__).resolve().parents[1]
SAVED=ROOT/'data/quality/v163-draft-pptx-resume-20261107-v5/data'
JOB='4241de8b-cdfc-40a2-9eef-39be9c49bae8'
CURATED=ROOT/'data/quality/v163-slide-plan-audit-20261108/v5-curated-group-ids.json'


def claim(i,text,topic,source,kind='property'):
    return AtomicClaim(id=i,text=text,topic=topic,kind=kind,source_ids=[source],
        source_timestamps=[float(source)],source_quotes=[text])


@pytest.mark.parametrize(('topic','first','second','unrelated'),[
    ('Умножение матриц','Первая строка матрицы умножается на первый столбец.',
     'Произведения элементов матрицы затем складываются.','Вектор задаёт направление в пространстве.'),
    ('Алгоритм сортировки','Алгоритм сортировки сравнивает соседние элементы.',
     'Алгоритм сортировки меняет элементы местами.','База данных хранит таблицы пользователей.'),
    ('История Казахстана','История Казахстана включает период независимости.',
     'Период независимости Казахстана связан с государственными реформами.',
     'Химическая реакция выделяет теплоту.'),
    ('Закон сохранения энергии','Энергия тела меняется при совершении работы.',
     'Работа тела связана с изменением его энергии.',
     'Химический раствор содержит соль.'),
    ('Химическая реакция','Химическая реакция образует новые вещества.',
     'Продукты химической реакции сохраняют атомы элементов.',
     'Исторический источник описывает событие.'),
])
def test_related_claims_group_before_titles_across_subjects(topic,first,second,unrelated):
    claims={c.id:c for c in [claim(0,first,topic,0),claim(1,second,topic,1),
        claim(2,unrelated,'Отдельная тема',2)]}
    texts={i:c.text for i,c in claims.items()}
    sources={i:c.source_ids for i,c in claims.items()}
    groups=group_claims_by_evidence(claims,texts,sources)
    assert groups==[[0,1],[2]]
    check=engine.claim_group_preflight(groups,claims,texts,sources)
    assert check['missing_claim_ids']==check['duplicate_claim_ids']==[]
    assert check['groups'][0]['source_ids']==[0,1]
    assert check['groups'][0]['source_timestamps']==[0.0,1.0]
    assert [texts[i] for group in groups for i in group]==[first,second,unrelated]


def test_group_preflight_rejects_loss_duplication_and_excess_capacity():
    claims={i:claim(i,f'Claim number {i} has independently cited content.',
        'Repeated topic',i) for i in range(6)}
    texts={i:c.text for i,c in claims.items()}
    sources={i:c.source_ids for i,c in claims.items()}
    result=engine.claim_group_preflight([[0,1,1,2,3],[4]],claims,texts,sources)
    assert result['missing_claim_ids']==[5]
    assert result['duplicate_claim_ids']==[1]
    assert result['over_capacity_groups']==[0]


def test_reviewed_unit_does_not_invalidate_an_independently_verified_source():
    claims={0:claim(0,'The matrix product has been computed.', 'Matrix product',61),
        1:claim(1,'The matrix dimensions will be examined.', 'Matrix dimensions',63)}
    texts={i:c.text for i,c in claims.items()}
    sources={i:c.source_ids for i,c in claims.items()}
    dispositions=[{'status':'needs_review','source_ids':[61,100]}]
    units=[{'source_ids':[63],'context_source_ids':[61]},
        {'source_ids':[63],'context_source_ids':[100]}]
    result=engine.claim_group_preflight([[0],[1]],claims,texts,sources,dispositions,units)
    assert result['anaphoric_claims_with_unreviewed_context']==[dict(
        claim_id=1,source_ids=[63],preceding_needs_review_source_ids=[100],text=texts[1])]


def saved():
    if not (SAVED/'jobs'/JOB/'result.json').is_file():
        pytest.skip('Local saved v5 job is unavailable')
    return json.loads((SAVED/'jobs'/JOB/'result.json').read_text(encoding='utf-8'))


def test_saved_v5_grouping_preserves_every_claim_and_flags_unreviewed_antecedent():
    result=saved()
    report=inspect_saved_plan(SAVED,JOB)['proposed_grouping']
    content=VerifiedLecture.model_validate(result['notes_source_content'])
    transcript=Transcript.model_validate(result['transcript'])
    canonical={c.id:c for c in content.claims if c.duplicate_of is None}
    assigned=[i for group in report['groups'] for i in group['claim_ids']]
    assert len(canonical)==54 and sorted(assigned)==sorted(canonical)
    assert report['group_count']==30
    assert report['group_claim_counts']==[len(group['claim_ids']) for group in report['groups']]
    assert report['missing_claim_ids']==report['duplicate_claim_ids']==report['over_capacity_groups']==[]
    assert len(report['blocked_claim_ids'])==11
    assert 58 in report['blocked_claim_ids']
    assert report['anaphoric_claims_with_unreviewed_context']==[dict(
        claim_id=58,source_ids=[101],preceding_needs_review_source_ids=[99,100],
        text=canonical[58].text)]
    for group in report['groups']:
        items=[canonical[i] for i in group['claim_ids']]
        assert group['source_ids']==sorted({s for c in items for s in engine.presentation_sources(c,content.claims)})
        assert group['source_timestamps']==[transcript.segments[i].start for i in group['source_ids']]
        assert group['claim_source_timestamps']==sorted({t for c in items for t in c.source_timestamps})
        assert group['saved_topics']==list(dict.fromkeys(c.topic for c in items))


def test_saved_v5_blocks_before_any_title_model_call(monkeypatch):
    result=saved()
    content=VerifiedLecture.model_validate(result['notes_source_content'])
    transcript=Transcript.model_validate(result['transcript'])
    saved_reports={}
    monkeypatch.setattr(engine,'save',lambda name,value:saved_reports.setdefault(name,value))
    monkeypatch.setattr(engine.llm,'request_json',lambda *a,**k:pytest.fail('LLM request before grouping preflight'))
    with pytest.raises(ValueError,match='Evidence grouping needs review before headings'):
        engine.generate_deck(content,transcript,content.language)
    assert saved_reports['presentation-grouping-preflight.json']['blocked_claim_ids']


def test_curated_v5_candidate_is_complete_but_cannot_be_approved():
    result=saved()
    if not CURATED.is_file():pytest.skip('Local curated plan is unavailable')
    report=inspect_saved_plan(SAVED,JOB,CURATED)['curated_grouping']
    content=VerifiedLecture.model_validate(result['notes_source_content'])
    transcript=Transcript.model_validate(result['transcript'])
    canonical={c.id:c for c in content.claims if c.duplicate_of is None}
    assigned=[i for group in report['groups'] for i in group['claim_ids']]
    assert report['group_count']==26
    assert sorted(assigned)==sorted(canonical)
    assert report['missing_claim_ids']==report['duplicate_claim_ids']==report['over_capacity_groups']==[]
    assert report['blocked_claim_ids']==[2,21,24,27,39,56,57,58]
    assert len(report['possible_sparse_text_groups'])==12
    assert report['status']=='offline_candidate_requires_heading_scientific_editorial_design_gates'
    assert report['editorial_preview_on_unchanged_bullets']['status']=='needs_review'
    assert len(report['editorial_preview_on_unchanged_bullets']['issues'])==8
    assert {item['reason'] for item in report['editorial_preview_on_unchanged_bullets']['issues']}=={
        'isolated short assertion needs grouping'}
    for group in report['groups']:
        assert group['source_timestamps']==[transcript.segments[i].start for i in group['source_ids']]
        assert all(not ref['needs_review'] for ref in group['source_refs'])
        assert [detail['text'] for detail in group['claim_details']]==[
            canonical[i].text for i in group['claim_ids']]


def test_curated_v5_merges_only_cited_continuations():
    if not CURATED.is_file():pytest.skip('Local curated plan is unavailable')
    groups=json.loads(CURATED.read_text(encoding='utf-8'))['groups']
    assert [32,33] in groups
    assert [36,34,38,37] in groups
    assert [14,15,43] in groups
    assert [16,45,44] in groups
    assert [58] in groups
    result=saved()
    claims={c['id']:c for c in result['notes_source_content']['claims'] if c['duplicate_of'] is None}
    assert not set(claims[58]['source_ids']) & set(
        source for i in (56,57) for source in claims[i]['source_ids'])
    assert [d['source_ids'] for d in result['notes_source_content']['review_dispositions']
        if set(d['source_ids']) & {99,100}]==[[99],[100]]


def test_curated_plan_with_missing_claim_is_rejected(tmp_path):
    saved()
    if not CURATED.is_file():pytest.skip('Local curated plan is unavailable')
    value=json.loads(CURATED.read_text(encoding='utf-8'))
    value['groups'][-1]=[]
    path=tmp_path/'invalid.json'
    path.write_text(json.dumps(value),encoding='utf-8')
    with pytest.raises(ValueError,match='loses, duplicates or overfills'):
        inspect_saved_plan(SAVED,JOB,path)


def test_existing_gates_accept_related_short_claims_as_one_complete_slide():
    rows=[
        'Матрицы обозначаются заглавными буквами и заключаются в скобки.',
        'Первый индекс элемента матрицы указывает на номер строки.',
        'Второй индекс элемента матрицы указывает на номер столбца.',
    ]
    claims={i:claim(i,text,'Обозначение матрицы',i) for i,text in enumerate(rows)}
    transcript=Transcript(language='ru',device='fixture',model='fixture',segments=[
        Segment(start=float(i),end=i+0.8,text=text) for i,text in enumerate(rows)])
    snapshot={i:c.model_dump() for i,c in claims.items()}
    report=inspect_candidate_gates([[0,1,2]],['Обозначение матрицы и её элементов'],claims,
        {i:c.text for i,c in claims.items()},{i:c.source_ids for i,c in claims.items()},transcript)
    assert report['heading_issues']==[]
    assert report['structural']['status']==report['editorial']['status']==report['plain_text_design']['status']=='passed'
    assert [item['claim_id'] for item in report['claim_checks']]==[0,1,2]
    assert all(item['scientific_status']=='not_reassessed' for item in report['claim_checks'])
    assert snapshot=={i:c.model_dump() for i,c in claims.items()}


def test_saved_readiness_plan_places_four_claims_but_preserves_scientific_blockers():
    saved()
    path=ROOT/'data/quality/v163-plan-readiness-20261108/group-plan.json'
    if not path.is_file():pytest.skip('Local reviewed plan is unavailable')
    report=inspect_saved_plan(SAVED,JOB,path)['curated_grouping']
    assert report['group_count']==22
    assert report['missing_claim_ids']==report['duplicate_claim_ids']==report['over_capacity_groups']==[]
    assert sum(report['group_claim_counts'])==54
    assert report['blocked_claim_ids']==[24,27,57,58]
    assert len(report['possible_sparse_text_groups'])==7
    groups=[item['claim_ids'] for item in report['groups']]
    assert [2,4,5,31] in groups and [6,21] in groups
    assert [32,33,39] in groups and [17,18,19,56] in groups
    gates=report['deterministic_gates']
    assert gates['heading_issues']==[] and gates['structural']['status']=='passed'
    assert gates['editorial']['status']=='needs_review' and len(gates['editorial']['issues'])==4
    assert gates['plain_text_design']['status']=='needs_review'
    assert report['anaphoric_claims_with_unreviewed_context'][0]['claim_id']==58
    assert report['status']!='VERIFIED'


def test_audit_refuses_plan_from_a_different_source_result(tmp_path):
    saved()
    value=json.loads(CURATED.read_text(encoding='utf-8'))
    value['source_result_sha256']='0'*64
    path=tmp_path/'stale.json'
    path.write_text(json.dumps(value),encoding='utf-8')
    with pytest.raises(ValueError,match='different saved result'):
        inspect_saved_plan(SAVED,JOB,path)


def test_claim58_same_order_interpretation_is_mathematically_unsafe():
    from app.services.slide_critic import formal_matrix_error
    candidate='Транспонирование произведения двух матриц равно произведению транспонированных матриц.'
    assert formal_matrix_error(candidate)['rule']=='transpose_product_order'
    transpose=lambda a:[list(row) for row in zip(*a)]
    multiply=lambda a,b:[[sum(x*y for x,y in zip(row,col)) for col in zip(*b)] for row in a]
    a=[[1,2],[0,1]];b=[[1,0],[3,1]]
    assert transpose(multiply(a,b))!=multiply(transpose(a),transpose(b))
    assert transpose(multiply(a,b))==multiply(transpose(b),transpose(a))
