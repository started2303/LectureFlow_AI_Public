"""Validate the isolated notes proposals, with optional authorized model review."""
import argparse
import hashlib
import json
from pathlib import Path

from app.config import settings
from app.services.academic_notes import NotesSection, validate_section
from scripts import review_section6

REVISION_SHA256 = '21d29bb6904eeb1266afe86486fc977a4754aa8af1a473928b420a8ac3ef07d2'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('revision', type=Path)
    parser.add_argument('--target', choices=['section6', 'coverage_notes'], required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    raw = args.revision.read_bytes()
    if hashlib.sha256(raw).hexdigest() != REVISION_SHA256:
        parser.error('Pinned scientific proposal changed')
    revision = json.loads(raw)
    if revision.get('status') != 'needs_review' or revision.get('application_allowed') is not False:
        parser.error('Expected unapplied notes proposals')
    proposals = (revision['section6']['proposals'] if args.target == 'section6'
                 else revision['notes_proposals'])
    transcript_raw = (review_section6.JOB / 'original-transcript.json').read_bytes()
    prior_proposal_raw = review_section6.REVISION.read_bytes()
    if hashlib.sha256(prior_proposal_raw).hexdigest() != review_section6.SHA:
        parser.error('Original pinned section 6 proposal changed')
    pinned_transcript = json.loads(prior_proposal_raw)['transcript_sha256']
    if hashlib.sha256(transcript_raw).hexdigest() != pinned_transcript:
        parser.error('Pinned lecture transcript changed')
    segments = json.loads(transcript_raw)['segments']
    source = {}
    for proposal in proposals:
        ids = proposal['source_ids']
        if ids != [row['id'] for row in proposal['source_evidence']]:
            parser.error('Proposal citations differ from its evidence')
        for row in proposal['source_evidence']:
            i = row['id']
            if not 0 <= i < len(segments):
                parser.error('Invalid source index')
            s = segments[i]
            if s['needs_review'] or (row['quote'], row['start'], row['end']) != (s['text'], s['start'], s['end']):
                parser.error('Source evidence changed or needs review')
            source[i] = s['text']
    section = NotesSection(title='Матрицы', paragraphs=[
        dict(text=p['text'], source_ids=p['source_ids']) for p in proposals])
    validate_section(section, source, 'ru')
    if args.output.exists():
        parser.error('Expected a new output directory')
    if args.execute and not 1 <= settings.max_llm_requests <= 4:
        parser.error('Set MAX_LLM_REQUESTS=4 for each isolated target')
    if args.execute and (settings.verification_model != 'qwen3:8b' or
                         (settings.scientific_critic_model or settings.verification_model) != 'qwen3:8b'):
        parser.error('Targeted review requires qwen3:8b for source binding and scientific critic')
    print(f'{args.target}: {len(proposals)} paragraphs; binding <=2, critic <=2; output={args.output}')
    if args.execute:
        review_section6.review(section, source, args.output, proposal_sha256=hashlib.sha256(raw).hexdigest(),
                               stop_on_binding_issue=True)


if __name__ == '__main__':
    main()
