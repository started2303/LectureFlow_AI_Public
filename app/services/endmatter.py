"""Compile a source-bound recap and bibliography, without another LLM call."""
from app.models.schemas import Slide

LABELS={
    'kk':('Қорытынды','Дереккөздер','Бейнедәріс: '),
    'ru':('Выводы','Источники','Видеолекция: '),
    'en':('Takeaways','Sources','Video lecture: ')}


def references_content(deck,education):
    _,_,video=LABELS[deck.language]
    sources={c.url:c.title for addition in education.additions for c in addition.citations}
    return [video+deck.lecture_title,*sources.values()],list(sources)


def append_endmatter(deck,education):
    deck.slides=[s for s in deck.slides if not s.recap and s.layout!='references']
    conclusion,heading,_=LABELS[deck.language]
    body=[s for s in deck.slides if s.origin=='lecture' and s.layout!='title' and not s.recap]
    if len(body)>1:
        selected=[body[0],body[-1]]
        bullets=list(dict.fromkeys(s.bullets[0] for s in selected))
        times=list(dict.fromkeys(t for s in selected for t in s.source_timestamps))
        if len(bullets)==2 and len(times)<=8 and not any(s.bullets==bullets for s in deck.slides):
            deck.slides.append(Slide(title=conclusion,bullets=bullets,layout='conclusion',recap=True,
                source_timestamps=times,speaker_notes='Source-bound recap: exact accepted lecture assertions, no new facts.'))
    bullets,urls=references_content(deck,education)
    times=list(dict.fromkeys(t for s in body for t in s.source_timestamps))
    deck.slides.append(Slide(title=heading,layout='references',bullets=bullets,citations=urls,
        source_timestamps=[times[0],times[-1]] if len(times)>1 else times,
        speaker_notes='Bibliography metadata only.\n'+'\n'.join(c.title+'\n'+c.url+'\nSHA256: '+c.snapshot_sha256+'\nLicense: '+c.license
            for a in education.additions for c in a.citations)))
    return deck


def refresh_derived(deck,education,before):
    """Recompute dependent recap/reference pages after a source slide edit."""
    derived=lambda page:page.recap or page.layout=='references'
    previous=[s for s in before.slides if not derived(s)]
    current=[s for s in deck.slides if not derived(s)]
    had_refs=any(s.layout=='references' for s in before.slides)
    had_recap=any(s.recap for s in before.slides) and any(s.recap for s in deck.slides)
    if had_refs and not any(s.layout=='references' for s in deck.slides):
        raise ValueError('Keep the sources page; its bibliography is compiled from verified sources.')
    if [s.model_dump() for s in previous]==[s.model_dump() for s in current] and before.lecture_title==deck.lecture_title:return deck
    if not had_refs and not had_recap:return deck
    for old in (s for s in before.slides if derived(s)):
        candidate=next((s for s in deck.slides if (s.layout=='references' if old.layout=='references' else s.recap)),None)
        if candidate and candidate.model_dump()!=old.model_dump():
            raise ValueError('Edit the lecture slide. Its recap and bibliography are updated automatically.')
    compiled=append_endmatter(deck.model_copy(deep=True),education)
    deck.slides=current+[s for s in compiled.slides if s.recap and had_recap]+[s for s in compiled.slides if s.layout=='references' and had_refs]
    return type(deck).model_validate(deck.model_dump())
