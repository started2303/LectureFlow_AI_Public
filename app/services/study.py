"""Notes and source-bound cloze exercises. No additional factual generation."""
import hashlib
import json
import re
import time
from collections import Counter
from zipfile import ZipFile,ZIP_DEFLATED
from xml.etree.ElementTree import Element,SubElement,tostring
from app import storage

LABELS={
    'kk':dict(title='Дәріс конспектісі',scope='Презентация материалдары бойынша қысқаша жазба. Дәріс тұжырымдары мен қосымша материалдар бөлек көрсетілген.',lecture='Дәрістен',supplement='Қосымша материал',source='Дереккөз',exercise='Бос орынды толтырыңыз',answer='Бастапқы тұжырым'),
    'ru':dict(title='Конспект лекции',scope='Конспект по материалам презентации. Утверждения лекции и дополнительные материалы отмечены отдельно.',lecture='Из лекции',supplement='Дополнительный материал',source='Источник',exercise='Заполните пропуск',answer='Исходное утверждение'),
    'en':dict(title='Lecture notes',scope='Notes based on the presentation. Lecture assertions and additional material are identified separately.',lecture='From the lecture',supplement='Additional material',source='Source',exercise='Fill in the blank',answer='Original assertion'),
}
for language,label in {'kk':'Дереккөзге редакторлық ескерту','ru':'Редакторское замечание к источнику',
                       'en':'Editorial source note'}.items():
    LABELS[language]['source_note']=label
STOP=set('матрица матрицы матрицаның матрицалар matrix matrices который которая которые является представляет собой данном после также каждый этого этом үшін болып табылады болады және немесе арқылы сәйкесінше бізде жалпы әрбір берген lecture that this with from into each after then these which there their числа число элемент элементтер элементы'.split())


def fingerprint(result):
    deck={k:v for k,v in result['deck'].items() if k!='theme'}
    return hashlib.sha256(json.dumps(dict(version=2,deck=deck,quality=result.get('quality',{}),
        verified_content=result.get('verified_content'),education=result.get('educational_content'),notes_key=(result.get('notes') or {}).get('key')),
        ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def from_verified(content,transcript,education,title):
    """Source-bound notes independent of slide planning or PowerPoint export."""
    from app.services.content import evidence_guard
    from app.services.academic_guard import validate_assertion
    sections=[];grouped={}
    for claim in content.claims:
        if claim.duplicate_of is not None:continue
        if not len(claim.source_ids)==len(claim.source_quotes)==len(claim.source_timestamps):raise ValueError('Incomplete notes provenance')
        for index,quote,at in zip(claim.source_ids,claim.source_quotes,claim.source_timestamps):
            if not 0<=index<len(transcript.segments):raise ValueError('Unknown notes source ID')
            segment=transcript.segments[index]
            if segment.text!=quote or segment.start!=at or segment.needs_review:raise ValueError('Notes source changed or needs review')
        proof=' '.join(claim.source_quotes);evidence_guard(claim.text,proof);validate_assertion(claim.text,proof)
        key=claim.topic.casefold().strip()
        if key not in grouped:
            section=dict(title=claim.topic,origin='lecture',text=[],source_timestamps=[],
                citations=[],formula='',matrix=[],result_matrix=[],claim_ids=[],claim_kinds=[],source_excerpts=[])
            grouped[key]=section;sections.append(section)
        section=grouped[key]
        section['text'].append(claim.text);section['claim_ids'].append(claim.id);section['claim_kinds'].append(claim.kind)
        section['source_timestamps']=list(dict.fromkeys(section['source_timestamps']+claim.source_timestamps))
        section['source_excerpts']=list(dict.fromkeys(section['source_excerpts']+claim.source_quotes))
    if education.language==content.language:
        for addition in education.additions:
            sections.append(dict(title=addition.topic,origin='supplement',text=[addition.text],source_timestamps=[],
                citations=[c.url for c in addition.citations],formula=addition.formula,matrix=addition.matrix,result_matrix=addition.result_matrix))
    from app.services.source_disposition import note_sections
    sections+=note_sections(content,transcript)
    scope={
        'kk':'Дереккөзбен салыстырылған дәріс тұжырымдары. Конспект бастапқы тілде; презентация бөлек дайындалады.',
        'ru':'Утверждения лекции, сопоставленные с источником. Конспект на языке исходной речи; презентация готовится отдельно.',
        'en':'Lecture assertions checked against their sources. Notes use the source language; the presentation is prepared separately.'}.get(content.language,'Source-checked lecture notes in the original speech languages. The presentation is prepared separately.')
    value=dict(title=title,language=content.language,scope=scope,sections=sections,questions=[],
        status='source_checked',origin='verified_lecture_claims')
    from app.services.lecture_coverage import analyze
    value['coverage']=analyze(content,transcript)
    if getattr(content,'draft_gaps',None):
        # Draft mode: these notes may only ever be written with the DRAFT label.
        value.update(draft=True,draft_places=len(content.draft_gaps))
    value['key']=hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
    return value


def build(result):
    deck=result['deck'];language=deck['language'];labels=LABELS.get(language,LABELS['kk'])
    sections=[]
    for slide in deck['slides']:
        if slide.get('layout')=='references' or slide.get('recap'):continue
        if slide['layout']=='title' and not slide['bullets']:continue
        sections.append(dict(title=slide['title'],origin=slide['origin'],text=slide['bullets'],
            source_timestamps=slide['source_timestamps'],citations=slide.get('citations',[]),
            formula=slide.get('formula',''),matrix=slide.get('matrix',[]),result_matrix=slide.get('result_matrix',[])))
        panel=slide.get('teaching')
        if panel:
            sections.append(dict(title=panel['title'],origin='supplement',text=panel['bullets'],source_timestamps=[],
                citations=panel['citations'],formula=panel['formula'],matrix=panel['matrix'],result_matrix=panel['result_matrix']))
    notes=None
    if result.get('verified_content') and result.get('transcript') and not result.get('quality',{}).get('manual_edits'):
        from app.models.content import VerifiedLecture,EducationalContent
        from app.models.schemas import Transcript
        # Notes are built from the full accepted source registry, independently
        # of slide grouping, translated-slide omissions or the chosen theme.
        source_content=VerifiedLecture.model_validate(result.get('notes_source_content') or result['verified_content'])
        source_transcript=Transcript.model_validate(result['transcript'])
        education=EducationalContent.model_validate(result.get('notes_education') or result.get('educational_content',{}))
        if result.get('notes',{}).get('origin')=='deep_academic_notes':
            from app.services.academic_notes import validate_saved
            notes=validate_saved(result['notes'],source_content,source_transcript,education)
        else:notes=from_verified(source_content,source_transcript,education,deck['lecture_title'])
        sections=notes['sections'];language=notes['language'];labels=LABELS.get(language,LABELS['kk'])
    sentences=[(section,text) for section in sections if section['origin']=='lecture' for text in section['text']]
    tokens=lambda text:re.findall(r'\b[^\W\d_]{5,24}\b',text,re.UNICODE)
    pool=list(dict.fromkeys(word for _,text in sentences for word in tokens(text) if word.casefold() not in STOP))
    frequency=Counter(word.casefold() for _,text in sentences for word in tokens(text))
    questions=[];used=set()
    for section,sentence in sentences:
        candidates=sorted((word for word in tokens(sentence) if word.casefold() not in STOP and word.casefold() not in used),
                          key=lambda word:(frequency[word.casefold()],-len(word)))
        if not candidates:continue
        answer=candidates[0]
        alternatives=[word for word in pool if word.casefold()!=answer.casefold() and word.casefold() not in sentence.casefold()]
        alternatives=list({word.casefold():word for word in alternatives}.values())
        if len(alternatives)<3:continue
        seed=hashlib.sha256(sentence.encode()).hexdigest()
        alternatives.sort(key=lambda word:hashlib.sha256((seed+word).encode()).hexdigest())
        choices=alternatives[:3]+[answer]
        choices.sort(key=lambda word:hashlib.sha256((word+seed).encode()).hexdigest())
        match=re.search(r'\b'+re.escape(answer)+r'\b',sentence)
        prompt=sentence[:match.start()]+'______'+sentence[match.end():]
        questions.append(dict(id=str(len(questions)),section=section['title'],prompt=prompt,choices=choices,
            correct=choices.index(answer),explanation=sentence,source_timestamps=section['source_timestamps']))
        used.add(answer.casefold())
        if len(questions)==8:break
    return dict(version=1,key=fingerprint(result),title=deck['lecture_title'],language=language,
        scope=notes['scope'] if notes else labels['scope'],sections=sections,questions=questions,method='source_bound_cloze',
        notes_quality=notes.get('notes_quality') if notes else None,notes_error=result.get('notes_error'),
        source_limitations=notes.get('source_limitations',[]) if notes else [],
        coverage=notes['coverage'] if notes else result.get('coverage_report'),
        presentation_coverage=result.get('coverage_report'),
        manual_edits=bool(result.get('quality',{}).get('manual_edits')))


def bundle(directory,result):
    path=directory/'study.json'
    if path.is_file():
        try:
            value=json.loads(path.read_text(encoding='utf-8'))
            if value.get('key')==fingerprint(result):return value
        except (OSError,ValueError):pass
    value=build(result);storage.write_json(path,value);return value


def public(value):
    return {**value,'questions':[{k:v for k,v in q.items() if k not in {'correct','explanation'}} for q in value['questions']]}


def grade(value,answers):
    ids={q['id'] for q in value['questions']}
    if set(answers)!=ids or any(not 0<=index<4 for index in answers.values()):raise ValueError('Answer every question using one available choice.')
    checked=[dict(id=q['id'],correct=answers[q['id']]==q['correct'],correct_choice=q['correct'],
        explanation=q['explanation'],source_timestamps=q['source_timestamps']) for q in value['questions']]
    return dict(score=sum(q['correct'] for q in checked),total=len(checked),questions=checked)


def notes_for_publication(notes, hold_ids):
    """Keep the saved checkpoint intact and withhold disputed paragraphs from publication."""
    if not notes or not hold_ids:
        return notes
    held=set(hold_ids)
    notice={'en':'This passage was withheld pending scientific review.',
            'ru':'Фрагмент исключён до научной проверки.',
            'kk':'Бұл үзінді ғылыми тексеруге дейін жарияланбайды.'}.get(notes['language'])
    sections=[]
    for section in notes['sections']:
        ids=section.get('paragraph_source_ids',[])
        if section['origin']=='supplement' or not any(held.intersection(row) for row in ids):
            sections.append(section)
            continue
        withheld=[bool(held.intersection(row)) for row in ids]
        sections.append({**section,'text':[notice if hide else text for text,hide in zip(section['text'],withheld)],
                         'source_excerpts':[],'formula':'','matrix':[],'result_matrix':[]})
    return {**notes,'sections':sections,'notes_quality':'needs_review'}


def write_docx(value,path,draft_label=None):
    """Minimal native OOXML: editable text, A4 and language-aware headings.

    Draft notes (value['draft']) are written ONLY with draft_label: it is the
    header of every page and the first line; the package is checked before it
    replaces anything, otherwise no document is created.
    """
    if value.get('draft') and not draft_label:
        raise ValueError('DRAFT notes cannot be written without the DRAFT label')
    namespace='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    relations='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    w=lambda name:'{'+namespace+'}'+name
    document=Element(w('document'));body=SubElement(document,w('body'))
    def paragraph(text,style=None,keep=False):
        p=SubElement(body,w('p'))
        properties=SubElement(p,w('pPr'))
        if style:SubElement(properties,w('pStyle'),{w('val'):style})
        SubElement(properties,w('widowControl'))
        SubElement(properties,w('keepLines'))
        SubElement(properties,w('spacing'),{w('after'):'80',w('line'):'264',w('lineRule'):'auto'})
        if keep:SubElement(properties,w('keepNext'))
        run=SubElement(p,w('r'));SubElement(run,w('t'),{'{http://www.w3.org/XML/1998/namespace}space':'preserve'}).text=text
    labels=LABELS.get(value['language'],LABELS['kk'])
    if draft_label:paragraph(draft_label,'Subtitle')
    paragraph(value['title'],'Title');paragraph(labels['title'],'Subtitle');paragraph(value['scope'])
    for section in value['sections']:
        grouped=bool(section['matrix'])
        paragraph(section['title'],'Heading1');paragraph(labels[section['origin']],'Caption',keep=True)
        for index,text in enumerate(section['text']):paragraph(text,keep=grouped or index==len(section['text'])-1)
        if section['formula'] and not section['matrix']:paragraph(section['formula'],keep=True)
        for index,matrix in enumerate([section['matrix'],section['result_matrix']]):
            if matrix:
                paragraph(('A' if index==0 else section['formula'] or 'Result')+' =','MatrixLabel')
                table=SubElement(body,w('tbl'));props=SubElement(table,w('tblPr'))
                columns=len(matrix[0]);SubElement(props,w('tblW'),{w('type'):'dxa',w('w'):str(columns*1000)})
                SubElement(props,w('tblLayout'),{w('type'):'fixed'})
                grid=SubElement(table,w('tblGrid'))
                for _ in range(columns):SubElement(grid,w('gridCol'),{w('w'):'1000'})
                borders=SubElement(props,w('tblBorders'))
                for side in ['top','left','bottom','right','insideH','insideV']:SubElement(borders,w(side),{w('val'):'single',w('sz'):'4',w('color'):'D9D9D9'})
                for row in matrix:
                    tr=SubElement(table,w('tr'))
                    for item in row:
                        cell=SubElement(tr,w('tc'));SubElement(SubElement(cell,w('tcPr')),w('tcW'),{w('type'):'dxa',w('w'):'1000'})
                        p=SubElement(cell,w('p'));SubElement(SubElement(p,w('pPr')),w('keepNext'))
                        SubElement(SubElement(p,w('r')),w('t')).text=str(item)
        sources=', '.join(f'{int(t)//60:02}:{int(t)%60:02}' for t in section['source_timestamps']) or '; '.join(section['citations'])
        paragraph(labels['source']+': '+sources,'Caption')
    if value.get('source_limitations'):
        paragraph({'kk':'Дереккөздегі анықталмаған тұстар','ru':'Неоднозначности источника',
                   'en':'Source ambiguities'}.get(value['language'],'Source ambiguities'),'Heading1')
        for item in value['source_limitations']:
            paragraph(item['text'],keep=True)
            sources=', '.join(f'{int(t)//60:02}:{int(t)%60:02}' for t in item['source_timestamps'])
            paragraph(labels['source']+': '+sources,'Caption')
    if value.get('source_attribution'):
        from app.services.source_attribution import lines
        paragraph('Source attribution','Heading1')
        for line in lines(value['source_attribution']):paragraph(line)
    sect=SubElement(body,w('sectPr'))
    header=None
    if draft_label:
        # The header repeats on every page of the (single) section.
        SubElement(sect,w('headerReference'),{w('type'):'default','{'+relations+'}id':'rIdDraftHeader'})
        header=Element(w('hdr'));hp=SubElement(header,w('p'))
        SubElement(SubElement(hp,w('pPr')),w('jc'),{w('val'):'center'})
        run=SubElement(hp,w('r'));rpr=SubElement(run,w('rPr'));SubElement(rpr,w('b'));SubElement(rpr,w('color'),{w('val'):'B71C1C'})
        SubElement(run,w('t')).text=draft_label
    SubElement(sect,w('pgSz'),{w('w'):'11906',w('h'):'16838'})
    SubElement(sect,w('pgMar'),{w('top'):'1134',w('right'):'1134',w('bottom'):'1134',w('left'):'1134'})
    styles=Element(w('styles'))
    defaults=SubElement(styles,w('docDefaults'));rpr=SubElement(SubElement(defaults,w('rPrDefault')),w('rPr'))
    SubElement(rpr,w('rFonts'),{w('ascii'):'Arial',w('hAnsi'):'Arial',w('cs'):'Arial'})
    SubElement(rpr,w('sz'),{w('val'):'22'});SubElement(rpr,w('color'),{w('val'):'000000'})
    for name,size in [('Title',36),('Subtitle',24),('Heading1',27),('Caption',18),('MatrixLabel',22)]:
        s=SubElement(styles,w('style'),{w('type'):'paragraph',w('styleId'):name});SubElement(s,w('name'),{w('val'):name})
        pp=SubElement(s,w('pPr'));SubElement(pp,w('spacing'),{w('before'):'200',w('after'):'100'})
        if name!='Caption':SubElement(pp,w('keepNext'))
        rp=SubElement(s,w('rPr'));SubElement(rp,w('sz'),{w('val'):str(size)});SubElement(rp,w('color'),{w('val'):'000000'})
        if name in {'Title','Heading1'}:SubElement(rp,w('b'))
    xml=lambda node:tostring(node,encoding='utf-8',xml_declaration=True)
    content_types='<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>'
    rels='<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
    doc_rels='<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rIdStyles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>'
    parts={'[Content_Types].xml':content_types,'_rels/.rels':rels,'word/document.xml':xml(document),'word/styles.xml':xml(styles),'word/_rels/document.xml.rels':doc_rels}
    if header is not None:
        parts['[Content_Types].xml']=content_types.replace('</Types>','<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/></Types>')
        parts['word/_rels/document.xml.rels']=doc_rels.replace('</Relationships>','<Relationship Id="rIdDraftHeader" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/></Relationships>')
        parts['word/header1.xml']=xml(header)
    temporary=path.with_suffix('.tmp.docx')
    with ZipFile(temporary,'w',ZIP_DEFLATED) as package:
        for name,data in parts.items():package.writestr(name,data)
    if draft_label and not draft_label_present(temporary,draft_label):
        temporary.unlink(missing_ok=True)
        raise ValueError('DRAFT label missing from the notes package; the document was not created')
    previous = _package_parts(path) if path.is_file() else None
    if previous is not None and previous == _package_parts(temporary):
        temporary.unlink()
        return
    try:archive_previous(path)
    except Exception:
        temporary.unlink(missing_ok=True);raise
    storage.atomic_replace(temporary,path)


def draft_label_present(path,label):
    """Every section has a header reference and every header carries the label."""
    from xml.etree.ElementTree import fromstring
    namespace='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    try:
        with ZipFile(path) as package:
            document=fromstring(package.read('word/document.xml'))
            headers=[package.read(n).decode('utf-8') for n in package.namelist() if n.startswith('word/header')]
    except Exception:return False
    sections=list(document.iter(namespace+'sectPr'))
    return bool(sections and headers) and all(s.find(namespace+'headerReference') is not None for s in sections) and all(label in h for h in headers)


def _package_parts(path):
    try:
        with ZipFile(path) as package:return {name:package.read(name) for name in sorted(package.namelist())}
    except Exception:return None


def archive_previous(path):
    """Keep the previous DOCX before publishing its replacement.

    Stored under <job>/notes-archive/<stem>-<UTC time>-<sha12>.docx and listed
    in manifest.jsonl with SHA256 and size. The copy is verified before the
    caller may replace the original; a failure keeps the previous file.
    """
    from pathlib import Path
    path=Path(path)
    if not path.is_file():return None
    data=path.read_bytes();digest=hashlib.sha256(data).hexdigest()
    archive=path.parent/'notes-archive';archive.mkdir(exist_ok=True)
    stamp=time.strftime('%Y%m%dT%H%M%SZ',time.gmtime())
    target=archive/f'{path.stem}-{stamp}-{digest[:12]}{path.suffix}'
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest()!=digest:
        partial=target.with_name(target.name+'.partial');partial.write_bytes(data)
        if hashlib.sha256(partial.read_bytes()).hexdigest()!=digest:
            partial.unlink(missing_ok=True);raise OSError('Notes archive integrity check failed; the previous notes are kept')
        storage.atomic_replace(partial,target)
    with (archive/'manifest.jsonl').open('a',encoding='utf-8') as stream:
        stream.write(json.dumps(dict(file=target.name,sha256=digest,bytes=len(data),archived_at=stamp,replaced=path.name),ensure_ascii=False)+'\n')
    return target
