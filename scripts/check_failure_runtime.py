"""Controlled failures with real local TCP and real PPTX filesystem I/O.

Does not stop Ollama, run an extra model, or alter existing job artifacts.
"""
import argparse
import json
from pathlib import Path
import socket
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app import storage
from app.models.content import Review
from app.models.schemas import Deck
from app.services import llm
from app.services.slides import create_pptx
import httpx


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--deck-job',required=True,help='Existing real generated deck, for export fault only')
    args=parser.parse_args()
    directory=Path('data/quality/runtime-failures');directory.mkdir(parents=True,exist_ok=True)
    original_client=httpx.Client
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    def unavailable_client(*a,**kwargs):
        kwargs['base_url']=f'http://127.0.0.1:{port}'
        kwargs['timeout']=1
        return original_client(*a,**kwargs)
    report={'network_test':'Real TCP failure at a closed loopback port; client destination injected; running Ollama unchanged'}
    with patch.object(llm.httpx,'Client',unavailable_client):
        try:
            llm.request_json(Review,'Connection diagnostic; no inference must execute')
        except llm.LocalInferenceError as exc:
            assert exc.code=='model_unavailable' and exc.retryable
            report['ollama_unavailable']=dict(error_code=exc.code,retryable=exc.retryable)
        else:raise AssertionError('Expected unavailable local transport')
    result=json.loads((storage.folder(args.deck_job)/'result.json').read_text(encoding='utf-8'))
    deck=Deck.model_validate(result['deck'])
    (directory/'blocked.tmp.pptx').mkdir(exist_ok=True)
    try:
        create_pptx(deck,directory/'blocked.pptx')
    except OSError as exc:
        report['pptx_write_failure']=dict(error_type=type(exc).__name__,source_job=args.deck_job,
                                        test='Real exporter, destination occupied by a directory; no model inference')
    else:raise AssertionError('Expected export filesystem failure')
    (directory/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))


if __name__=='__main__':main()
