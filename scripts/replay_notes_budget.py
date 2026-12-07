"""Replay saved SourceComparisons through the real request checkpoint layer.

Fixed-input measurement, not a prediction of a new repair trajectory or inference.
No source payloads are written to the summary. Audit files stay local.
"""
import argparse
from collections import Counter,defaultdict
import copy
import json
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import notes_coverage as c,llm
from app.services.structured_output import parse_model_json


def canonical(data,value):
    data=copy.deepcopy(data);value=copy.deepcopy(value)
    groups=defaultdict(list)
    for span in data['notes_sentences']:groups[span['note_id']].append(span)
    spans=[];mapping={}
    for note_id,group in enumerate(sorted(groups.values(),key=lambda group:' '.join(s['text'] for s in group))):
        for span in group:
            mapping[span['span_id']]=len(spans)
            spans.append(dict(span_id=len(spans),note_id=note_id,text=span['text']))
    data['notes_sentences']=spans
    for decision in value['decisions'].values():decision['note_span_ids']=[mapping[i] for i in decision['note_span_ids']]
    for invalid in value['invalid']:invalid['note_span_id']=mapping[invalid['note_span_id']]
    return data,value


def replay(analysis,directory):
    rows=json.loads(analysis.read_text(encoding='utf8'))['call_list']
    records=[json.loads((directory/'llm-audit'/r['file']).read_text(encoding='utf8')) for r in rows]
    counts=Counter(r['schema'] for r in records);runs={};duplicates=[]
    for stable in [False,True]:
        calls=[];keys=defaultdict(list)
        with tempfile.TemporaryDirectory() as temporary:
            for index,r in enumerate(records,1):
                if r['schema']!='SourceComparisons':continue
                prompt,data=r['messages'][-1]['content'].rsplit('\n',1);data=json.loads(data)
                value=parse_model_json(r['response']['message']['content'])
                if stable:data,value=canonical(data,value)
                def validate(result):
                    if set(result.decisions)!=set(data['source_units']):raise ValueError('Source unit loss')
                    selected=[i for d in result.decisions.values() for i in d.note_span_ids]+[i.note_span_id for i in result.invalid]
                    if any(not 0<=i<len(data['notes_sentences']) for i in selected):raise ValueError('Invalid sentence address')
                def request(schema,*args,**kwargs):
                    calls.append(index);result=schema.model_validate(value);validate(result);return result
                def blocked(*a,**k):raise AssertionError('Network forbidden during replay')
                with patch.object(llm,'request_json',request),patch.object(socket.socket,'connect',blocked):
                    c._request(c.SourceComparisons,prompt,data,validate,Path(temporary),{'replay':'fixed-recorded-input'},
                               model=r['model'],system=r['messages'][0]['content'])
                keys[c._digest(dict(prompt=prompt,data=data))].append(index)
        runs['after' if stable else 'before']=len(calls)
        if stable:duplicates=[v for v in keys.values() if len(v)>1]
    return dict(total_recorded=len(records),by_schema=dict(counts),source_comparison_requests=runs,
        saved=runs['before']-runs['after'],equivalent_call_groups=duplicates,
        fixed_input_total_after=len(records)-(runs['before']-runs['after']),
        limitation='Only canonical ordering measured, on the same saved requests. No new model verdicts, ASR, or full pipeline. Other 85 calls held constant; changed repair trajectory is not simulated.')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('analysis',type=Path);p.add_argument('job_dir',type=Path)
    p.add_argument('--report',required=True,type=Path);a=p.parse_args()
    result=replay(a.analysis,a.job_dir);a.report.parent.mkdir(parents=True,exist_ok=True)
    a.report.write_text(json.dumps(result,indent=2),encoding='utf8');print(json.dumps(result,indent=2))
