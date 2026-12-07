"""Conservative vetoes for observed ambiguity classes, never replacement facts."""
import re

NUMBER_WORDS='нөл бір екі үш төрт бес алты жеті сегіз тоғыз он ноль один два три четыре пять шесть семь восемь девять десять zero one two three four five six seven eight nine ten'.split()
SEQUENCE=re.compile(r'\b(?:'+'|'.join(NUMBER_WORDS)+r')(?:\s+(?:'+'|'.join(NUMBER_WORDS)+r')){2,}\b',re.I)


def validate_assertion(text,proof):
    lower=text.casefold()
    if re.match(r'^(?:и\s+)?эти\s+два\s+произведен',lower):
        raise ValueError('Name the actual row, column and matrices instead of an unresolved these-products reference')
    if re.fullmatch(r'в первой матрице (?:первую|вторую|третью) строку, во второй матрице (?:первый|второй|третий) столбец[.!]?',lower.strip()):
        raise ValueError('A row/column selection instruction needs its stated verb, not a sentence fragment')
    # Observed accepted ASR fragments, not a replacement grammar model. A
    # verifier accepting a source quote cannot supply its missing subject.
    if re.search(r'^(?:ол\s+бізде|екінші\s+жол\s+бірінші\s+баған\s+ол|жалпы\s+түрде\s+а\s+иг)\b',lower):
        raise ValueError('Unfinished ASR fragment has no self-contained academic assertion; retain the source for review')
    if re.search(r'имиджи|имиджидің|кезінген элемент|орнау маусым|нөліп',lower):
        raise ValueError('Corrupted ASR terminology cannot be published as an academic assertion')
    if re.search(r'^(?:содан\s+кейін|затем|then)\s+[-+]?\d',lower):
        raise ValueError('An unfinished spoken digit list is not a self-contained scientific assertion')
    matrix=bool(re.search(r'матриц|\bmatrix\b|\bmatrices\b',lower))
    if matrix and re.search(r'^сумм\w*\s+транспонированных\s+матриц\s+можно\s+сложить\s+после\s+транспонирования[.!]?$',lower.strip()):
        raise ValueError('Tautological sum wording does not state the transposition identity; preserve the source instead of inventing the missing relation')
    if (matrix and 'элемент' in lower and re.search(r'сумм\w*\s+произведени\w*',lower)
            and not (re.search(r'строк|\brow',lower) and re.search(r'столб|\bcolumn',lower))
            and not re.search(r'[Σ∑]|\bsum\s*\(',lower)):
        raise ValueError('A matrix product step must identify the paired row and column, rather than an unspecified sum of products')
    if re.search(r'сабақ\w*.{0,20}ұнат|подпис\w*.{0,35}канал|канал.{0,25}(?:жазыл|тапсыр)|subscribe.{0,25}channel',lower):
        raise ValueError('A channel subscription request is lecture narration, not educational content')
    if matrix and re.search(r'вектор|\bvector',lower) and not re.search(r'строк|столб|жол|қатар|баған|\brow|\bcolumn|×',lower):
        raise ValueError('A matrix-to-vector assertion needs the stated row or column condition, not an unresolved reference to these matrices')
    if (matrix and re.search(r'(барлық|все|all|every).{0,35}(сандар|элемент|entries|elements).{0,25}(бөлек|әртүрлі|различ|different|distinct)',lower)
            and not re.search(r'берілген|осы\s+матриц|this\s+matrix|данн\w*\s+матриц',lower)):
        raise ValueError('Matrix entries are not universally distinct; keep an explicitly stated particular-example qualification')
    if (matrix and re.search(r'(барлық|все|all|every).{0,55}(?:бөлін|делят|divisib)',lower)
            and not re.search(r'берілген|осы\s+матриц|this\s+matrix|данн\w*\s+матриц|\bегер\b|\bесли\b|\bif\b|болса',lower)):
        raise ValueError('Divisibility of every matrix entry requires a particular matrix or an explicit condition')
    if re.search(r'^(?:жерде\s+не\s+байқалады|болады\s+элементтер\s+бойынша|бірде\s+сегіз\s+алатын)',lower):
        raise ValueError('Unfinished worked-example narration lacks a stated mathematical subject or result')
    if re.search(r'^вектор\s+баған\s+қатарда\s+берілген[.!]?$',lower):
        raise ValueError('Column-vector wording lacks its defining condition; do not publish an ASR fragment as a definition')
    if re.search(r'элементтері.{0,40}элементтері\s+болып\s+табылады',lower):
        raise ValueError('A tautological element statement does not explain a scientific concept')
    if re.search(r'тема\s+(?:урока|лекции)|сабақтың\s+т[еа]масы|дәрістің\s+тақырыбы|lesson topic|topic of (?:the )?(?:lesson|lecture)',lower):
        raise ValueError('A lesson-topic announcement is not an explanatory academic assertion')
    if (re.search(r'транспон\w*|transpos\w*',lower) and re.search(r'коммутатив\w*|commutativ\w*',lower)
            and re.search(r'и\s+последн\w*.{0,60}свойств\w*.{0,35}операци\w*.{0,20}над',proof,re.I)
            and '=' not in text):
        raise ValueError('Source switches from transposition to matrix-operation properties; the preceding subject does not support assigning the later commutativity claim to transposition.')
    associative=r'(?:ассоциатив\w*|associativ\w*|терімді\w*|тіркесімді\w*)'
    distributive=r'(?:распределитель\w*|дистрибутив\w*|distributiv\w*|үлестір\w*|таралу\s+заңы)'
    conflation=associative+r'\s+(?:или|немесе|or)\s+'+distributive
    if re.search(conflation,lower) or (re.search(associative+'|'+distributive,lower) and re.search(conflation,proof,re.I)):
        raise ValueError('Associativity and distributivity are distinct properties; the cited wording conflates them. Preserve the source for review, do not guess a correction.')
    if re.search(r'назарларыңызға|рахмет|сегодня.{0,60}познаком|бүгін.{0,70}таныс|thank you|today we|маңызды элементтерінің бірі',lower):
        raise ValueError('Lecture narration or a course-importance remark is not a substantive academic assertion')
    if SEQUENCE.search(text):
        raise ValueError('A spoken number list does not establish an unambiguous matrix, formula or result')
    if re.search(r'ләмбі|ләмбада|жаңа\s+маг\s+диагонал',lower):
        raise ValueError('Corrupted mathematical terminology needs acoustic or visual evidence; do not repeat it as a definition')
    diagonal=bool(re.search(r'бас\s+диагонал|главн\w*\s+диагонал|main diagonal',lower))
    counts=bool(re.search(r'(?:қатар|жол).{0,10}саны.{0,30}баған.{0,10}саны|количеств.{0,15}строк.{0,30}количеств.{0,15}столб|row count.{0,30}column count',lower))
    counts=counts or bool(re.search(r'қатар|жол|строк|\brows?\b',lower) and
        re.search(r'баған|столб|\bcolumns?\b',lower) and re.search(r'\bсаны\b|количеств|числ|\bcounts?\b',lower))
    if diagonal and counts and not re.search(r'индекс|indices|indexes',lower):
        raise ValueError('Diagonal membership cannot be defined by equal row and column counts; the source wording is ambiguous')
    if re.search(r'қарама-қарсы\s+элементтер.{0,30}жанама\s+диагонал',lower):
        raise ValueError('Opposite elements alone do not identify a secondary diagonal; the direction or index relation is missing')
    numeric_value=bool(re.search(r'элемент.{0,15}(?:бір|екі|үш|төрт|бес|алты|жеті|сегіз|тоғыз)\b.{0,15}болып',lower))
    if numeric_value and re.search(r'(?:элемент.{0,20})?ол\s+бізде\s*[.!?]*$',proof.casefold()):
        raise ValueError('The cited example ends before the element value is stated; indices are not values')
