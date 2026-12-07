"""Conservative vocabulary screen; complements source entailment, not a truth proof."""
import re
from difflib import SequenceMatcher
from app.services.numeric_evidence import mentions,dimensions

HEADING_LABELS='определение определения понятие основные структура состав запись обозначение обозначения свойства операция операции пример результат результаты definition concept basic structure notation properties operation example result results анықтама ұғым негізгі құрылым белгілеу қасиеттері мысал нәтиже нәтижелері'


def heading_vocabulary_guard(text,source):
    if different_languages(text,source):return
    # Бөлім атаулары — тұжырым емес, мазмұнды жіктейтін белгілер.
    labels=HEADING_LABELS
    # Nominalisation is permitted only when the corresponding operation
    # is actually present. This does not add evidence to semantic review.
    if re.search(r'\bдел(?:ятся|ится|ить|им|ят)\b',source,re.I):labels+=' делимость делимости'
    try:
        _check_vocabulary(text,source+' '+labels)
    except ValueError:
        # Semantic heading review remains responsible for checking meaning.
        # Do not weaken source_vocabulary_guard for factual assertions.
        from difflib import SequenceMatcher
        missing = missing_vocabulary(text,source+' '+labels)
        source_words = re.findall(r'[^\W\d_]+',(source+' '+labels).casefold(),re.UNICODE)
        for word in missing:
            if not any(
                SequenceMatcher(None,word,known).ratio() >= 0.78
                and word[:3] == known[:3]
                for known in source_words
            ):
                raise

FUNCTION_WORDS=set('который которая которые которого которой является являются состоит состоят данном случае контексте осуществляется представляет представляют содержится содержатся каждый каждого каждая каждое заключаются определяется указывает результат результатом полученной полученный арқылы болып табылады тұрады ретінде аталады анықталады берілген consists called represents defined contains'.split())


def missing_vocabulary(text,source):
    words=lambda s:re.findall(r'[^\W\d_]+',s.casefold(),re.UNICODE)
    roots={w[:4] for w in words(source) if len(w)>=4}
    short={w for w in words(source) if len(w)==3}
    return sorted({w for w in words(text) if len(w)>=6 and w not in FUNCTION_WORDS and w[:4] not in roots
                   and not any(w.startswith(root) for root in short)})


def different_languages(text,source):
    def script(value):
        if re.search('[әғқңөұүһі]',value,re.I):return 'kk'
        if re.search('[а-яё]{2}',value,re.I):return 'ru'
        if re.search('[a-z]{3}',value,re.I):return 'en'
        return None
    left,right=script(text),script(source)
    return bool(left and right and left!=right)


def source_vocabulary_guard(text,source):
    """Жаңа ғылыми сөздерді сүзу — мағыналық тексеруге қосымша шектеу."""
    # A same-language lexical screen cannot establish multilingual entailment.
    # Cross-language claims still require numeric, scientific and model review.
    if different_languages(text,source):return
    _check_vocabulary(text,source)


def _check_vocabulary(text,source):
    added=missing_vocabulary(text,source)
    if added:
        raise ValueError('Use the scientific vocabulary of the cited speech; ungrounded words: '+', '.join(added))


def translation_term_guard(text,source):
    """A small high-confidence terminology veto, never an entailment verdict.

    Only for translation of ONE complete verified assertion: extraction may
    legitimately select a subset of a longer source, translation may not lose
    its defining terms. Unknown terminology still requires semantic review.
    """
    terms={
        'matrix':r'матриц\w*|matri(?:x|ces)',
        'number':r'чис(?:л|ел)\w*|количеств\w*|сан\w*|numbers?|counts?',
        'arbitrary':r'произвольн\w*|arbitrary|кез\s+келген|еркін\w*|ерікті\w*',
        'brackets':r'скоб\w*|жақша\w*|brackets?|parenthes\w*',
        'row':r'строк\w*|қатар\w*|жол\w*|rows?',
        'column':r'столб\w*|баған\w*|columns?',
        'index':r'индекс\w*|indices|indexes?',
        'transpose':r'транспон\w*|transpos\w*',
        'commutative':r'коммутатив\w*|commutativ\w*|ауыстырымд\w*',
        'associative':r'ассоциатив\w*|associativ\w*|терімді\w*|тіркесімді\w*',
        'distributive':r'распределитель\w*|дистрибутив\w*|distributiv\w*|үлестір\w*',
    }
    concepts=lambda s:{name for name,pattern in terms.items() if re.search(r'\b(?:'+pattern+r')\b',s,re.I)}
    before,after=concepts(source),concepts(text)
    formal={'transpose','commutative','associative','distributive'}
    context=bool(re.search(r'матриц\w*|matri(?:x|ces)',source,re.I)) or bool(before&formal) or {'row','column'}<=before
    context=context or (bool(re.search(r'элемент\w*|elements?|entries',source,re.I)) and bool(before&{'arbitrary','brackets','index'}))
    if not context:return
    translation_symbol_guard(text,source)
    if before!=after:
        raise ValueError('Translation changed mathematical terminology; missing='+str(sorted(before-after))+'; introduced='+str(sorted(after-before)))


def translation_symbol_guard(text,source):
    """Keep explicitly named mathematical variables, not prose articles.

    Cyrillic/Latin lookalikes normalize only for isolated mathematical labels;
    case and the source's variable/index identity remain significant.
    """
    lookalikes=str.maketrans({'А':'A','а':'a','В':'B','Е':'E','е':'e','К':'K','М':'M','Н':'H','О':'O','о':'o',
                             'Р':'P','р':'p','С':'C','с':'c','Т':'T','У':'Y','у':'y','Х':'X','х':'x'})
    pattern=r"(?<![\w’'])([A-Za-zΑ-ωАаВЕеКМНОоРрСсТУуХх])(?=-|[^\w’']|$)"
    def symbols(value,contextual=False):
        result=set()
        for match in re.finditer(pattern,value):
            letter=match[1]
            before=value[max(0,match.start()-35):match.start()]
            after=value[match.end():match.end()+30]
            named=re.search(r'(?:матриц\w*|matri(?:x|ces)|индекс\w*|index|число|сан|коэффициент\w*)\s*$',before,re.I)
            count=re.match(r'\s*(?:строк\w*|столб\w*|rows?\b|columns?\b|қатар\w*|баған\w*)',after,re.I)
            greek=bool(re.fullmatch('[Α-ω]',letter))
            if not contextual or greek or named or (letter.isascii() and count):result.add(letter.translate(lookalikes))
        return result
    missing=symbols(source,True)-symbols(text)
    added=symbols(text,True)-symbols(source)
    if missing or added:
        raise ValueError('Translation changed mathematical variables/indices; missing='+str(sorted(missing))+'; introduced='+str(sorted(added)))


def near_duplicate(left,right):
    """Text similarity alone cannot establish duplicate mathematical facts."""
    if set(mentions(left))!=set(mentions(right)):return False
    if dimensions(left)!=dimensions(right):return False
    signs=lambda s:re.findall(r'[+−\-=≠<>≤≥×*/²³]',s)
    if signs(left)!=signs(right):return False
    symbols=lambda s:set(re.findall(r'\b[A-Za-zΑ-ω]\b',s))
    if symbols(left)!=symbols(right):return False
    negative=lambda s:bool(re.search(r'\b(not|no|не|нет|емес|жоқ)\b',s,re.I))
    if negative(left)!=negative(right):return False
    normalized=lambda s:' '.join(re.findall(r'\w+',s.casefold()))
    a,b=normalized(left),normalized(right)
    if a==b:return True
    # Retain a changed scientific noun/adjective rather than merging assertions
    # merely because a long common sentence makes their edit distance small.
    auxiliary=set('the a an is are это является являются болып табылады'.split())
    def roots(value):
        return {word[:4] if re.search('[а-яәғқңөұүһі]',word) else word
                for word in re.findall(r'[^\W\d_]+',value.casefold()) if len(word)>2 and word not in auxiliary}
    return roots(left)==roots(right) and SequenceMatcher(None,a,b).ratio()>.9

