"""Copy the two saved Draft examples into a separate, writable demo store."""
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile


ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / 'data' / 'quality'
TARGET = QUALITY / 'defense-demo' / 'data'
EXAMPLES = {
    '4241de8b-cdfc-40a2-9eef-39be9c49bae8': 'v163-demo-polish-20261121-v6',
    'e89357e1-56aa-4e5a-8371-aa3e84d81f60': 'karakhan-draft-reviewed-20261124',
}
FILES = ('result.json', 'input.mp4', 'notes.docx', 'original-transcript.json',
         'transcript.txt', 'transcript.srt')


def prepare():
    if TARGET.is_dir():
        return
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='prepare-', dir=TARGET.parent) as work:
        staging = Path(work) / 'data'
        staging.mkdir()
        with sqlite3.connect(staging / 'jobs.sqlite3') as target_db:
            target_db.execute('CREATE TABLE jobs (id TEXT PRIMARY KEY, updated REAL NOT NULL, payload TEXT NOT NULL)')
            for job_id, example in EXAMPLES.items():
                source = QUALITY / example / 'data'
                uri = (source / 'jobs.sqlite3').as_uri() + '?mode=ro'
                with sqlite3.connect(uri, uri=True) as source_db:
                    row = source_db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
                if not row or json.loads(row[2])['status'] != 'draft':
                    raise ValueError(f'No saved Draft job in {source} for {job_id}')
                job = source / 'jobs' / job_id
                copy = staging / 'jobs' / job_id
                copy.mkdir(parents=True)
                for name in FILES:
                    shutil.copy2(job / name, copy / name)
                shutil.copytree(job / 'draft', copy / 'draft')
                target_db.execute('INSERT INTO jobs VALUES (?, ?, ?)', row)
        target_db.close()
        staging.rename(TARGET)


if __name__ == '__main__':
    prepare()
