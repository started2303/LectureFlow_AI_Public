import json
from app.models.schemas import Deck,Slide
from app.models.content import QualityReport
from app.services import presentation_checkpoint as checkpoint
from test_academic_notes import source


def test_export_retry_restores_approved_deck_and_rejects_changed_claims(tmp_path):
    transcript,content,education=source()
    deck=Deck(lecture_title='Alphabet',language='en',keywords=['alphabet'],slides=[
        Slide(title='Alphabet',layout='title',source_timestamps=[0]),
        *[Slide(title=title,bullets=[c.text],source_timestamps=c.source_timestamps,claim_ids=[c.id])
          for title,c in zip(['Alphabet symbols','Message structure','Fixed length coding'],content.claims)]])
    report=QualityReport(status='passed',issues=[],checks=[],generator_model='fixture',verifier_model='fixture',
        language_report={'status':'passed','requested':'en'},claim_report={'texts':{str(c.id):c.text for c in content.claims}})
    checkpoint.write(tmp_path,'version',deck,report)
    assert checkpoint.read(tmp_path,'version',content,transcript,education,'en')
    assert checkpoint.read(tmp_path,'changed policy',content,transcript,education,'en') is None
    path=tmp_path/'presentation-checkpoint.json';value=json.loads(path.read_text(encoding='utf8'))
    value['payload']['deck']['slides'][1]['bullets'][0]='A message contains identical symbols.'
    value['payload']['quality']['claim_report']['texts']['0']='A message contains identical symbols.'
    value['sha256']=checkpoint.digest(value['payload']);path.write_text(json.dumps(value),encoding='utf8')
    assert checkpoint.read(tmp_path,'version',content,transcript,education,'en') is None
