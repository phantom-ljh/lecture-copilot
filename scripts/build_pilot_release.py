"""Build a model-free server wheel + operator documents, without private data."""
import hashlib
import json
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
out = root / 'dist'
out.mkdir(exist_ok=True)
with tempfile.TemporaryDirectory() as temporary:
    build = Path(temporary)
    subprocess.run([sys.executable, '-m', 'pip', 'wheel', '--no-deps', '--wheel-dir', str(build), str(root)], check=True)
    wheel, = build.glob('*.whl')
    files = {wheel.name: wheel.read_bytes()}
    for name in ['docs/pilot_release.md', 'docs/five_round_delivery_20261025.md',
                 'docs/hosting_registration_20261026.md', 'docs/summary_native_20261026.md', 'docs/free_models.md', 'docs/local_setup.md', 'docs/network_browser_client.md']:
        files[Path(name).name] = (root / name).read_bytes()
    manifest = {
        'release': 'private-classroom-pilot-3',
        'source_commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip(),
        'source_dirty': bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=root, text=True)),
        'includes_models': False, 'includes_private_data': False,
        'public_deployment_verified': False, 'real_one_hour_endurance_verified': False,
        'sha256': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    files['manifest.json'] = (json.dumps(manifest, indent=2) + '\n').encode()
    target = out / 'lecture-copilot-private-pilot-3.zip'
    with zipfile.ZipFile(target, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    print(target)
