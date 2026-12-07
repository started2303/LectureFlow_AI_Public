"""Explicit setup: download local Ollama weights, never called by runtime."""
import argparse
import json
import os
from pathlib import Path
os.environ.pop('SSLKEYLOGFILE',None)
import httpx


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--model',required=True,choices=[
        'qwen2.5:3b','qwen3:4b-instruct-2507-q4_K_M','qwen3:8b','qwen3:14b',
        'hf.co/mradermacher/Qwen3.5-9B-Kazakh-GGUF:Q4_K_M',
    ])
    args=parser.parse_args()
    last=None
    with httpx.Client(timeout=600,trust_env=False) as client:
        with client.stream('POST','http://127.0.0.1:11434/api/pull',json={'model':args.model,'stream':True}) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:continue
                item=json.loads(line)
                if item.get('error'):raise RuntimeError(item['error'])
                progress=(item.get('status'),int(item.get('completed',0)*100/item['total']) if item.get('total') else None)
                if progress!=last:print(progress,flush=True);last=progress
        # Preserve the exact local manifest, including digest and quantization.
        response=client.post('http://127.0.0.1:11434/api/show',json={'model':args.model})
        response.raise_for_status()
        tags=client.get('http://127.0.0.1:11434/api/tags');tags.raise_for_status()
        manifest=dict(requested_model=args.model,show=response.json(),
            installed=[m for m in tags.json()['models'] if m['name'].lower()==args.model.lower()])
        directory=Path(__file__).resolve().parents[1]/'data'/'model-setup'
        directory.mkdir(parents=True,exist_ok=True)
        target=directory/(args.model.replace('/','-').replace(':','-')+'.json')
        target.write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
        print('Local model manifest:',target,flush=True)
