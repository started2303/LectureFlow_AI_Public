"""Prepare an isolated, unapproved scientific revision without inference."""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from uuid import UUID

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from app.models.content import VerifiedLecture,SourceLimitation
from app.models.schemas import Transcript
from app.services.lecture_coverage import analyze
from app.services.slide_critic import formal_matrix_error,formal_sentences
from app.services.source_disposition import note_sections

TARGETS=(24,27,28,57,58)
EXPECTED_TARGETS={
    24:([42],'принцип вам понятен'),
    27:([85],'Четвертое и пятое свойства это ассоциативность относительно умножения'),
    28:([86],'Эти пять свойств такие же, как и для обычных чисел'),
    57:([98],'Также можно выносить число λ за скобки.'),
    58:([101],'То же самое касается относительно умножения.'),
}
CORRECTION=('Транспонирование произведения двух матриц равно произведению '
    'транспонированных матриц, взятых в обратном порядке.')


def build_revision(result):
    """Keep originals; proposals and source corrections never become claims."""
    transcript=Transcript.model_validate(result['transcript'])
    content=VerifiedLecture.model_validate(result['notes_source_content'])
    canonical={c.id:c for c in content.claims if c.duplicate_of is None}
    if len(canonical)!=54 or len(transcript.segments)!=104:
        raise ValueError('This targeted revision requires the saved 54-claim, 104-segment lecture')
    if not set(TARGETS)<=set(canonical):raise ValueError('Expected disputed claims are absent')
    for claim_id,(ids,text) in EXPECTED_TARGETS.items():
        if canonical[claim_id].source_ids!=ids or canonical[claim_id].text!=text:
            raise ValueError('This targeted revision does not match the saved lecture claims')
    for claim in content.claims:
        if not len(claim.source_ids)==len(claim.source_quotes)==len(claim.source_timestamps):
            raise ValueError('Original claim provenance is incomplete')
        for source,quote,at in zip(claim.source_ids,claim.source_quotes,claim.source_timestamps):
            if not 0<=source<len(transcript.segments):raise ValueError('Unknown original source ID')
            segment=transcript.segments[source]
            if segment.needs_review or segment.text!=quote or segment.start!=at:
                raise ValueError('Original source quote or timestamp does not match the transcript')
    originals={str(i):canonical[i].model_dump() for i in TARGETS}
    source_ids=sorted({42,*range(76,87),*range(92,104)})
    context=[dict(source_id=i,**transcript.segments[i].model_dump()) for i in source_ids]
    candidates=[
        dict(candidate_id='27-scalar',original_claim_id=27,source_ids=[85],frame_identity='410s:4',
            text='Числовой множитель при умножении матриц можно отнести к первому или второму сомножителю.',
            formula='lambda (AB) = (lambda A) B = A (lambda B)',origin='visual_bound_lecture_candidate'),
        dict(candidate_id='27-associative',original_claim_id=27,source_ids=[85],frame_identity='410s:5',
            text='Умножение матриц ассоциативно: группировку трёх множителей можно менять, сохраняя их порядок.',
            formula='A (BC) = (AB) C',origin='visual_bound_lecture_candidate'),
        dict(candidate_id='28-scoped',original_claim_id=28,source_ids=[86],
            context_source_ids=[80,81,82,83,84,85],frame_identity='410s:1-5',
            text='У перечисленных свойств сложения матриц, умножения на число и ассоциативности произведения есть аналоги для обычных чисел.',
            formula='',origin='scoped_context_candidate'),
        dict(candidate_id='57-explicit',original_claim_id=57,source_ids=[98],
            context_source_ids=[76,77,78,79,96],frame_identity='490s:9',
            text='Транспонирование произведения числа на матрицу равно произведению этого числа на транспонированную матрицу.',
            formula='(lambda A)^T = lambda A^T',origin='visual_bound_lecture_candidate'),
        dict(candidate_id='58-correction',original_claim_id=58,source_ids=[101],frame_identity='490s:11',
            text=CORRECTION,formula='(AB)^T = B^T A^T',origin='separate_mathematical_correction'),
    ]
    for item in candidates:
        item.setdefault('context_source_ids',[])
        item.update(status='needs_review',accepted=False,
            source_quotes=[transcript.segments[i].text for i in item['source_ids']],
            source_timestamps=[transcript.segments[i].start for i in item['source_ids']],
            context_quotes=[transcript.segments[i].text for i in item['context_source_ids']],
            mathematical_scope='Ordinary transpose over a commutative scalar field; all matrix products and sums must have compatible dimensions.')
    candidates[-1]['source_ids_role']='Location of the source error, not source support for the correction'
    # A mathematical correction is not entailed by the incorrect source.
    # Only the ordinary lecture proposals belong in the source review batch.
    visual_text={
        '27-scalar':'4) lambda (AB) = (lambda A) B = A (lambda B)',
        '27-associative':'5) A (BC) = (AB) C',
        '28-scoped':'1) A+B=B+A; 2) (A+B)+C=A+(B+C); 3) lambda(A+B)=lambda A+lambda B; '
            '4) lambda(AB)=(lambda A)B=A(lambda B); 5) A(BC)=(AB)C',
        '57-explicit':'9) (lambda A) prime = lambda (A prime)',
    }
    source_items=[];science_items=[]
    for index,item in enumerate(candidates):
        if item['origin']!='separate_mathematical_correction':
            source_items.append(dict(item_id=index,claim=item['text'],
                evidence=item['source_quotes']+item['context_quotes']+[
                    'VISUAL TRANSCRIPTION (must be independently confirmed before review): '+visual_text[item['candidate_id']]]))
            science_items.append(dict(item_id=index,text=item['text'],risk_reasons=['targeted_scientific_revision'],
                source_context=item['source_quotes']+item['context_quotes']))
    science_items.append(dict(item_id=5,text=canonical[24].text,risk_reasons=['academic_content_classification'],
        source_context=canonical[24].source_quotes))
    def limitation(kind,ids,reason,correction=''):
        return SourceLimitation(kind=kind,source_ids=ids,source_quotes=[transcript.segments[i].text for i in ids],
            source_timestamps=[transcript.segments[i].start for i in ids],reason=reason,
            correction=correction,evidence_needed='reviewed_visual_and_source_binding')
    limits=[
        limitation('requires_visual_context',[42],
            'The audience address carries no assertion; the same segment also contains an unfinished numerical continuation. '
            'Do not classify the whole segment as noneducational or silently mark it covered.'),
        limitation('requires_visual_context',[85],
            'The spoken umbrella label does not distinguish the scalar compatibility and matrix associativity formulas.'),
        limitation('requires_visual_context',[98],
            'The scalar/transposition operation is supplied by the board, not explicitly named in the speech.'),
        limitation('source_inaccuracy',[101],
            'Persistent board identity 11 is (AB) prime = A prime B prime, without a commuting restriction; '
            'speech 99-101 offers no reversal qualification. The mathematical correction is separate from the source.',CORRECTION),
    ]
    def experiment(claim_id,limit=None):
        # Include duplicate occurrences in the disposition, not orphan claims.
        removed=[c for c in content.claims if c.id==claim_id or c.duplicate_of==claim_id]
        revised=content.model_copy(deep=True)
        revised.claims=[c for c in revised.claims if c.id not in {r.id for r in removed}]
        if limit:revised.source_limitations.append(limit)
        report=analyze(revised,transcript)
        primary=set(canonical[claim_id].source_ids)
        return dict(status='needs_review',removed_from_simulated_claims=[c.id for c in removed],
            original_claims_preserved=[c.model_dump() for c in removed],
            relevant_units=[u for u in report['units'] if primary&set(u['source_ids'])],
            pending_context_units=[u for u in report['units'] if {99,100}&set(u['source_ids'])],
            missing_units=report['missing_units'],missing_source_ids=report['missing_source_ids'],
            coverage_status=report['status'])
    preview=content.model_copy(deep=True)
    preview.source_limitations=[limits[-1]]
    error_interpretation='Транспонирование произведения двух матриц равно произведению транспонированных матриц.'
    revision=dict(status='needs_review',application_allowed=False,scientific_status_changed=False,
        canonical_claim_count=len(canonical),original_registry=[c.model_dump() for c in content.claims],
        disputed_originals=originals,context=context,candidates=candidates,
        findings={
            '24':'Non-academic phrase; educational numerical context of source 42 must remain explicit and unresolved.',
            '27':'An underspecified umbrella description, not proof that associativity itself is false. '
                'Board properties 4 and 5 distinguish mixed scalar/matrix associativity from matrix associativity.',
            '28':'The first five listed identities do have scalar analogues for compatible matrix dimensions. '
                'The reference is contextually defensible; it must not be widened to all properties, especially commutativity of multiplication.',
            '57':'The intended property is scalar compatibility with ordinary transposition, '
                'not conjugate transposition. Visual binding is required for the explicit wording.',
            '58':'Source inaccuracy confirmed for the displayed general identity: same order on board, '
                'no commuting or other special-case restriction, no correction before the farewell. Keep original and correction distinct.'},
        mathematical_explanation=dict(
            notation='Source 76-79 identifies prime as ordinary transpose, not conjugate transpose.',
            compatible_dimensions='A has m rows and n columns, B has n rows and p columns. B^T A^T has p rows and m columns.',
            entry_proof='[(AB)^T]_(i,j) = sum_k A_(j,k) B_(k,i) = sum_k B_(k,i) A_(j,k) = [B^T A^T]_(i,j).',
            special_cases='Same-order transposes can agree for commuting square matrices; no such restriction is stated in the source. Symmetry alone does not guarantee commutativity.',
            attribution='Independent mathematical explanation; never attributed as the lecturer\'s verbatim wording.'),
        proposed_source_limitations=[item.model_dump() for item in limits],
        visual_transcription_candidates=[dict(candidate_id=key,text=value,status='needs_review',
            frame_identity=next(item['frame_identity'] for item in candidates if item['candidate_id']==key))
            for key,value in visual_text.items()]+[
                dict(candidate_id='58-original-board',text="11) (AB)' = A' B'",status='needs_review',
                    frame_identity='490s:11',role='original_source_statement_not_a_corrected_lecture_claim'),
                dict(candidate_id='99-100-sum-board',text="10) (A+B)' = A' + B'",status='needs_review',
                    frame_identity='490s:10',role='context_only_until_source_binding_accepted')],
        correction_preview=note_sections(preview,transcript),
        deterministic_checks=dict(wrong_order=formal_matrix_error(error_interpretation),
            reversed_order=formal_sentences(CORRECTION),
            scope='Formal correctness of the correction, not source entailment or export approval'),
        coverage_experiments=dict(remove_24_without_disposition=experiment(24),
            remove_24_with_proposed_visual_disposition=experiment(24,limits[0]),
            remove_58_with_proposed_source_inaccuracy=experiment(58,limits[-1])),
        source_review_blocked_until_visual_transcriptions_confirmed=True,
        acceptance_routes=dict(
            lecture_candidates='Confirm hashed visual transcriptions, source entailment, then independent scientific critic.',
            mathematical_correction='Existing closed transpose_product formal proof; separate source_inaccuracy note, never a lecture claim.',
            audience_address='Classify claim 24 independently; preserve occurrence 25 and source 42 numerical remainder in explicit visual-context coverage.',
            export='No automatic acceptance; revised content/notes/provenance and all slide gates must be checked separately.'),
        review_requests=dict(source_review=source_items,scientific_review=science_items,
            source_purpose='Check only entailment by the cited speech and separately confirmed visual transcription. '
                'Reject unsupported additional conditions. Do not treat a mathematical correction as a quotation of the lecturer.'),
        pending_context_source_ids=[99,100],verified_export_allowed=False)
    return revision


PROCEDURE='''# Адресная научная ревизия V16.3

Этот пакет не применён к исходному заданию. Все предложения имеют needs_review.
Original registry и точные цитаты сохранены в revision.json; исправление 58
содержится отдельно в candidates и correction_preview как source_note.

1. Сверить визуальные транскрипции формул с сохранёнными кадрами и их SHA-256.
   Это обязательная source-проверка: текстовый Qwen не проверяет пиксели.
   Штрих означает обычное транспонирование по источникам 76–79, не сопряжение.
2. Только после отдельного разрешения на локальный inference и завершения шага 1
   запустить два существующих gate API на подготовленных payloads:

```python
payload = revision['review_requests']
source = llm.review_claims(payload['source_review'], payload['source_purpose'],
    scientific=False, model=settings.verification_model)
science = slide_critic.review_scientific(payload['scientific_review'],
    settings.scientific_critic_model or settings.verification_model)
```

   Source proposals и scientific items разбиваются по штатным пределам
   длины/числа элементов. Число source batches вычислено в revision.json;
   critic items помещаются в один batch. Повторы остаются по штатным правилам
   (до 3 попыток на source batch и до 2 на critic batch).
   Записать ответы и provenance в НОВУЮ папку с llm audit и обычным локальным
   budget/session context. Не запускать ASR, notes generation или pipeline.
   Correction 58 намеренно отсутствует в source_review: ошибочная речь
   не доказывает правильную формулу. Формальное правило проверяет математику
   поправки, поэтому отдельный Qwen-вызов для повторного доказательства этого
   закона не нужен; correction 58 отсутствует и в scientific_review.
   Это не превращает математическую поправку в lecture claim.
3. Ни clear, ни supported не назначают VERIFIED пакету. Подготовить отдельную
   content revision с решениями по каждому оригинальному claim и occurrence.
   Для 24 оставить исходный транскрипт и occurrence 25 в аудите. Source 42
   с неполной числовой последовательностью нельзя целиком исключать из coverage;
   предложенный requires_visual_context сохраняет её как непроверенный фрагмент.
   Для 58 использовать SourceLimitation(source_inaccuracy) с оригинальной
   цитатой и отдельным correction после принятия source-решения. Units 99–100
   не становятся covered автоматически.
4. Повторить source binding, ordinary numeric/formula/vocabulary guards,
   academic_notes.validate_saved и notes coverage для затронутой ревизии.
   Старые notes/checkpoints нельзя объявить совместимыми с изменённым content
   по одному совпадению имён файлов. Требуемые source_note должны сохраниться.
5. Сформировать новый план из принятых claims и явных диагностик. Пройти
   научную/семантическую проверку заголовков, coverage, structural_quality,
   editorial_gate и design gates. Только после этого подключать принятый
   план к изолированному draft-run с новым DATA_DIR. needs_review по-прежнему
   запрещает VERIFIED export. Эта сессия не запускала ни один inference API.
'''


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def prepare_revision(source_data,job_id,output,frame_directory=None,*,quality_root=None):
    """Write a new package only, never overwrite a prior result or checkpoint."""
    source=Path(source_data).resolve();output=Path(output).resolve()
    quality=Path(quality_root or ROOT/'data/quality').resolve()
    directory=source/'jobs'/str(UUID(str(job_id)))
    if (not source.is_relative_to(quality) or not output.is_relative_to(quality)
            or output.is_relative_to(source) or source.is_relative_to(output)):
        raise ValueError('Use separate source and new output directories under data/quality')
    if output.exists():raise FileExistsError('Revision directory already exists; use a new folder')
    inputs={name:digest(directory/name) for name in (
        'result.json','input.mp4','original-transcript.json','academic-notes.json',
        'notes-coverage-report.json','notes-completion-state.json','content-cache.json','academic-cache.json',
        'visual-evidence/report.json')}
    original=(directory/'result.json').read_bytes()
    if hashlib.sha256(original).hexdigest()!=inputs['result.json']:
        raise RuntimeError('Source result changed before revision preparation')
    revision=build_revision(json.loads(original))
    visual=json.loads((directory/'visual-evidence/report.json').read_text(encoding='utf-8'))
    expected_frames={Path(frame['path']).name:frame['image_sha256'] for frame in visual['frames']}
    frame_sources=[]
    for name in ('frame-0020.jpg','frame-0024.jpg'):
        path=directory/'visual-evidence'/name
        actual=digest(path)
        if expected_frames.get(name)!=actual:raise ValueError('Saved visual evidence hash mismatch')
        frame_sources.append((path,name,actual))
    if frame_directory is not None:
        for at in (480,490,499,502):
            path=Path(frame_directory).resolve()/f'at-{at}.jpg'
            frame_sources.append((path,path.name,digest(path)))
    # This is the local source-review batch policy, not a new inference budget.
    batches=[];size=0;count=0
    for item in revision['review_requests']['source_review']:
        length=len(json.dumps(item,ensure_ascii=False))
        if count and (size+length>4500 or count>=8):batches.append(count);size=0;count=0
        count+=1;size+=length
    if count:batches.append(count)
    revision['review_request_estimate']=dict(source_batch_sizes=batches,
        critic_batch_sizes=[len(revision['review_requests']['scientific_review'])],
        first_attempt_calls=len(batches)+1,maximum_validation_attempts=3*len(batches)+2,
        scope='Estimate for these payloads with current gate batching; no inference executed')
    output.mkdir(parents=True,exist_ok=False)
    (output/'frames').mkdir()
    frames=[]
    for path,name,expected in frame_sources:
        target=output/'frames'/name
        with path.open('rb') as original_frame,target.open('xb') as copy:
            shutil.copyfileobj(original_frame,copy)
        if digest(target)!=expected:raise RuntimeError('Frame changed during snapshot')
        frames.append(dict(path='frames/'+name,source_path=str(path),sha256=expected,
            status='needs_review',method='saved_frame_snapshot',
            meaning='Visual provenance only; not an automatic verified mathematical claim'))
    revision['visual_evidence']=frames
    for candidate in revision['candidates']+revision['visual_transcription_candidates']:
        frame='frame-0020.jpg' if candidate['frame_identity'].startswith('410s:') else 'frame-0024.jpg'
        candidate['visual_reference']=dict(path='frames/'+frame,sha256=next(
            item['sha256'] for item in frames if item['path']=='frames/'+frame),status='needs_review')
    def write(name,value):
        text=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,indent=2)+'\n'
        with (output/name).open('x',encoding='utf-8') as stream:stream.write(text)
    write('revision.json',revision)
    write('REVIEW_PROCEDURE.md',PROCEDURE)
    if any(digest(directory/name)!=expected for name,expected in inputs.items()):
        raise RuntimeError('Source inputs changed during revision preparation')
    if any(digest(path)!=expected for path,_,expected in frame_sources):
        raise RuntimeError('Source frames changed during revision preparation')
    write('manifest.json',dict(source_directory=str(directory),input_sha256=inputs,
        inspected_frames=frames,source_inputs_unchanged=True,inference_calls=0,
        script_sha256=digest(Path(__file__)),revision_sha256=digest(output/'revision.json')))
    return revision


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job_id',type=UUID)
    parser.add_argument('--source-data',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--frame-directory',type=Path,
        help='Existing exact-time frames at 480,490,499,502s to copy without inference')
    args=parser.parse_args()
    revision=prepare_revision(args.source_data,args.job_id,args.output,args.frame_directory)
    print(json.dumps(dict(status=revision['status'],original_claims=revision['canonical_claim_count'],
        disputed_claims=list(TARGETS),candidates=len(revision['candidates']),inference_calls=0)))


if __name__=='__main__':main()
