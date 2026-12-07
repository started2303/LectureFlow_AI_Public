import json
from app.models.claims import AtomicClaim
from app.models.content import VerifiedLecture
from app.models.schemas import Transcript,Segment
from app.services import academic_cache


def checkpoint():
    texts=['The alphabet in this lecture example contains 33 symbols.',
           'The message in this lecture example contains 20 symbols.',
           'The binary alphabet in this lecture example contains 2 symbols.']
    transcript=Transcript(language='en',model='fixture',device='fixture',segments=[Segment(start=i*10,end=i*10+8,text=text) for i,text in enumerate(texts)])
    claims=[AtomicClaim(id=i,text=text,topic='Alphabet',kind='property',source_ids=[i],source_quotes=[text],source_timestamps=[i*10]) for i,text in enumerate(texts)]
    return transcript,VerifiedLecture(language='en',claims=claims,concepts=[],excluded_segments=[])


def test_planning_retry_reuses_source_bound_academic_content(tmp_path):
    transcript,content=checkpoint()
    academic_cache.write(tmp_path,'writing-version-1',content,transcript)
    assert academic_cache.read(tmp_path,'writing-version-1',transcript)==content
    assert academic_cache.read(tmp_path,'writing-version-2',transcript) is None
    transcript.segments[0].text='Changed by the user.'
    assert academic_cache.read(tmp_path,'writing-version-1',transcript) is None


def test_writing_checkpoint_revalidates_numbers_even_with_valid_checksum(tmp_path):
    transcript,content=checkpoint()
    academic_cache.write(tmp_path,'key',content,transcript)
    path=tmp_path/'academic-cache.json';value=json.loads(path.read_text(encoding='utf8'))
    value['content']['claims'][0]['text']='The alphabet contains 13 symbols.'
    value['sha256']=academic_cache.digest(value['content'])
    path.write_text(json.dumps(value),encoding='utf8')
    assert academic_cache.read(tmp_path,'key',transcript) is None
