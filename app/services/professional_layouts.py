"""Visual roles selected from saved slide content; this module never edits a deck."""
import re
from app.services.render_pages import LayoutOverflow

from app.services.presentation_themes import CURRENT_THEME


def enabled():
    return CURRENT_THEME.get() in {'academic', 'scientific'}


def visible_summary(item):
    summary = item.summary.strip()
    if summary == item.title.strip() or any(summary == bullet.strip() for bullet in item.bullets):
        return ''
    return item.summary


# A historical date and an event verb are both needed. A year in a formula,
# a range in a bibliography, or a suggestion to look at a map is not an event.
EVENT = re.compile(r'құрыл|бөлінді|басып алды|басталды|основан|образовал|разделил|захватил|'
                   r'\b(?:founded|established|captured|divided|began|ended|caught fire)\b', re.I)
DATE = re.compile(r"\b(?:(?:[12]\d{3})(?:\s+году|\s+жылы)?|"
                  r"(?:[ivxlcdm]+|\d{1,2})\s+(?:век\w*|ғасыр\w*|century)|"
                  r"(?:оныншы|он бірінші|он екінші|тоғызыншы)\s+ғасыр\w*"
                  r"(?:\s+орта кезінде|\s+отызыншы жылдарының соңында)?|"
                  r"(?:[а-яәғқңөұүһі]+\s+жүз\s+[а-яәғқңөұүһі]+(?:\s+[а-яәғқңөұүһі]+)?\s+жылы))\b", re.I)
EXPLICIT_CODE = re.compile(r'^\s*```[\w+.-]*\s*\n([\s\S]+?)\n\s*```\s*$')
IO = re.compile(r'^\s*(?:input|output|вход(?:ные данные)?|выход(?:ные данные)?|'
                r'кіріс(?: деректері)?|шығыс(?: деректері)?)\s*:')
KEY_EXPRESSION = re.compile(r'\bpH\s+is\s+lower\s+than\s+\d+\b|\b(?:H2S|H₂S)\b', re.I)
COMPONENTS = re.compile(r'(?P<subject>[A-Z][a-z-]+) has (?:a|one) (?P<first>proton|neutron|electron)'
                        r' and (?:a|one) (?P<second>proton|neutron|electron)\.?')


def date_match(value):
    return DATE.search(value) if EVENT.search(value) else None


def role(item):
    if item.matrix or item.formula or item.teaching:
        return 'mathematics'
    if any(EXPLICIT_CODE.fullmatch(text) for text in item.bullets):
        return 'code'
    if item.layout == 'process':
        return 'process'
    if item.layout == 'comparison' or len(item.bullets) == 2 and all(IO.match(text.lower()) for text in item.bullets):
        return 'comparison'
    if any(date_match(text) for text in item.bullets):
        return 'timeline'
    if len(item.bullets) <= 2 and component_statement(item):
        return 'components'
    if len(item.bullets) == 1:
        return 'focus'
    return 'reading'


def component_statement(item):
    for value in item.bullets:
        match = COMPONENTS.fullmatch(value)
        if match and match['first'] != match['second']:
            return match
    return None


def highlight(shape, value, match):
    """Apply weight to the exact source phrase in the editable paragraph."""
    if not match or '\n' in value:
        return
    from pptx.dml.color import RGBColor
    from app.services.presentation_themes import theme
    paragraph = shape.text_frame.paragraphs[0]
    paragraph.clear()
    for text, emphasized in ((value[:match.start()], False), (match[0], True), (value[match.end():], False)):
        if text:
            run = paragraph.add_run()
            run.text = text
            if emphasized:
                run.font.bold = True
                run.font.color.rgb = RGBColor.from_string(theme()['accent'])


def render_body(slide, item, top):
    from app.services.slide_layouts import ACCENT, INK, MUTED, box, text, wrapped
    kind = role(item)
    bullets = item.bullets
    bottom = 6.43
    if kind == 'components':
        parts = component_statement(item)
        for i, value in enumerate(bullets):
            text(slide, .76, top+.36+i*1.36, 5.35, 1.20, value, 24, min_size=20, name=f'component-claim-{i}')
        # Render exactly the two stated components, with no atomic geometry,
        # assumed count, bond, scale or claim about unmentioned particles.
        text(slide, 6.83, top+.38, 5.55, .46, parts['subject'], 23, INK, bold=True, name='component-subject')
        box(slide, 6.83, top+.99, 5.55, .025, ACCENT)
        for i, value in enumerate((parts['first'], parts['second'])):
            x = 6.83+2.88*i
            box(slide, x, top+1.26, 2.62, .90, 'EEF0FA')
            text(slide, x+.21, top+1.49, 2.16, .42, value, 21, ACCENT, name=f'component-{i}')
        return
    if kind == 'focus':
        value = bullets[0]
        box(slide, .75, top+.32, .055, 1.24, ACCENT)
        shape = text(slide, 1.05, top+.30, 10.6, bottom-top-.48, value, 32, min_size=23, name='focus')
        highlight(shape, value, KEY_EXPRESSION.search(value))
        return
    if kind == 'comparison' and len(bullets) == 2:
        for i, value in enumerate(bullets):
            x = .75 + i*6.20
            box(slide, x, top+.16, 5.51, .025, ACCENT)
            text(slide, x, top+.38, 5.46, bottom-top-.52, value, 27, min_size=21, name=f'comparison-{i}')
        return

    # Allocate rows to the measured line count, rather than giving a one-line
    # statement as much space as a long sentence. Keep the source order.
    code = [EXPLICIT_CODE.fullmatch(value) if kind == 'code' else None for value in bullets]
    values = [match[1] if match else value for match, value in zip(code, bullets)]
    width = 11.12 if kind in {'timeline', 'process'} else 11.56
    size = 25 if len(values) <= 3 else 23
    gap = .16
    while True:
        # Leave room for the wider font metrics used by the PDF renderer.
        lines = [len(wrapped(value, width*.92, size if not match else min(size, 20),
                             'Consolas' if match else 'Arial')) for value, match in zip(values, code)]
        heights = [max(.51, n*size*1.42/72+.08) for n in lines]
        if sum(heights)+gap*(len(values)-1) <= bottom-top or size == 18:
            break
        size -= 1
    if sum(heights)+gap*(len(values)-1) > bottom-top:
        raise LayoutOverflow('Editorial body exceeds the readable area.')
    occupied = sum(heights)+gap*(len(values)-1)
    y = top+min(.27, max(0, (bottom-top-occupied)/3))
    for i, (value, match, height) in enumerate(zip(values, code, heights)):
        date = date_match(value) if kind == 'timeline' else None
        if i:
            box(slide, .76, y-gap/2, 11.76, .012, 'EEF0FA')
        if kind == 'process':
            text(slide, .76, y+.03, .42, .35, f'{i+1:02}', 14, ACCENT, bold=True, min_size=14, name=f'step-{i}')
        elif date:
            box(slide, .79, y+.12, .085, .085, ACCENT)
        x = 1.23 if kind in {'timeline', 'process'} else .76
        if match:
            box(slide, x-.06, y-.025, width+.1, height+.05, 'EEF0FA')
        shape = text(slide, x, y, width, height, value, min(size, 20) if match else size, INK,
                     min_size=17 if match else 18, name=f'{kind}-{i}', family='Consolas' if match else None)
        highlight(shape, value, date or KEY_EXPRESSION.search(value))
        y += height+gap
