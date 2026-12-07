from pathlib import Path
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from PIL import Image
from PIL import ImageFont
import os
from app.models.schemas import Deck


def body_font(item, has_image):
    width = (6.1 if has_image else 11.9) * 96 - 8
    for size in range(21 if not has_image else 19, 16, -1):
        font_path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / 'arial.ttf'
        try:
            font = ImageFont.truetype(str(font_path), round(size * 96 / 72))
            measure = font.getlength
        except OSError:
            measure = lambda text: len(text) * size * .75
        lines = 0
        for bullet in item.bullets:
            line = '• '
            for word in bullet.split():
                if measure(line + word) > width:
                    lines += 1
                    line = ''
                line += word + ' '
            lines += 1
        if lines * size * 1.25 + len(item.bullets) * 8 < 3.55 * 72:
            return size
    raise ValueError('Slide text does not fit at readable font size. Shorten the bullets.')


def textbox(slide, x, y, w, h, text, size, color='18234B', bold=False, spacing=8):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = box.text_frame
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = Inches(0.03)
    frame.margin_top = frame.margin_bottom = Inches(0.03)
    for i, line in enumerate(text.split('\n')):
        paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        paragraph.text = line
        paragraph.font.name = 'Arial'
        paragraph.font.size = Pt(size)
        paragraph.font.bold = bold
        paragraph.font.color.rgb = RGBColor.from_string(color)
        paragraph.space_after = Pt(spacing)
        paragraph.line_spacing = 1.15
    return box


def create_pptx(deck: Deck, output: Path, images=None, source_url=None):
    from app.services.slide_layouts import create_academic_pptx
    return create_academic_pptx(deck,output,images,source_url)
