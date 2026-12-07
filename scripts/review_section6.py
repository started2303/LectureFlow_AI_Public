"""Review only the pinned three section 6 paragraphs. Default is offline."""
import argparse
import hashlib
import json
from pathlib import Path

from app.config import ROOT, settings
from app.services import academic_notes as notes, llm, slide_critic

QUALITY = ROOT / 'data/quality'
REVISION = QUALITY / 'v163-section6-targeted-20261119/proposal.json'
JOB = QUALITY / 'v163-pass11-resume-section6-20261117/data/jobs/4241de8b-cdfc-40a2-9eef-39be9c49bae8'
OUTPUT = QUALITY / 'v163-section6-scientific-result-20261119'
SHA = 'b1b69430700386cbc7442f2e31af1c8e5bd0cc4b8d948004b4b714091a5eee1c'


def preflight():
    raw = REVISION.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError('Section 6 proposal changed')
    proposal = json.loads(raw)
    transcript = (JOB / 'original-transcript.json').read_bytes()
    if hashlib.sha256(transcript).hexdigest() != proposal['transcript_sha256']:
        raise ValueError('Transcript changed')
    segments = json.loads(transcript)['segments']
    paragraphs = proposal['proposed_paragraphs']
    source = {i: segments[i]['text'] for i in range(47, 60) if not segments[i]['needs_review']}
    for p in paragraphs:
        ids = p['source_ids']
        if ([source[i] for i in ids] != p['source_quotes'] or
                [segments[i]['start'] for i in ids] != p['source_timestamps']):
            raise ValueError('Source evidence changed')
    section = notes.NotesSection(title=proposal['title'], paragraphs=[
        dict(text=p['text'], source_ids=p['source_ids']) for p in paragraphs])
    notes.validate_section(section, source, 'ru')
    if {settings.verification_model, settings.scientific_critic_model or settings.verification_model} != {'qwen3:8b'}:
        raise ValueError('Expected qwen3:8b for both checks')
    return section, source


def review(section, source, output, *, proposal_sha256=SHA, stop_on_binding_issue=False):
    output.mkdir(exist_ok=False)
    result = dict(status='needs_review', application_allowed=False, proposal_sha256=proposal_sha256,
                  model=settings.verification_model, max_attempts=4)
    token = llm.AUDIT_DIRECTORY.set(output)
    try:
        with llm.model_session():
            try:
                bound, binding = notes.bind_sources(section, source, 'ru')
                result.update(binding=binding.model_dump(), paragraphs=bound.model_dump())
                rejected = {issue.item_id for issue in binding.issues}
                if stop_on_binding_issue and rejected:
                    result['scientific'] = []
                    result['stopped_after_binding'] = True
                else:
                    items = [dict(item_id=i, text=p.text, source_context=[source[j] for j in p.source_ids])
                             for i, p in enumerate(bound.paragraphs) if i not in rejected]
                    result['scientific'] = slide_critic.review_scientific(items, settings.verification_model)
            finally:
                result['attempts'] = llm.MODEL_SESSION.get()['requests']
    except Exception as exc:
        result['error'] = str(exc)
        raise
    finally:
        llm.AUDIT_DIRECTORY.reset(token)
        (output / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    section, source = preflight()
    if args.execute:
        review(section, source, OUTPUT)
    else:
        print(f'Offline preflight passed. {len(section.paragraphs)} paragraphs. '
              f'NotesGrounding <=2 attempts, CriticDecisions <=2 attempts. Output: {OUTPUT}')
