"""Build a versioned model-free server candidate with exact source hashes."""
import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

DOCUMENTS = ('pilot_release.md', 'hosting_registration_20261026.md',
             'summary_native_20261026.md', 'free_models.md', 'local_setup.md',
             'network_browser_client.md', 'delivery_round4_20261103.md',
             'candidate_rc6_known_issues.md')


def build(root, output, source_base_commit):
    if not re.fullmatch(r'[0-9a-f]{40}', source_base_commit):
        raise ValueError('explicit full base commit required')
    version = tomllib.loads((root / 'pyproject.toml').read_text())['project']['version']
    output.mkdir(parents=True, exist_ok=True)
    target = output / f'lecture-copilot-{version}-server.zip'
    if target.exists():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory() as temporary:
        subprocess.run([sys.executable, '-m', 'pip', 'wheel', '--no-deps',
                        '--wheel-dir', temporary, str(root)], check=True, timeout=180)
        wheel, = Path(temporary).glob('*.whl')
        files = {wheel.name: wheel.read_bytes()}
    for name in DOCUMENTS:
        files[name] = (root / 'docs' / name).read_bytes()
    files['verify_install.py'] = (root / 'tests/installed_runtime_smoke.py').read_bytes()
    sources = [root / 'pyproject.toml', root / 'README.md', root / 'scripts/build_pilot_release.py',
               root / 'tests/installed_runtime_smoke.py']
    sources += [root / 'docs' / name for name in DOCUMENTS]
    sources += [p for p in sorted((root / 'src/lecture_copilot').rglob('*'))
                if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc']
    manifest = {
        'release': version, 'stage': 'candidate-not-final-acceptance',
        'source_base_commit': source_base_commit,
        'source_note': 'Base plus exact source SHA256 inventory; not a claim of a clean checkout.',
        'source_sha256': {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sources},
        'includes_models': False, 'includes_private_data': False,
        'public_deployment_verified': False, 'real_one_hour_endurance_verified': False,
        'preview_timeout_fixed': False, 'offline_dependencies_included': False,
        'sha256': {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }
    files['manifest.json'] = (json.dumps(manifest, indent=2) + '\n').encode()
    with target.open('xb') as stream, zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            info = zipfile.ZipInfo(name, (2026, 11, 4, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    target.with_suffix('.zip.sha256').write_text(hashlib.sha256(target.read_bytes()).hexdigest()
                                                + '  ' + target.name + '\n')
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-base-commit', required=True)
    parser.add_argument('--output', type=Path, default=Path('dist'))
    args = parser.parse_args()
    print(build(Path(__file__).resolve().parents[1], args.output, args.source_base_commit))


if __name__ == '__main__':
    main()
