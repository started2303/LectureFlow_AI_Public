"""Explicit setup only. Runtime never downloads model weights."""
import argparse
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from faster_whisper.utils import download_model
from huggingface_hub import snapshot_download

KAZAKH_REPO = 'globalizator/gzwhisper-kazakh-ct2-int8'
KAZAKH_REVISION = 'c9d2052f428c4b12247f766aef29bd93452a1bda'

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', default=settings.asr_model, choices=['tiny', 'base', 'small', 'medium', 'large-v3', 'kazakh-turbo'])
    args = parser.parse_args()
    path = settings.model_dir / args.model
    if args.model == 'kazakh-turbo':
        snapshot_download(KAZAKH_REPO, revision=KAZAKH_REVISION, local_dir=path,
                          allow_patterns=['*.json', 'model.bin', '*.md', 'LICENSE', 'NOTICE'])
    else:
        download_model(args.model, output_dir=str(path))
    print(f'Whisper weights: {path}')
