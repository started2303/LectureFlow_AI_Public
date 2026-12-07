"""Copy two real saved jobs for integration checks without touching their artifacts."""
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings, ROOT


def prepare():
    target = ROOT / '.runtime' / 'extension-integration'
    target.mkdir(parents=True, exist_ok=True)
    ids = ['1022d49b-234c-4176-b599-7e94b7731914', '24934a27-af70-4f32-9c3a-82e352e1d461']
    hashes = {}
    with sqlite3.connect(f'file:{settings.data_dir / "jobs.sqlite3"}?mode=ro', uri=True) as source, sqlite3.connect(target/'jobs.sqlite3') as dest:
        dest.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, updated REAL NOT NULL, payload TEXT NOT NULL)')
        for job_id in ids:
            row = source.execute('SELECT id, updated, payload FROM jobs WHERE id=?', (job_id,)).fetchone()
            if not row: continue
            dest.execute('INSERT OR REPLACE INTO jobs VALUES (?, ?, ?)', row)
            directory = settings.data_dir/'jobs'/job_id
            for path in directory.rglob('*'):
                if not path.is_file() or path.suffix.lower() not in {'.json','.pptx','.pdf','.docx','.txt','.srt','.png'}: continue
                relative = path.relative_to(settings.data_dir)
                output = target/relative
                output.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, output)
                hashes[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    (target/'source-hashes.json').write_text(json.dumps(hashes, indent=2), encoding='utf-8')
    print(target)


if __name__ == '__main__': prepare()
