from app.models.schemas import Segment
from app.services.segmentation import split_long_segment


def test_word_boundary_splitting_preserves_every_word_and_time():
    words=[dict(word=' сөз'+str(i),start=i,end=i+.9,probability=.9) for i in range(40)]
    source=Segment(start=0,end=40,text=''.join(w['word'] for w in words).strip(),words=words)
    split=split_long_segment(source)
    assert len(split)>1
    assert ' '.join(s.text for s in split)==source.text
    assert [w for s in split for w in s.words]==words
    assert split[0].start==source.start and split[-1].end==source.end
    assert all(a.end<=b.start for a,b in zip(split,split[1:]))


def test_incomplete_alignment_keeps_original_text():
    source=Segment(start=0,end=40,text='Бір сөз жоғалмауы керек.',words=[dict(word='Бір',start=0,end=1)])
    assert split_long_segment(source)==[source]
