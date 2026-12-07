"""Bounded multilingual numeric evidence screen; semantic entailment remains required.

An ordinal is an ordered label, not a cardinal quantity. Neither can provide
evidence for a percentage, date or mathematical index. No text is rewritten.
"""
import re
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache

VERSION = 'numeric-evidence-v6'
KK = 'нөл бір екі үш төрт бес алты жеті сегіз тоғыз он'.split()
RU = 'ноль один два три четыре пять шесть семь восемь девять десять'.split()
EN = 'zero one two three four five six seven eight nine ten'.split()
CARDINAL = {word: i for words in (KK, RU, EN) for i, word in enumerate(words)}
CARDINAL.update({'нуль': 0, 'одна': 1, 'одно': 1, 'одну': 1, 'одного': 1,
                 'одной': 1, 'одним': 1, 'одному': 1,
                 'две': 2, 'двух': 2, 'трех': 3, 'трёх': 3,
                 'eleven': 11, 'twelve': 12, 'thirteen': 13, 'fourteen': 14,
                 'fifteen': 15, 'sixteen': 16, 'seventeen': 17, 'eighteen': 18, 'nineteen': 19})
for words in ('жиырма отыз қырық елу алпыс жетпіс сексен тоқсан',
              'двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто',
              'twenty thirty forty fifty sixty seventy eighty ninety'):
    CARDINAL.update({word: i * 10 for i, word in enumerate(words.split(), 2)})
CARDINAL.update({'hundred': 100, 'сто': 100, 'жүз': 100,
                 'thousand': 1000, 'тысяча': 1000, 'мың': 1000})
ORDINAL = {}
for i, root in enumerate('перв втор трет четверт пят шест седьм восьм девят десят'.split(), 1):
    for ending in ('ый', 'ой', 'ий', 'ое', 'ая', 'яя', 'ые', 'ого', 'его', 'ому', 'ему', 'ом', 'ем', 'ую', 'юю', 'ым', 'им', 'ых', 'их'):
        ORDINAL[root + ending] = i
ORDINAL.update({word:3 for word in 'третья третье третьего третьей третью третьи третьих третьему третьим третьем'.split()})
for i, word in enumerate('бірінші екінші үшінші төртінші бесінші алтыншы жетінші сегізінші тоғызыншы оныншы'.split(), 1):
    for ending in ('', 'нің', 'ның', 'ге', 'ға', 'ден', 'дан', 'ні', 'ны'):
        ORDINAL[word + ending] = i
ORDINAL.update({word: i for i, word in enumerate('first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth'.split(), 1)})
for word, value in zip(KK, range(11)):
    for ending in ('ге', 'ға', 'ке', 'қа', 'ді', 'ды', 'ті', 'ты', 'ден', 'дан', 'тен', 'тан', 'нің', 'ның', 'дің', 'дың', 'тің', 'тың'):
        CARDINAL[word + ending] = value

@dataclass(frozen=True)
class NumericMention:
    value: str
    role: str
    unit: str = ''


def canonical(value):
    number = Decimal(value.replace('−', '-').replace(',', '.'))
    return format(number.normalize(), 'f')


def noun_role(text):
    patterns = {'row': r'строк|строк[аиуе]|ряд|қатар|жол|rows?',
                'column': r'столб|баған|columns?', 'index': r'индекс|indices|index',
                'element': r'элемент|elements?', 'number': r'числ|сан|numbers?',
                'matrix': r'матриц|matri(?:x|ces)', 'period': r'periods?\b',
                'shell': r'(?:electron\s+)?shells?\b'}
    found=[]
    for role, pattern in patterns.items():
        match=re.search(r'\b(?:' + pattern + r')', text, re.I)
        if match:found.append((match.start(),role))
    return min(found)[1] if found else ''


@lru_cache(maxsize=4096)
def mentions(text):
    original=text
    text = text.casefold().replace('−', '-').replace('ё','е')
    # Indefinite determiners are not the quantitative "one".
    text = re.sub(r'\bбір(?=\s+(?:түрі|нәрсе|бөлігі)\b)', '   ', text)
    text = re.sub(r'\bқандай\s+да\s+бір\b', lambda m: ' ' * len(m[0]), text)
    text = re.sub(r'\bбелгілі\s+бір\b', lambda m: ' ' * len(m[0]), text)
    # Kazakh reciprocal pronouns mean "each other", not the quantity one.
    text = re.sub(r'\bбір[-‑–]бір(?:і|іне|ін|імен|інен)\b',lambda m:' '*len(m[0]),text)
    occupied = []; result = []

    def add(start, stop, value, role, unit=''):
        if any(start < b and stop > a for a, b in occupied):
            return
        occupied.append((start, stop)); result.append(NumericMention(value, role, unit))

    # A literal Kazakh quantity, not a derived conversion. The inflected form
    # occurs in the saved lecture's spoken calculation ("бір жарымды").
    for match in re.finditer(r'\bбір\s+жарым(?:ды|ға|нан|ның)?\b',text):
        add(*match.span(),'1.5','quantity')

    for match in re.finditer(r'\b(\d{4})-(\d{2})-(\d{2})\b|\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b', text):
        parts = match.groups()
        year, month, day = parts[:3] if parts[0] else (parts[5], parts[4], parts[3])
        add(*match.span(), f'{year}-{int(month):02}-{int(day):02}', 'date')
    for match in re.finditer(r'\b[a-z](?:_\{?(\d+(?:,\d+)?)\}?|([₀₁₂₃₄₅₆₇₈₉]+)|(\d{1,3}))(?!\w)', text):
        index = next(s for s in match.groups() if s is not None).translate(str.maketrans('₀₁₂₃₄₅₆₇₈₉', '0123456789'))
        add(*match.span(), index, 'index', 'symbol:'+original[match.start()])
    for match in re.finditer(r'\b[a-z](?:\^\{?([-+]?\d+)\}?|([⁰¹²³⁴⁵⁶⁷⁸⁹]+))(?!\w)',text):
        power=next(s for s in match.groups() if s is not None).translate(str.maketrans('⁰¹²³⁴⁵⁶⁷⁸⁹','0123456789'))
        add(*match.span(),canonical(power),'power','symbol:'+original[match.start()])
    for match in re.finditer(r'(?<!\w)(\d+)(?:st|nd|rd|th|-(?:й|я|е|ый|ой|ий|ое|ая|ші|шы))(?!\w)', text):
        add(*match.span(), canonical(match[1]), 'ordinal', noun_role(text[match.end():match.end()+22]))
    tokens = list(re.finditer(r'[-+]?\d+(?:[.,]\d+)?(?:e[-+]?\d+)?|[^\W\d_]+', text, re.UNICODE))
    parallel_unit, parallel_end = '', 0
    i = 0
    while i < len(tokens):
        token = tokens[i]; word = token[0]; i += 1
        if any(token.start() < b and token.end() > a for a, b in occupied):
            continue
        role = 'quantity'; end = token.end()
        if word in ORDINAL:
            value = str(ORDINAL[word]); role = 'ordinal'
        elif word in CARDINAL:
            value = CARDINAL[word]
            while i < len(tokens) and tokens[i][0] in CARDINAL | ORDINAL:
                nxt = tokens[i]; gap = text[end:nxt.start()]
                if gap.strip(' -') or '\n' in gap:
                    break
                n = CARDINAL.get(nxt[0], ORDINAL.get(nxt[0]))
                # Compose only conventional tens/units or hundred/thousand.
                if n in (100, 1000): value = max(1, value) * n
                elif value >= 100 and 0 < n < 100 and value % 100 == 0: value += n
                elif value==10 and word=='он' and any(nxt[0].startswith(root) for root in KK[1:10]) and 0<n<10:
                    value += n
                elif value >= 20 and 0 < n < 10 and value % 10 == 0: value += n
                else: break
                if nxt[0] in ORDINAL: role = 'ordinal'
                end = nxt.end(); i += 1
                if role == 'ordinal': break
            value = str(value)
        elif re.fullmatch(r'[-+]?\d+(?:[.,]\d+)?(?:e[-+]?\d+)?', word):
            value = canonical(word)
        else:
            continue
        before = text[max(0, token.start()-20):token.start()]
        after = text[end:end+30]
        if re.search(r'\b(?:минус|minus|negative)\s*$', before):
            value = '-' + value.lstrip('+-')
        unit = ''
        if role == 'ordinal':
            # "в первой — две строки": the noun after a dash belongs to the next
            # clause. An elliptical ordinal takes the role of the parallel
            # ordinal earlier in the same sentence ("во второй матрице ...").
            clause = re.split(r'[—–;…]', after, maxsplit=1)
            unit = noun_role(clause[0])
            if not unit and len(clause) > 1 and parallel_unit and '.' not in text[parallel_end:token.start()]:
                unit = parallel_unit
            if unit:
                parallel_unit, parallel_end = unit, end
        elif re.match(r'\s*(?:%|процент\w*|percent\w*|пайыз\w*)', after):
            role = 'percent'
        elif re.match(r'\s*‰', after):
            role = 'permille'
        elif re.search(r'(?:№|#|\bномер\w*|\bindex|\bиндекс\w*)\s*$', before):
            role = 'index'; unit = noun_role(before)
        elif (re.search(r'\b(?:строк\w*|столб\w*|row|column)\s*$', before) and
              not re.match(r'\s*(?:элемент\w*|числ\w*|element\w*|number\w*|entr\w*)', after)):
            # "строка два" is an ordinal; "в строке три элемента" counts elements.
            role = 'ordinal'; unit = noun_role(before)
        elif re.search(r'\b(?:в|in)\s*$', before) and re.match(r'\s*(?:году|year)', after):
            role = 'date'; unit = 'year'
        if role=='quantity':
            noun=re.match(r'\s*([^\W\d_]+)',after)
            if noun:unit=noun_role(noun[1])
        add(token.start(), end, value, role, unit)
    # A shared quantity in "one row OR column" applies to both alternatives.
    # Do not propagate ordinals or unrelated quantities across conjunctions.
    shape=r'(?:строк\w*|столб\w*|rows?|columns?|жол\w*|қатар\w*|баған\w*)'
    for match in re.finditer(r'\b(\w+)\s+('+shape+r')\s+(?:или|or|немесе)\s+('+shape+r')',text):
        number,first,second=match.groups()
        value=str(CARDINAL[number]) if number in CARDINAL else canonical(number) if number.isdecimal() else None
        if value is None:continue
        first_role,second_role=noun_role(first),noun_role(second)
        if first_role!=second_role and NumericMention(value,'quantity',first_role) in result:
            result.append(NumericMention(value,'quantity',second_role))
    return tuple(result)


@lru_cache(maxsize=4096)
def unsupported_mentions(text, source):
    evidence = mentions(source)
    return tuple(m for m in mentions(text) if not any(
        m.value == e.value and m.role == e.role and
        (not m.unit or m.unit==e.unit or not e.unit and m.role!='ordinal') for e in evidence))


def numeric_guard(text, source):
    unsupported = unsupported_mentions(text, source)
    if unsupported:
        values = sorted({m.value for m in unsupported})
        roles = ', '.join(sorted({m.role + (':' + m.unit if m.unit else '') for m in unsupported}))
        raise ValueError(f'Claim introduces unsupported numbers {values} ({roles}). Claim: {text[:250]}. Cited evidence: {source[:500]}. Preserve numeric roles and cite the correct source_ids.')
    if not dimensions(text)<=dimensions(source):
        raise ValueError('Unsupported matrix dimensions: preserve ordered row and column counts')
    witnesses=matrix_shapes(source)
    for entities,rows,columns in matrix_shapes(text):
        if entities and not any((rows,columns)==(r,c) and (not names or entities&names)
                                for names,r,c in witnesses):
            raise ValueError('Matrix dimensions belong to a different matrix; preserve the named or ordinal subject')


def _matrix_subject(prefix):
    entities=set()
    subjects=list(re.finditer(r'\b(?:матриц\w*|matri(?:x|ces))\b',prefix,re.I))
    if not subjects:return frozenset()
    last=subjects[-1]
    ordinal=re.search(r'([^\W\d_]+)\s*$',prefix[:last.start()])
    if ordinal and ordinal[1].casefold() in ORDINAL:entities.add('ordinal:'+str(ORDINAL[ordinal[1].casefold()]))
    name=re.match(r'\s+([A-Za-z])\b',prefix[last.end():])
    if name:entities.add('symbol:'+name[1])
    return frozenset(entities)


@lru_cache(maxsize=4096)
def matrix_shapes(text):
    """Literal shape notation or explicitly adjacent ordered row/column counts.

    A dimension is a data encoding, not a multiplication result. Never combine
    row and column quantities from separate sentences or different subjects.
    """
    words='|'.join(sorted((re.escape(w) for w in CARDINAL),key=len,reverse=True))
    count=r'(?:\d+|(?:'+words+r')(?:\s+(?:'+words+r')){0,2})'
    pattern=(r'\b('+count+r')\s+(?:строк\w*|rows?|жол\w*|қатар\w*)\s+(?:и|and|және)\s+'
             '('+count+r')\s+(?:столб\w*|columns?|баған\w*)')
    shapes=[]
    matches=[(m,m[1],m[2]) for m in re.finditer(r'(?<!\w)(\d+)\s*[xх×]\s*(\d+)(?!\w)',text)]
    for match in re.finditer(pattern,text,re.I):
        prefix=text[max(text.rfind('.',0,match.start())+1,text.rfind(';',0,match.start())+1,match.start()-90):match.start()]
        if not re.search(r'матриц|matri(?:x|ces)',prefix,re.I):continue
        values=[mentions(word+' строк') for word in match.groups()]
        if any(len(v)!=1 or v[0].role!='quantity' or not v[0].value.isdecimal() for v in values):continue
        matches.append((match,values[0][0].value,values[1][0].value))
    for match,rows,columns in matches:
        prefix=text[max(text.rfind('.',0,match.start())+1,text.rfind(';',0,match.start())+1,match.start()-90):match.start()]
        shapes.append((_matrix_subject(prefix),canonical(rows),canonical(columns)))
    return tuple(shapes)


def dimensions(text):
    return {(rows,columns) for _,rows,columns in matrix_shapes(text)}


def ordinal_label(text):
    """A tiny closed grammar for labels only, never complete assertions."""
    words=text.casefold().strip().rstrip('.').split()
    if words[:1]==['the']:words=words[1:]
    nouns={'число':'number','сан':'number','number':'number',
           'элемент':'element','element':'element','строка':'row','жол':'row','row':'row',
           'столбец':'column','баған':'column','column':'column','индекс':'index','index':'index'}
    if len(words)!=2 or words[1] not in nouns:return None
    found=mentions(' '.join(words))
    if len(found)!=1 or found[0].role!='ordinal':return None
    return found[0].value,nouns[words[1]]


def equivalent_ordinal_label(text,source):
    label=ordinal_label(text)
    return label is not None and label==ordinal_label(source)


def formula_guard(text, source):
    # Compare explicit symbolic relations including operators/case; never infer
    # an equation from spoken numbers, or accept one because its digits match.
    normalize = lambda s: re.sub(r'\s+', '', s).replace('−', '-').replace('×', '*').replace('·', '*')
    atom = r'(?:[A-Za-zΑ-ω][A-Za-z0-9_{}^ᵀ²³]*|[-−]?\d+(?:[.,]\d+)?|[()])'
    expression = atom + r'(?:\s*[+*/×·−-]\s*' + atom + r')*'
    relation = expression + r'\s*(?:=|≠|≤|≥|<|>)\s*' + expression
    found = list(re.finditer(relation, text))
    for match in found:
        if normalize(match[0]) not in normalize(source):
            raise ValueError('Unverified formula/equation: preserve source symbols, operators and letter case')
    symbol = r'(?:[A-Za-zΑ-ω](?:_\{?[A-Za-z0-9,]+\}?|[₀₁₂₃₄₅₆₇₈₉]+)?|\d+(?:[.,]\d+)?)'
    binary = r'(?<!\w)' + symbol + r'(?:\s*[+*/×·−^\-]\s*' + symbol + r')+(?!\w)'
    dates=[m.span() for m in re.finditer(r'\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}[./]\d{1,2}[./]\d{4}\b',text)]
    for match in re.finditer(binary,text):
        if any(a<=match.start() and match.end()<=b for a,b in dates):continue
        prefix=text[max(0,match.start()-50):match.start()]
        if re.search(r'размер|dimension|size',prefix,re.I) and dimensions(match[0]) and dimensions(match[0])<=dimensions(source):continue
        if normalize(match[0]) not in normalize(source):
            raise ValueError('Unverified formula: symbolic expression is absent from cited source')
    if any(op in text for op in ('=', '≠', '≤', '≥')) and not found:
        if normalize(text) not in normalize(source):
            raise ValueError('Unverified formula: an incomplete symbolic relation cannot be reconstructed')
