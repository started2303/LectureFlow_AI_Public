"""Editable academic layouts; native text, tables and educational diagrams."""
from pathlib import Path
from functools import lru_cache
import os
from pptx import Presentation
from pptx.util import Inches,Pt
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN,MSO_ANCHOR
from PIL import Image,ImageFont
from lxml import etree
from pptx.oxml.xmlchemy import OxmlElement
from pptx.oxml.ns import qn
from app.services.presentation_themes import CURRENT_THEME,theme,color as theme_color
from app.services.render_pages import LayoutOverflow, can_split, fragment

INK='17233B';ACCENT='5856D6';PAPER='F7F8FC';MUTED='59667D'


@lru_cache(maxsize=12)
def available_font(family):
    names={'Arial':'arial.ttf','Times New Roman':'times.ttf','Cambria Math':'cambria.ttc','Consolas':'consola.ttf'}
    path=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/names.get(family,'arial.ttf')
    if family=='Cambria Math':return family
    try:
        candidate=ImageFont.truetype(str(path),24)
        missing=bytes(candidate.getmask('\uffff'))
        if any(bytes(candidate.getmask(char))==missing for char in 'ӘәҒғҚқҢңӨөҰұҮүҺһІі'):return 'Arial'
        return family
    except OSError:return 'Arial'


@lru_cache(maxsize=96)
def font(size,family='Arial'):
    names={'Arial':'arial.ttf','Times New Roman':'times.ttf','Cambria Math':'cambria.ttc','Consolas':'consola.ttf'}
    path=Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/names.get(family,'arial.ttf')
    try:return ImageFont.truetype(str(path),round(size*96/72))
    except OSError:return ImageFont.load_default(size=round(size*96/72))


def wrapped(text,width,size,family='Arial'):
    result=[]
    for paragraph in text.split('\n'):
        line=''
        for word in paragraph.split():
            if line and font(size,family).getlength(line+' '+word)>width*96:
                result.append(line);line=''
            line=(line+' '+word).strip()
        result.append(line)
    return result


def teaching_claims_fit(bullets,theme_name):
    """Use the same font, width and line-height budget as teaching_layout."""
    from app.services.presentation_themes import THEMES
    family=available_font(THEMES[theme_name].get('font_body','Arial'))
    return len(wrapped('\n'.join(bullets),5.45-.08,19,family))*19*1.22<=2.*72-3


def box(slide,x,y,w,h,fill,radius=False):
    shape=slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
        Inches(x),Inches(y),Inches(w),Inches(h))
    shape.fill.solid();shape.fill.fore_color.rgb=RGBColor.from_string(theme_color(fill));shape.line.fill.background()
    if radius:shape.adjustments[0]=.07
    style=shape._element.find(qn('p:style'))
    if style is not None:
        effect=style.find(qn('a:effectRef'))
        if effect is not None:effect.set('idx','0')
    shape._element.spPr.append(OxmlElement('a:effectLst'))
    return shape


def text(slide,x,y,w,h,value,size,color=INK,bold=False,min_size=17,name='body',family=None):
    value=str(value)
    mathematical=name in {'formula','dimension-formula','entry-value','result-label','matrix-label','teaching-dimensions','teaching-input-label','teaching-result-label'}
    family=available_font(family) if family else 'Cambria Math' if mathematical else available_font(theme().get('font_heading' if name=='title' else 'font_body','Arial'))
    while size>min_size and len(wrapped(value,w-.08,size,family))*size*1.22>h*72-3:size-=1
    if len(wrapped(value,w-.08,size,family))*size*1.22>h*72+1:
        raise LayoutOverflow(f'Layout overflow in {name}; minimum {min_size} pt')
    shape=slide.shapes.add_textbox(Inches(x),Inches(y),Inches(w),Inches(h));shape.name='text:'+name
    frame=shape.text_frame;frame.word_wrap=True
    frame.margin_left=frame.margin_right=Inches(.025);frame.margin_top=frame.margin_bottom=0
    for index,line in enumerate(value.split('\n')):
        p=frame.paragraphs[0] if index==0 else frame.add_paragraph()
        p.text=line;p.font.name=family;p.font.size=Pt(size);p.font.bold=bold
        p.font.color.rgb=RGBColor.from_string(theme_color(color));p.space_after=Pt(0);p.line_spacing=1.15
    return shape


def matrix_table(slide,matrix,x,y,w,h,highlight=None):
    if not matrix:return
    table=slide.shapes.add_table(len(matrix),len(matrix[0]),Inches(x),Inches(y),Inches(w),Inches(h)).table
    for row,values in enumerate(matrix):
        for col,value in enumerate(values):
            cell=table.cell(row,col);cell.text=str(value);cell.vertical_anchor=MSO_ANCHOR.MIDDLE
            selected=highlight is not None and (row,col)==highlight
            cell.fill.solid();cell.fill.fore_color.rgb=RGBColor.from_string(theme_color(ACCENT if selected else 'EEF0FA'))
            for p in cell.text_frame.paragraphs:
                p.alignment=PP_ALIGN.CENTER;p.font.name='Cambria Math';p.font.size=Pt(30)
                foreground=theme()['dark'] if selected and theme()['force_dark'] else 'FFFFFF' if selected else theme_color(INK)
                p.font.color.rgb=RGBColor.from_string(foreground)


def dimension_layout(slide,item,language):
    """Native, editable and calculated entirely from the cited teaching matrix."""
    rows,columns=len(item.matrix),len(item.matrix[0])
    labels={
        'kk':('жол','баған','Матрицаның өлшемі','Элементтің орны'),
        'ru':('строки','столбца','Размер матрицы','Положение элемента'),
        'en':('rows','columns','Matrix dimensions','Entry position')}[language]
    row_label,col_label,size_label,entry_label=labels
    # The highlighted value and its subscripts come from the displayed array.
    r,c=rows-1,columns-1
    text(slide,.7,3.65,.75,.7,'A =',27,bold=True,min_size=24,name='matrix-label')
    matrix_table(slide,item.matrix,2.,3.15,4.,1.7,highlight=(r,c))
    for col in range(columns):
        text(slide,2.+col*4./columns,2.8,4./columns,.3,str(col+1),13,MUTED,min_size=13,name=f'column-index-{col}')
    for row in range(rows):
        text(slide,1.55,3.15+row*1.7/rows,.35,.4,str(row+1),13,MUTED,min_size=13,name=f'row-index-{row}')
    text(slide,2.,5.05,4.,.4,f'{rows} {row_label} × {columns} {col_label}',20,ACCENT,bold=True,name='dimensions-caption')
    text(slide,7.1,2.95,5.3,.35,size_label,15,MUTED,min_size=15,name='dimension-label')
    text(slide,7.1,3.38,5.3,.75,f'm × n = {rows} × {columns}',32,bold=True,min_size=25,name='dimension-formula')
    text(slide,7.1,4.5,5.3,.35,entry_label,15,MUTED,min_size=15,name='entry-label')
    sub=str.maketrans('0123456789','₀₁₂₃₄₅₆₇₈₉')
    text(slide,7.1,4.92,5.3,.7,f'a{str(r+1).translate(sub)}{str(c+1).translate(sub)} = {item.matrix[r][c]}',32,ACCENT,bold=True,name='entry-value')
    # Keep all pedagogical prose, with enough width for three complete lines.
    text(slide,.8,5.65,11.7,1.05,' '.join(item.bullets),17,min_size=17,name='dimension-explanation')


def footer(slide,item,index,total,source_url,dark=False,language='kk'):
    from app.services.professional_layouts import enabled
    editorial=enabled()
    color='C9D4E5' if dark else MUTED
    labels={'kk':('Қосымша түсіндірме','Дәрістен алынған ақпарат','Дереккөз: '),
            'ru':('Дополнительный материал','Из видеолекции','Источник: '),
            'en':('Additional material','From the lecture','Source: ')}
    extra,lecture,source_label=labels.get(language,labels['kk'])
    label=extra if item.origin=='supplement' else lecture
    if item.teaching:label=lecture+' / '+extra
    if editorial:
        box(slide,.75,6.64,11.82,.018,'EEF0FA')
    baseline=6.76 if editorial else 6.92
    source_y=6.97 if editorial else 7.2
    text(slide,.75,baseline,5.05,.22,label,11,color,min_size=11,name='provenance')
    text(slide,6.02,baseline,5.70,.22,'',10,color,min_size=10,name='video-credit')
    if item.origin=='lecture':
        sources=', '.join(f'{int(t)//60:02}:{int(t)%60:02}' for t in item.source_timestamps)
        if item.teaching and len(item.source_timestamps)>3:
            sources=', '.join(f'{int(t)//60:02}:{int(t)%60:02}' for t in item.source_timestamps[:3])+' …'
        line=source_label+sources
        link=source_url+'&t='+str(min(item.source_timestamps)) if source_url else None
    else:
        line=source_label+(item.citations[0] if item.citations else '')
        link=item.citations[0] if item.citations else None
    link_color=color
    shape=text(slide,.75,source_y,3.3 if item.teaching else 11.2,.2,line,9,link_color,min_size=9,
               name='sources' if item.origin=='lecture' else 'supplement-source')
    if link:
        run=shape.text_frame.paragraphs[0].runs[0]
        run.hyperlink.address=link
        run.font.color.rgb=RGBColor.from_string(theme_color(link_color))
        run.font.underline=True
    if item.teaching:
        from urllib.parse import urlparse
        url=item.teaching.citations[0]
        shape=text(slide,4.2,source_y,7.5,.2,source_label+urlparse(url).netloc,9,link_color,min_size=9,name='teaching-source')
        run=shape.text_frame.paragraphs[0].runs[0];run.hyperlink.address=url
        run.font.color.rgb=RGBColor.from_string(theme_color(link_color))
    page=text(slide,11.85,baseline,.72,.22,f'{index+1:02} / {total:02}',11,color,min_size=11,name='page')
    page.text_frame.paragraphs[0].alignment=PP_ALIGN.RIGHT


def header(slide,item,dark=False):
    from app.services.professional_layouts import enabled, visible_summary
    if enabled():
        cover=item.layout=='title' and not item.bullets
        text(slide,.75,.41,7.5,.26,'LECTUREFLOW AI',11,ACCENT,bold=True,min_size=11,name='brand')
        y=theme()['cover_y'] if cover else .98
        box(slide,.75,y-.19,.68,.036,ACCENT)
        title=text(slide,.75,y,10.9 if cover else 11.82,1.63 if cover else 1.16,item.title,
                   theme()['cover_size'] if cover else theme()['title_size'],bold=True,min_size=30,name='title')
        size=title.text_frame.paragraphs[0].font.size.pt
        lines=len(wrapped(item.title,10.82 if cover else 11.74,size))
        title.height=Inches(min(title.height/Inches(1),lines*size*1.22/72+.05))
        summary=visible_summary(item)
        if summary:
            offset=1.77 if cover else max(.74, lines*size*1.22/72+.19)
            text(slide,.75,y+offset,11.15,.66,summary,21,MUTED,min_size=17,name='summary')
        return 3.07 if summary else 2.40
    color='FFFFFF' if dark else INK
    text(slide,.65,.4,10,.25,'LECTUREFLOW AI',11,'C2C4FF' if dark else ACCENT,bold=True,min_size=11,name='brand')
    cover=item.layout=='title' and not item.bullets
    y=theme()['cover_y'] if cover else 1.
    heading=item.title
    if cover and len(heading)>42 and ' ' in heading:
        words=heading.split()
        split=min(range(1,len(words)),key=lambda n:abs(len(' '.join(words[:n]))-len(' '.join(words[n:]))))
        heading=' '.join(words[:split])+'\n'+' '.join(words[split:])
    text(slide,.65,y,11.9,1.65 if cover else 1.05,heading,min(theme()['cover_size'],40) if cover else theme()['title_size'],color,bold=True,min_size=28,name='title')
    text(slide,.65,y+1.82 if cover else 2.12,11.9,.7,item.summary,20,'CBD5E8' if dark else MUTED,name='summary')
    if CURRENT_THEME.get() in {'academic','dark'}:box(slide,.65,.84,1.15,.035,ACCENT)
    if CURRENT_THEME.get()=='mathematical':
        box(slide,.65,3.65 if cover else 2.9 if item.summary else 2.4,11.9,.018,ACCENT)
    if CURRENT_THEME.get()=='technology':
        box(slide,.3,.4,.055,5.9 if cover else 1.45,ACCENT)
        box(slide,.65,.84,11.9,.018,ACCENT)
    if CURRENT_THEME.get()=='swiss':
        box(slide,.3,1.,.075,5.5,ACCENT)
        box(slide,.65,.84,11.9,.035,ACCENT)
    if CURRENT_THEME.get()=='university':
        box(slide,.65,.82,11.9,.018,ACCENT)
        box(slide,.65,.9,11.9,.008,ACCENT)
        box(slide,.65,6.8,11.9,.018,ACCENT)


def cards(slide,item,dark=False):
    if not item.bullets:
        return
    count=len(item.bullets);columns=2 if count>1 else 1;rows=(count+columns-1)//columns
    width=5.8 if columns==2 else 11.85;height=(3.45-(rows-1)*.22)/rows
    for i,value in enumerate(item.bullets):
        x=.65+(i%columns)*6.12;y=3.08+(i//columns)*(height+.22)
        # A sparse statement must not sit inside a giant empty UI card.
        # Flat rules and typography keep the source text editable and intact.
        box(slide,x,y,width,.018,ACCENT)
        if rows==1:text(slide,x+.24,y+.15,.65,.28,f'{i+1:02}',12,'AFAAFF' if dark else ACCENT,bold=True,min_size=12,name=f'number-{i}')
        offset=.55 if rows==1 else .2
        text(slide,x+.24,y+offset,width-.48,height-offset-.12,value,23,'FFFFFF' if dark else INK,min_size=17,name=f'bullet-{i}')


def minimal_content(slide,item):
    """Flat typographic layout; every verified assertion remains editable."""
    count=len(item.bullets)
    columns=2 if count==4 else 1
    rows=(count+columns-1)//columns
    height=3.8/max(rows,1)
    for i,value in enumerate(item.bullets):
        x=.75+(i%columns)*6.1;y=2.85+(i//columns)*height
        width=5.55 if columns==2 else 11.65
        box(slide,x,y,width,.012,'EEF0FA')
        text(slide,x,y+.18,.5,.3,f'{i+1:02}',11,ACCENT,bold=True,min_size=11,name=f'point-number-{i}')
        text(slide,x+.65,y+.15,width-.7,height-.27,value,28 if count==1 else 24,
             min_size=20,name=f'bullet-{i}')


def teaching_layout(slide,item,language):
    """Lecture assertions and a visibly separate, computed teaching example."""
    panel=item.teaching
    labels={'kk':('Бейнедәрістен','Қосымша оқу мысалы'),
            'ru':('Из видеолекции','Дополнительный учебный пример'),
            'en':('From the lecture','Additional teaching example')}[language]
    text(slide,.8,2.95,5.6,.35,labels[0],14,MUTED,min_size=14,name='lecture-label')
    text(slide,.8,3.48,5.45,2.,'\n'.join(item.bullets),24,min_size=19,name='lecture-assertions')
    text(slide,7.1,2.95,5.2,.35,labels[1],14,ACCENT,min_size=14,name='teaching-label')
    rows,columns=len(panel.matrix),len(panel.matrix[0])
    if panel.result_matrix:
        text(slide,7.1,3.4,2.1,.45,'A',20,bold=True,name='teaching-input-label')
        text(slide,10.15,3.4,2.1,.45,panel.formula,20,bold=True,name='teaching-result-label')
        matrix_table(slide,panel.matrix,7.1,3.95,2.1,1.5)
        matrix_table(slide,panel.result_matrix,10.15,3.95,2.1,1.5)
    else:
        matrix_table(slide,panel.matrix,7.1,3.5,4.8,1.35,highlight=(rows-1,columns-1))
        text(slide,7.1,5.02,5.1,.5,panel.formula,23,ACCENT,bold=True,min_size=20,name='teaching-dimensions')
    text(slide,.8,5.8,11.7,.9,' '.join(panel.bullets),17,min_size=17,name='teaching-explanation')


def worked_example_layout(slide,item,language,dark=False):
    """Editable condition, formula and solution; no content is inferred here."""
    labels={'kk':('Шарт және берілгені','Формула және есептеу','Жауап'),
            'ru':('Условие и данные','Формула и вычисление','Ответ'),
            'en':('Problem and givens','Formula and calculation','Answer')}[language]
    foreground='FFFFFF' if dark else INK
    text(slide,.8,2.95,4.1,.3,labels[0],13,ACCENT,bold=True,min_size=13,name='given-label')
    text(slide,.8,3.45,4.1,2.7,item.bullets[0],25,foreground,min_size=20,name='worked-givens')
    text(slide,5.4,2.95,7.1,.3,labels[1],13,ACCENT,bold=True,min_size=13,name='solution-label')
    text(slide,5.4,3.4,7.1,1.12,item.formula,28,ACCENT,bold=True,min_size=23,name='worked-formula')
    if len(item.bullets)>2:
        text(slide,5.4,4.65,7.1,1.1,' '.join(item.bullets[1:-1]),21,foreground,min_size=18,name='worked-calculation')
    text(slide,5.4,5.9,7.1,.28,labels[2],13,ACCENT,bold=True,min_size=13,name='answer-label')
    text(slide,5.4,6.2,7.1,.64,item.bullets[-1],23,foreground,bold=True,min_size=19,name='worked-answer')


def render_layout(prs,item,index,total,image,source_url,language='kk'):
    from app.services.professional_layouts import enabled, render_body, visible_summary
    slide=prs.slides.add_slide(prs.slide_layouts[6]);kind=item.layout
    if kind=='auto':kind='title' if index==0 else 'explanation'
    minimal=CURRENT_THEME.get()=='premium'
    dark=(kind in {'title','conclusion'} and theme().get('cover_dark',not minimal)) or theme()['force_dark']
    if dark:
        # Resolve hyperlinks against the light theme slot on this slide only.
        # A global hyperlink accent cannot contrast against both paper and ink.
        override=slide._element.find(qn('p:clrMapOvr'))
        if override is None:
            override=OxmlElement('p:clrMapOvr');slide._element.append(override)
        for child in list(override):override.remove(child)
        mapping=OxmlElement('a:overrideClrMapping')
        for key,value in dict(bg1='lt1',tx1='dk1',bg2='lt2',tx2='dk2',
            **{f'accent{i}':f'accent{i}' for i in range(1,7)},hlink='lt1',folHlink='lt1').items():mapping.set(key,value)
        override.append(mapping)
    slide.background.fill.solid();slide.background.fill.fore_color.rgb=RGBColor.from_string(theme()['dark'] if dark else theme_color(PAPER))
    body_top=header(slide,item,dark)
    if kind=='references':
        height=.88 if enabled() and len(item.bullets)<=3 else 3.5/max(1,len(item.bullets))
        for number,value in enumerate(item.bullets):
            shape=text(slide,.8,(body_top+.35 if enabled() else 3.)+number*height,11.6,height-.07,value,21,ACCENT,min_size=17,name=f'reference-{number}')
            url=item.citations[number-1] if number and number-1<len(item.citations) else source_url
            if url:
                run=shape.text_frame.paragraphs[0].runs[0];run.hyperlink.address=url
                run.font.color.rgb=RGBColor.from_string(theme_color(ACCENT))
    elif item.teaching:
        teaching_layout(slide,item,language)
    elif item.matrix and not item.result_matrix:
        dimension_layout(slide,item,language)
    elif item.matrix:
        text(slide,.8,3.,1.1,.6,'A =',29,bold=True,name='matrix-label')
        matrix_table(slide,item.matrix,2.,3.,3.,1.75)
        if enabled():
            arrow=slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW,Inches(5.25),Inches(3.72),Inches(.55),Inches(.22))
            arrow.fill.solid();arrow.fill.fore_color.rgb=RGBColor.from_string(theme_color(ACCENT))
            arrow.line.fill.background()
        text(slide,6.15,3.,2.,.6,item.formula+' =',29,bold=True,name='result-label')
        matrix_table(slide,item.result_matrix,8.2,3.,3.,1.75)
        text(slide,.8,5.2,11.65,1.15,'\n'.join(item.bullets),21,min_size=18,name='worked-example')
    elif item.formula and kind=='example' and 2<=len(item.bullets)<=4:
        worked_example_layout(slide,item,language,dark)
    elif item.formula:
        if CURRENT_THEME.get()=='mathematical':box(slide,.65,4.42,11.9,.018,ACCENT)
        else:box(slide,.65,3.,11.9,1.35,'E9EAF8',CURRENT_THEME.get()!='technology')
        text(slide,.95,3.24,11.3,.88,item.formula,30,ACCENT,bold=True,min_size=22,name='formula')
        text(slide,.8,4.65,11.65,2.05,'\n'.join(item.bullets),21,min_size=18,name='formula-explanation')
    elif image:
        with Image.open(image) as source:
            scale=min(5.8/source.width,3.35/source.height);w,h=source.width*scale,source.height*scale
        slide.shapes.add_picture(str(image),Inches(6.75+(5.8-w)/2),Inches(3.1+(3.35-h)/2),width=Inches(w),height=Inches(h))
        text(slide,.65,3.1,5.6,3.35,'\n'.join(item.bullets),23,min_size=18,name='image-explanation')
    elif enabled() and item.bullets:
        render_body(slide,item,body_top)
    elif kind=='process' and len(item.bullets)<=3:
        height=3.35/len(item.bullets)
        for i,value in enumerate(item.bullets):
            box(slide,.75,3.05+i*height,.55,.55,ACCENT,True)
            text(slide,.87,3.16+i*height,.3,.3,str(i+1),15,theme()['dark'] if theme()['force_dark'] else 'FFFFFF',bold=True,min_size=15,name=f'step-{i}')
            text(slide,1.65,3.05+i*height,10.6,height-.15,value,24,min_size=18,name=f'process-{i}')
    elif kind in {'definition','comparison','example','explanation','takeaways','conclusion'} and item.bullets:
        from app.services.layout_engine import compose
        composition=compose(item)
        count=len(item.bullets)
        columns=composition.columns
        rows=(count+columns-1)//columns
        height=composition.body_height/rows
        if columns==2 and any(len(wrapped(value,5.37,18))*18*1.22>(height-.12)*72 for value in item.bullets):
            columns=1;rows=count;height=composition.body_height/rows
        for i,value in enumerate(item.bullets):
            x=.75+(i%columns)*6.1;y=composition.body_top+(i//columns)*height
            foreground='FFFFFF' if dark else INK
            box(slide,x,y,.05,min(.6,height-.2),ACCENT)
            text(slide,x+.28,y,5.45 if columns==2 else 11.3,height-.12,value,composition.font_size,foreground,min_size=18,name=f'explanation-{i}')
    else:cards(slide,item,dark)
    footer(slide,item,index,total,source_url,dark,language)
    notes=[item.speaker_notes]
    if enabled() and item.summary and not visible_summary(item):
        notes.append(item.summary)
    notes.extend(item.citations)
    if item.origin=='lecture':
        notes.append('Source timestamps (seconds): '+', '.join(map(str,item.source_timestamps)))
    if item.claim_ids:
        notes.append('Claim IDs: '+', '.join(map(str,item.claim_ids)))
    slide.notes_slide.notes_text_frame.text='\n'.join(filter(None,notes))


def inspect_geometry(prs):
    for index,slide in enumerate(prs.slides):
        for shape in slide.shapes:
            if shape.left<0 or shape.top<0 or shape.left+shape.width>prs.slide_width+1000 or shape.top+shape.height>prs.slide_height+1000:
                raise ValueError(f'Object outside slide {index+1}: {shape.name}')
        content=[s for s in slide.shapes if s.has_table or s.has_text_frame and s.text.strip()]
        for number,left in enumerate(content):
            for right in content[number+1:]:
                overlap_x=min(left.left+left.width,right.left+right.width)-max(left.left,right.left)
                overlap_y=min(left.top+left.height,right.top+right.height)-max(left.top,right.top)
                if overlap_x>Inches(.03) and overlap_y>Inches(.03):
                    raise ValueError(f'Overlapping content on slide {index+1}: {left.name} / {right.name}')
    return dict(slides=len(prs.slides),geometry='passed',content_overlap='passed',editable=True,aspect_ratio='16:9')


def _create_academic_pptx(deck,output,images=None,source_url=None):
    prs=Presentation();prs.slide_width=Inches(13.333);prs.slide_height=Inches(7.5)
    preflight=Presentation();preflight.slide_width=prs.slide_width;preflight.slide_height=prs.slide_height
    pages=[]
    items=[]
    for index,slide in enumerate(deck.slides):
        def add(start,stop):
            whole=start==0 and stop==len(slide.bullets)
            item=slide if whole else fragment(slide,start,stop)
            image=(images or {}).get(index)
            try:
                render_layout(preflight,item,index,len(deck.slides),image,source_url,deck.language)
            except LayoutOverflow as exc:
                if image or not can_split(slide) or stop-start<2:
                    raise LayoutOverflow(f'Slide {index+1} cannot be split at a safe claim boundary. {exc}') from exc
                middle=(start+stop)//2
                add(start,middle)
                add(middle,stop)
            else:
                pages.append(dict(slide_index=index,bullet_start=start,bullet_stop=stop))
                items.append((item,image))
        add(0,len(slide.bullets))
    if len(pages)>144:
        raise LayoutOverflow('The presentation exceeds 144 pages after splitting.')
    # LibreOffice and Office may resolve hyperlink colour from the theme,
    # overriding a run's RGB. Set both hyperlink roles in the native theme.
    for part in prs.part.package.iter_parts():
        if str(part.partname).startswith('/ppt/theme/') and str(part.partname).endswith('.xml'):
            root=etree.fromstring(part.blob)
            for role in ['hlink','folHlink']:
                element=root.find('.//'+qn('a:clrScheme')+'/'+qn('a:'+role))
                if element is not None:
                    element.clear();etree.SubElement(element,qn('a:srgbClr'),val=theme()['accent'])
            part._blob=etree.tostring(root,encoding='UTF-8',xml_declaration=True,standalone=True)
    prs.core_properties.title=deck.lecture_title;prs.core_properties.subject='LectureFlow AI — local educational presentation'
    for index,(item,image) in enumerate(items):
        render_layout(prs,item,index,len(items),image,source_url,deck.language)
        if index==0 and item.layout=='title' and not item.bullets:
            # A factual roadmap comes from the existing slide headings.
            from app.services.professional_layouts import enabled
            topics=list(dict.fromkeys(s.title.split(' · ')[0] for s in deck.slides[1:] if s.origin=='lecture'
                                      and not item.title.casefold().endswith(s.title.casefold())))[:3]
            for number,title in enumerate(topics):
                x=.75+number*4.12
                if enabled():
                    box(prs.slides[-1],x,5.12,3.62,.024,ACCENT)
                    text(prs.slides[-1],x,5.36,3.62,.99,title,19,MUTED,min_size=17,name=f'roadmap-{number}')
                else:
                    box(prs.slides[-1],x,4.5,3.8,.025,ACCENT)
                    roadmap_dark=theme().get('cover_dark',deck.theme!='premium') or theme()['force_dark']
                    text(prs.slides[-1],x,4.9,3.8,1.1,title,20,'CBD5E8' if roadmap_dark else MUTED,min_size=17,name=f'roadmap-{number}')
    inspect_geometry(prs)
    temporary=Path(output).with_suffix('.tmp.pptx');prs.save(temporary)
    from app.storage import atomic_replace
    inspect_geometry(Presentation(temporary));atomic_replace(temporary,output)
    return pages


def create_academic_pptx(deck,output,images=None,source_url=None):
    token=CURRENT_THEME.set(deck.theme)
    try:return _create_academic_pptx(deck,output,images,source_url)
    finally:CURRENT_THEME.reset(token)
