"""Current export eligibility, shared by read-only product views."""


def current_assertion_issues(value):
    if not value or value.get('quality',{}).get('manual_edits'):return []
    from app.services.academic_guard import validate_assertion
    issues=[]
    segments=value.get('transcript',{}).get('segments',[])
    for index,slide in enumerate((value.get('deck') or {}).get('slides',[])):
        if slide.get('origin','lecture')!='lecture' or slide.get('layout') in {'title','references'}:continue
        proof=' '.join(s['text'] for s in segments if s.get('start') in slide.get('source_timestamps',[]))
        for bullet in slide.get('bullets',[]):
            try:validate_assertion(bullet,proof)
            except ValueError as exc:issues.append(dict(slide_index=index,reason=str(exc)))
    return issues


def draft_mode(value):
    """Layer 2 of the draft lock: independent of quality fields."""
    if not value:return False
    if (value.get('draft_mode') or {}).get('enabled'):return True
    content=value.get('verified_content') or {}
    return bool(content.get('draft_gaps')) or (value.get('quality') or {}).get('draft_mode') is True


def presentation_ready(value):
    if draft_mode(value):return False
    if not value or not value.get('deck') or value.get('slides_stale'):return False
    if value.get('notes_error') or value.get('notes_scientific_hold_ids') or value.get('notes',{}).get('notes_quality')=='needs_review':return False
    quality=value.get('quality',{})
    if quality.get('status')!='passed':return False
    if quality.get('manual_edits') is True:return True
    if current_assertion_issues(value):return False
    language=quality.get('language_report',{})
    return quality.get('content_engine')=='atomic-v1' and language.get('status')=='passed' and language.get('requested')==value['deck'].get('language')


def verification_label(job, value):
    verified = (job['status']=='completed' and presentation_ready(value)
                and not (value.get('quality') or {}).get('manual_edits')
                and not value.get('verification_pending') and not job.get('draft_mode'))
    return 'VERIFIED' if verified else 'DRAFT · NOT VERIFIED'
