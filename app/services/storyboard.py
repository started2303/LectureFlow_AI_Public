"""A source-indexed academic storyboard, compiled without extra model calls."""
from app.services.presentation_design import claim_layout
from app.services.layout_engine import compose


def source_storyboard(plan,claims,texts,sources,transcript):
    nodes=[]
    for index,page in enumerate(plan.slides):
        ids=page.claim_ids
        nodes.append(dict(index=index,topic=page.title,learning_goal=page.title,
            thesis=[texts[i] for i in ids],claim_ids=ids,content_kinds=[claims[i].kind for i in ids],
            layout=claim_layout([claims[i] for i in ids]),source_ids=sorted({s for i in ids for s in sources[i]}),
            source_timestamps=sorted({transcript.segments[s].start for i in ids for s in sources[i]}),
            formula=[],visualization='source_text',previous_index=index-1 if index else None,
            next_index=index+1 if index+1<len(plan.slides) else None))
    return dict(lecture_title=plan.lecture_title,slides=nodes,
        scope='Verified claim IDs and exact thesis text. Additional examples require their own educational provenance.')


def compiled_storyboard(deck):
    pages=[]
    for index,page in enumerate(deck.slides):
        pages.append(dict(index=index,title=page.title,thesis=page.bullets,origin=page.origin,
            source_timestamps=page.source_timestamps,citations=page.citations,
            formula=page.formula,matrix=page.matrix,result_matrix=page.result_matrix,
            teaching=page.teaching.model_dump() if page.teaching else None,
            composition=compose(page).report(),layout=page.layout,
            previous_index=index-1 if index else None,next_index=index+1 if index+1<len(deck.slides) else None))
    return dict(lecture_title=deck.lecture_title,language=deck.language,theme=deck.theme,slides=pages)
