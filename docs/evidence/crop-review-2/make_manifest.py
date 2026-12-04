"""Run AFTER the last commit; publish output in PR #548 without another commit."""
import hashlib
import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone

root = Path(__file__).resolve().parents[3]
def git(*args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()

if git('status', '--porcelain'):
    raise SystemExit('Refusing manifest for a dirty worktree')
paths = ['services/post_render.py', 'services/post_render_jobs.py', 'routers/post_renders.py',
         'tests/test_crop_review.py', 'tests/test_good_boy_crop.py',
         'tests/test_crop_round2.py', 'tests/test_pool_supplied_worker_contract.py', 'REPORT.md',
         'docs/evidence/crop-review-2/make_manifest.py', 'docs/evidence/crop-review-2/verify-round2.sh']
paths += [str(p.relative_to(root)) for p in sorted(Path(__file__).parent.glob('*.log'))]
print(json.dumps({
    'generated_at_utc': datetime.now(timezone.utc).isoformat(),
    'head': git('rev-parse', 'HEAD'), 'base': git('rev-parse', '4e64c9f'),
    'auth179': git('rev-parse', 'origin/pr179'),
    'worktree': 'clean', 'python': sys.version,
    'packages': {n: importlib.metadata.version(n) for n in ['pytest', 'pydantic', 'fastapi', 'Pillow', 'numpy']},
    'ffmpeg': subprocess.check_output(['ffmpeg', '-version'], text=True).splitlines()[0],
    'sha256': {p: hashlib.sha256((root / p).read_bytes()).hexdigest() for p in paths}
}, indent=2))
