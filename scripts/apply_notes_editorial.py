"""Apply an explicit source-bound editorial edition, separately from generated notes.

No inference, ASR, downloads, slide changes or automatic approval of model output.
The input file is the reviewable editorial text and exact paragraph source IDs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from uuid import UUID

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.models.schemas import Transcript
from app.models.content import VerifiedLecture,EducationalContent
from app.services import academic_notes,study


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('edition',type=Path)
    parser.add_argument('--report',type=Path,required=True)
    args=parser.parse_args()
    edition=json.loads(args.edition.read_text(encoding='utf8'))
    job_id=str(UUID(edition['job_id']));directory=storage.folder(job_id)
    with storage.single_instance():
        if storage.get(job_id)['status'] in storage.ACTIVE:raise SystemExit('Project is active')
        result=json.loads((directory/'result.json').read_text(encoding='utf8'))
        transcript=Transcript.model_validate(result['transcript'])
        content=VerifiedLecture.model_validate(result.get('notes_source_content') or result['verified_content'])
        education=EducationalContent.model_validate(result.get('notes_education') or result['educational_content'])
        if edition['source_sha256']!=academic_notes.digest(transcript.model_dump()) or edition['content_sha256']!=academic_notes.digest(content.model_dump()):
            raise ValueError('Editorial edition belongs to different saved sources')
        protected=['original-transcript.json','manual-transcript.json','asr-output.json','presentation.pptx']
        hashes=lambda:{n:hashlib.sha256((directory/n).read_bytes()).hexdigest() for n in protected}
        before=hashes()
        notes=study.from_verified(content,transcript,education,result['deck']['lecture_title'])
        supplements=[s for s in notes['sections'] if s['origin']=='supplement']
        sections=[]
        for item in edition['sections']:
            value=academic_notes.NotesSection.model_validate(item if 'origin' not in item else {k:v for k,v in item.items() if k!='origin'})
            source={i:transcript.segments[i].text for p in value.paragraphs for i in p.source_ids}
            academic_notes.validate_section(value,source,transcript.language)
            ids=sorted(source)
            sections.append(dict(title=value.title,origin=item.get('origin','lecture'),text=[p.text for p in value.paragraphs],
                paragraph_source_ids=[p.source_ids for p in value.paragraphs],
                source_timestamps=[transcript.segments[i].start for i in ids],
                source_excerpts=[transcript.segments[i].text for i in ids],citations=[],formula='',matrix=[],result_matrix=[]))
        contexts=set(edition['context_only_source_ids']);uncertain=set(edition['uncertain_source_ids'])
        cited={i for s in sections for group in s['paragraph_source_ids'] for i in group}
        if cited&contexts or cited&uncertain:raise ValueError('Editorial classification overlaps cited explanations')
        if cited|contexts|uncertain != set(range(len(transcript.segments))):
            raise ValueError('Every source segment needs an explicit coverage classification')
        if uncertain!={i for i,s in enumerate(transcript.segments) if s.needs_review}:
            raise ValueError('Uncertain source inventory changed')
        limitations=[dict(text=s['text'],source_ids=s['source_ids'],
            source_timestamps=[transcript.segments[i].start for i in s['source_ids']]) for s in edition['source_limitations']]
        coverage=dict(status='passed',method='source_by_source_editorial_review',
            total_source_segments=len(transcript.segments),educational_source_ids=sorted(cited),
            context_only_source_ids=sorted(contexts),uncertain_source_ids=sorted(uncertain),
            context_explanations=edition.get('context_notes',{}),
            missing_source_ids=[],empty_sections=[],source_start=transcript.segments[0].start,
            source_end=transcript.segments[-1].end,
            sections=[dict(title=s['title'],origin=s['origin'],source_ids=sorted({i for ids in s['paragraph_source_ids'] for i in ids}),
                words=sum(len(t.split()) for t in s['text']),characters=sum(len(t) for t in s['text'])) for s in sections],
            limitation='Editorial comparison of this saved lecture, with exact numeric/formula guards. '
                'Not an autonomous semantic-model pass, not an independent ASR accuracy measurement.')
        notes.update(sections=sections+supplements,origin='deep_academic_notes',status='source_checked',notes_quality='passed',
            review_method='editorial_source_review',source_sha256=edition['source_sha256'],content_sha256=edition['content_sha256'],
            coverage=coverage,source_limitations=limitations,editorial_input_sha256=hashlib.sha256(args.edition.read_bytes()).hexdigest(),
            scope='Алфавиттік тәсілмен ақпарат көлемін есептеу туралы дәріс конспектісі. Дәріс түсіндірмелері, оқу қосымшалары және дереккөзге редакторлық ескертулер бөлек белгіленген.')
        notes.pop('key',None);notes['key']=academic_notes.digest(notes)
        academic_notes.validate_saved(notes,content,transcript,education)
        # The unedited model edition and its rejection diagnostics remain available.
        previous=directory/'generated-notes-before-editorial.json'
        if not previous.exists():previous.write_bytes((directory/'academic-notes.json').read_bytes())
        storage.write_json(directory/'manual-notes.json',notes)
        storage.write_json(directory/'academic-notes.json',notes)
        storage.write_json(directory/'verified-notes.json',notes)
        storage.write_json(directory/'notes-editorial-coverage.json',coverage)
        result.update(notes=notes,notes_stale=False,notes_source_content=content.model_dump(),notes_education=education.model_dump())
        result.pop('notes_error',None)
        storage.write_json(directory/'result.json',result)
        study.bundle(directory,result)
        study.write_docx(notes,directory/'notes.docx')
        after=hashes()
        if before!=after:raise RuntimeError('Protected sources or presentation changed')
        report=dict(status='editorially_source_checked',method=edition['method'],docx=str(directory/'notes.docx'),
            sections=len(notes['sections']),lecture_sections=sum(s['origin']=='lecture' for s in notes['sections']),
            source_notes=sum(s['origin']=='source_note' for s in notes['sections']),supplements=len(supplements),
            words=sum(len(t.split()) for s in notes['sections'] for t in s['text']),
            characters=sum(len(t) for s in notes['sections'] for t in s['text']),coverage=coverage,
            protected_before=before,protected_after=after,protected_unchanged=before==after,
            automatic_semantic_acceptance=False)
        storage.write_json(args.report,report)
        print(json.dumps(report,ensure_ascii=True,indent=2))


if __name__=='__main__':main()
