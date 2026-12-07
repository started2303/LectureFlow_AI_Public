"""Real HTTP pipeline test. No mocks, no pre-written transcript injection."""
import argparse
import io
import hashlib
import json
import os
import sys
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

os.environ.pop('SSLKEYLOGFILE', None)


def save_report(path, report):
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')


def inspect_rejected_job(client, job_id, job):
    """Record actual failure evidence; a blocked download is not e2e success."""
    result_response=client.get(f'/api/jobs/{job_id}/result')
    result=result_response.json() if result_response.status_code==200 else {}
    segments=result.get('transcript',{}).get('segments',[])
    raw_response=client.get(f'/api/jobs/{job_id}/download/raw')
    pptx_response=client.get(f'/api/jobs/{job_id}/download/pptx')
    return dict(job_id=job_id,passed=False,status=job['status'],stage=job['stage'],
        error=job.get('error',''),segments=len(segments),
        needs_review_segments=sum(bool(s.get('needs_review')) for s in segments),
        raw_segments=len(result.get('raw_transcript',{}).get('segments',[])),
        cleaning_complete=result.get('cleaning_complete',False),
        raw_download_status=raw_response.status_code,pptx_download_status=pptx_response.status_code,
        quality=result.get('quality'))


def check_language_coverage(result):
    slides=result['deck']['slides']
    checked={row['slide_index'] for row in result['quality']['language_report'].get('slides',[])}
    expected={i for i,s in enumerate(slides) if not s.get('recap') and s['layout']!='references'}
    assert checked==expected,'Not every generated slide was language checked'
    accepted={b for s in slides if s.get('origin')=='lecture' and not s.get('recap') and s['layout'] not in {'title','references'} for b in s['bullets']}
    from app.services.endmatter import LABELS
    conclusion,heading,_=LABELS[result['deck']['language']]
    for slide in slides:
        if slide.get('recap'):
            assert slide['title']==conclusion and not slide.get('summary'),'Unverified recap prose'
            assert set(slide['bullets'])<=accepted,'Recap introduced text absent from language-checked assertions'
        if slide['layout']=='references':assert slide['title']==heading,'Unverified bibliography heading'


def inspect_draft(client,job_id,result):
    """Validate downloaded artifacts, never promote a draft to VERIFIED."""
    import fitz
    from app.services.draft_presentation import MARKER_NAME
    record=result.get('draft_presentation') or {}
    assert record.get('status')=='draft_needs_review' and record.get('verified') is False
    assert result.get('raw_transcript',{}).get('segments') and result.get('notes',{}).get('sections')
    files={}
    for kind in ('pptx','pdf'):
        response=client.get(f'/api/jobs/{job_id}/draft/{kind}');response.raise_for_status()
        assert response.headers.get('x-lectureflow-verification')=='draft-not-verified'
        assert hashlib.sha256(response.content).hexdigest()==record['files'][kind]['sha256']
        files[kind]=response.content
        assert client.get(f'/api/jobs/{job_id}/download/{kind}').status_code==409
    slides=Presentation(io.BytesIO(files['pptx'])).slides
    assert len(slides)>=3 and len(slides)==len(record['deck']['slides'])
    assert all(any(s.name==MARKER_NAME and 'DRAFT' in s.text for s in slide.shapes) for slide in slides)
    with fitz.open(stream=files['pdf'],filetype='pdf') as pdf:
        assert len(pdf)==len(slides) and all('DRAFT' in p.get_text() for p in pdf)
    assert record.get('render_report',{}).get('status')=='passed'
    return dict(passed=True,status='draft',verified=False,slides=len(slides),pdf_pages=len(slides),
        language=result['transcript']['language'],segments=len(result['transcript']['segments']),
        notes_quality=result['notes'].get('notes_quality'),downloads='DRAFT PPTX/PDF OK; VERIFIED blocked')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('video', type=Path, nargs='?')
    parser.add_argument('--job-id', help='Verify an existing real job, e.g. after regeneration')
    parser.add_argument('--language', default='kk', choices=['kk','ru','en','auto'])
    parser.add_argument('--presentation-language', default='kk', choices=['kk','ru','en','source'])
    parser.add_argument('--domain-hint',default='')
    parser.add_argument('--template',default='auto',choices=['auto','academic','scientific','premium','dark','mathematical','technology','swiss','university'])
    parser.add_argument('--url', default='http://127.0.0.1:8000')
    parser.add_argument('--timeout', type=int, default=7200)
    parser.add_argument('--report', type=Path, help='Save actual terminal checks, including quality rejection')
    parser.add_argument('--require-render',action='store_true',help='Require actual local PPTX rendering evidence')
    parser.add_argument('--require-deep-notes',action='store_true',help='Require detailed notes with all passages accepted')
    parser.add_argument('--draft',action='store_true',help='Request and verify explicitly unverified Draft artifacts')
    parser.add_argument('--verification-mode',choices=['full','quick_draft'],default='full',
                        help='Select server-side verification path; quick_draft requires --draft')
    args=parser.parse_args()
    if args.verification_mode=='quick_draft' and not args.draft:
        parser.error('quick_draft requires --draft')
    client_started=time.perf_counter()
    def timing(report,job):
        report.update(client_elapsed_seconds=round(time.perf_counter()-client_started,3),
            timing_scope='verification of existing job' if args.job_id else 'upload through terminal checks and downloads',
            asr_model=job.get('asr_model'),generator_model=job.get('llm_model'),
            verification_model=job.get('verification_model'),stage_durations=job.get('stage_durations',{}))
        return report
    with httpx.Client(base_url=args.url, timeout=httpx.Timeout(15,connect=5,write=120), trust_env=False) as client:
        if args.job_id:
            job_id=args.job_id
        else:
            if not args.video:parser.error('Provide a video path or --job-id')
            uploaded=time.monotonic()
            with args.video.open('rb') as video:
                response=client.post('/api/jobs',files={'file':(args.video.name,video,'video/mp4')},data={'speech_language':args.language,'presentation_language':args.presentation_language,'domain_hint':args.domain_hint,'template':args.template,'draft_on_gate_block':str(args.draft).lower(),'verification_mode':args.verification_mode})
            response.raise_for_status()
            job_id=response.json()['job_id']
            print('Upload accepted in',round(time.monotonic()-uploaded,3),'seconds',flush=True)
        print('Job:',job_id,flush=True)
        deadline=time.monotonic()+args.timeout
        last=None
        while time.monotonic()<deadline:
            try:
                response=client.get(f'/api/jobs/{job_id}');response.raise_for_status();job=response.json()
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                if isinstance(exc,httpx.HTTPStatusError) and exc.response.status_code<500:raise
                print('Status connection interrupted; retrying same job:',type(exc).__name__,flush=True)
                time.sleep(2)
                continue
            status=(job['status'],job['stage'],job.get('device'),job.get('chunks_processed'))
            if status!=last:print(status,flush=True);last=status
            if job['status']=='draft' and args.draft:break
            if job['status'] in ['failed','needs_review','draft','cancelled','interrupted']:
                report=timing(inspect_rejected_job(client,job_id,job),job)
                save_report(args.report,report)
                print(json.dumps(report,ensure_ascii=False),flush=True)
                raise SystemExit(1)
            if job['status']=='completed':break
            time.sleep(2)
        else:
            save_report(args.report,dict(job_id=job_id,passed=False,timed_out=True,
                status=job.get('status') if last else None,
                stage=job.get('stage') if last else None,
                timeout_seconds=args.timeout,worker_cancelled=False))
            raise TimeoutError(f'Pipeline deadline exceeded; worker continues. Resume with --job-id {job_id}')
        response=client.get(f'/api/jobs/{job_id}/result');response.raise_for_status();result=response.json()
        if job['status']=='draft':
            report=timing(dict(job_id=job_id,**inspect_draft(client,job_id,result)),job)
            save_report(args.report,report);print(json.dumps(report,ensure_ascii=False),flush=True)
            return
        assert result['transcript']['segments']
        assert result.get('quality',{}).get('status')=='passed','Presentation has not passed its quality gate'
        assert result.get('raw_transcript'),'Raw recognition must be preserved'
        if result.get('quality',{}).get('content_engine')=='atomic-v1':
            claim_report=result['quality']['claim_report']
            assigned=[i for s in result['deck']['slides'] if s.get('origin')=='lecture' for i in s.get('claim_ids',[])]
            assert sorted(assigned)==sorted(claim_report['canonical_ids']) and len(assigned)==len(set(assigned)),'Claim omissions or repetition'
            for slide in result['deck']['slides']:
                if slide.get('origin')!='lecture' or slide['layout'] in {'title','references'} or slide.get('recap'):continue
                assert len(slide['claim_ids'])==len(slide['bullets'])
                for claim_id,bullet in zip(slide['claim_ids'],slide['bullets']):
                    assert bullet==claim_report['texts'][str(claim_id)],'Planner or exporter rewrote verified claim text'
        language_report=result.get('quality',{}).get('language_report',{})
        if not args.job_id or args.require_render:
            requested=job.get('presentation_language',args.presentation_language)
            expected=result['transcript']['language'] if requested=='source' else requested
            assert result['deck']['language']==expected,'Deck language metadata disagrees with the requested language'
            assert language_report.get('status')=='passed' and language_report.get('requested')==expected,'Actual slide language was not checked'
            check_language_coverage(result)
        if not args.job_id or args.require_render:
            assert result.get('render_report',{}).get('status')=='passed','Actual PPTX rendering was not verified'
        assert len(result['raw_transcript']['segments'])==len(result['transcript']['segments'])
        def normalize(text):return ' '.join(text.split())
        for index,slide in enumerate(result['deck']['slides']):
            if index==0:
                assert slide['layout']=='title' and slide['title']==result['deck']['lecture_title'],'First slide must be the lecture title'
                assert not slide['bullets'],'The cover must not repeat educational claims'
                continue
            if slide.get('layout')=='references':
                assert index==len(result['deck']['slides'])-1,'Bibliography must be last'
                actual_urls={c['url'] for item in result.get('educational_content',{}).get('additions',[]) for c in item['citations']}
                assert set(slide.get('citations',[]))<=actual_urls,'Unverified bibliography URL'
                assert slide['source_timestamps'],'The video itself must be referenced'
                continue
            if slide.get('origin')=='supplement':
                registry={item['id']:item for item in result.get('educational_content',{}).get('additions',[])}
                assert slide['educational_ids'] and all(i in registry for i in slide['educational_ids'])
                assert not slide['source_timestamps'] and slide['citations']
                continue
            sources=[s['text'] for s in result['transcript']['segments'] if any(abs(s['start']-t)<.1 for t in slide['source_timestamps'])]
            assert sources, 'Slide lacks a transcript source'
            assert (1 if slide.get('claim_ids') else 2)<=len(slide['bullets'])<=4
            assert all('[анықталмады]' not in bullet for bullet in slide['bullets'])
        for kind in ['txt','srt','pptx']:
            download=client.get(f'/api/jobs/{job_id}/download/{kind}');download.raise_for_status()
            assert download.content
            if kind=='pptx':
                presentation=Presentation(io.BytesIO(download.content))
                assert 2<=len(presentation.slides)<=144
                pictures=sum(shape.shape_type==MSO_SHAPE_TYPE.PICTURE for slide in presentation.slides for shape in slide.shapes)
                editable_text_shapes=sum(shape.has_text_frame and bool(shape.text.strip()) for slide in presentation.slides for shape in slide.shapes)
        from zipfile import ZipFile
        from xml.etree import ElementTree
        notes_response=client.get(f'/api/jobs/{job_id}/notes.docx');notes_response.raise_for_status()
        with ZipFile(io.BytesIO(notes_response.content)) as document:
            notes_xml=ElementTree.fromstring(document.read('word/document.xml'))
        notes_text=' '.join(n.text or '' for n in notes_xml.iter('{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t'))
        assert notes_text.strip(),'DOCX notes contain no text'
        notes=result.get('notes') or {}
        report={'job_id':job_id,'passed':True,'language':result['transcript']['language'],'device':result['transcript']['device'],'segments':len(result['transcript']['segments']),'slides':len(result['deck']['slides']),'quality':result['quality']['status'],'concepts':len(result.get('facts',[])),'downloads':'PPTX/TXT/SRT OK',
            'render':result.get('render_report',{}).get('status'),'presentation_language':result['deck']['language'],'theme':result['deck'].get('theme','academic'),
            'picture_shapes':pictures,'editable_text_shapes':editable_text_shapes,
            'language_report':language_report,'educational_additions':len(result.get('educational_content',{}).get('additions',[])),
            'notes_origin':notes.get('origin'),'notes_quality':notes.get('notes_quality'),
            'notes_words':len(notes_text.split()),'notes_error':result.get('notes_error'),
            'reanalysis_intervals':len(result.get('audio_review_indices',[])),'needs_review_segments':sum(s.get('needs_review',False) for s in result['transcript']['segments'])}
        report['downloads']='PPTX/DOCX/TXT/SRT OK'
        if args.require_deep_notes and (notes.get('origin')!='deep_academic_notes' or notes.get('notes_quality')!='passed'):
            report.update(passed=False,error='Detailed notes did not pass all passage checks; available source-checked material and PPTX were retained')
        timing(report,job)
        save_report(args.report,report)
        print(json.dumps(report,ensure_ascii=False),flush=True)
        if not report['passed']:raise SystemExit(1)


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
