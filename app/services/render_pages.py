"""Map physical pages to the original, scientifically validated slide deck."""
import re


class LayoutOverflow(ValueError):
    """The current composition cannot fit at its readable font floor."""


def page_slides(deck, pages):
    """Validate that the map covers every bullet once, in source order."""
    result = []
    offset = 0
    for index, slide in enumerate(deck.slides):
        first_page = offset
        start = 0
        while offset < len(pages) and pages[offset]['slide_index'] == index:
            page = pages[offset]
            stop = page['bullet_stop']
            if page['bullet_start'] != start or not start <= stop <= len(slide.bullets):
                raise ValueError('The render map changes approved content.')
            complete = stop == len(slide.bullets) and start == 0
            if not complete and (not can_split(slide) or stop == start):
                raise ValueError('The render map contains an unsafe split.')
            result.append(slide if complete else fragment(slide, start, stop))
            start = stop
            offset += 1
            if start == len(slide.bullets):
                break
        if offset == first_page or start != len(slide.bullets):
            raise ValueError('The render map omits an approved slide.')
    if offset != len(pages) or len(pages) > 144:
        raise ValueError('Invalid number of physical slides.')
    return result


def can_split(slide):
    # Ordered processes, comparative pairs, examples, code and cited
    # supplemental explanations stay together. Split only whole mapped claims.
    return (slide.layout in {'auto', 'definition', 'explanation', 'takeaways'}
            and slide.origin == 'lecture' and not (slide.formula or slide.matrix or slide.result_matrix
            or slide.teaching or slide.image_timestamp is not None or slide.citations)
            and len(slide.bullets) > 1 and len(slide.bullets) == len(slide.claim_ids)
            and all(not re.search(r"```|\n|[=⇒→×∑]|^\s*(?:this|these|those|it|then|"
                                  r"это|затем|бұл|осы|содан)\b", b, re.I) for b in slide.bullets))


def fragment(slide, start, stop):
    # A slide stores an aggregate set of timestamps, not a time per bullet.
    # Keep the exact aggregate on each continuation rather than guessing.
    return slide.model_copy(update={'bullets': slide.bullets[start:stop],
                                    'claim_ids': slide.claim_ids[start:stop],
                                    'summary': slide.summary if start == 0 else ''})
