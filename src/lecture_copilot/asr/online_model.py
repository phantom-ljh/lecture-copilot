"""Local, hash-pinned English online Transducer assets; no downloader or remote code."""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from lecture_copilot.asr.online import HASH, OnlineUnavailable

ROLES = ('encoder', 'decoder', 'joiner', 'tokens', 'license')


@dataclass(frozen=True)
class OnlineModel:
    sha256: str
    model_id: str
    revision: str
    license_id: str
    files: dict


def load_model_manifest(path, expected_sha256):
    """Operator pins the manifest separately; each local role is verified before load."""
    try:
        path = Path(path)
        if type(expected_sha256) is not str or not HASH.fullmatch(expected_sha256):
            raise ValueError('manifest checksum required')
        with path.open('rb') as stream:
            data = stream.read(16385)
        if len(data) > 16384 or hashlib.sha256(data).hexdigest() != expected_sha256:
            raise ValueError('manifest checksum mismatch')
        manifest = json.loads(data)
        if (set(manifest) != {'schema_version', 'model_id', 'revision', 'license_id', 'source_url', 'language', 'files'}
                or manifest['schema_version'] != 'online-transducer-v1'
                or manifest['language'] != 'en'
                or type(manifest['model_id']) is not str
                or not re.fullmatch(r'[A-Za-z0-9_/.-]{1,160}', manifest['model_id'])
                or type(manifest['revision']) is not str
                or not re.fullmatch(r'[0-9a-f]{40}', manifest['revision'])
                or manifest['license_id'] not in ('Apache-2.0', 'MIT')
                or set(manifest['files']) != set(ROLES)):
            raise ValueError('unsupported model manifest')
        url = urlsplit(manifest['source_url'])
        if (url.scheme != 'https' or url.hostname not in ('huggingface.co', 'github.com')
                or url.username or url.password or url.query or url.fragment or url.port
                or manifest['revision'] not in url.path):
            raise ValueError('pinned public source required')
        root, files, total_bytes = path.parent.resolve(), {}, 0
        names = set()
        for role in ROLES:
            entry = manifest['files'][role]
            if (type(entry) is not dict or set(entry) != {'name', 'sha256'}
                    or type(entry['name']) is not str or entry['name'] in ('.', '..')
                    or not re.fullmatch(r'[A-Za-z0-9_.-]{1,120}', entry['name'])
                    or type(entry['sha256']) is not str or not HASH.fullmatch(entry['sha256'])
                    or entry['name'] in names):
                raise ValueError('invalid local model role')
            asset = root / entry['name']
            if asset.is_symlink() or asset.resolve().parent != root or not asset.is_file():
                raise ValueError('flat local regular model files required')
            size = asset.stat().st_size
            total_bytes += size
            if not 0 < size <= (131072 if role == 'license' else 4194304 if role == 'tokens' else 2147483648):
                raise ValueError('bounded nonempty model files required')
            if total_bytes > 1073741824:
                raise ValueError('online CPU bundle exceeds one GiB asset budget')
            with asset.open('rb') as stream:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            if actual != entry['sha256']:
                raise ValueError('model role checksum mismatch')
            names.add(entry['name'])
            files[role] = asset
        return OnlineModel(expected_sha256, manifest['model_id'], manifest['revision'],
                           manifest['license_id'], files)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise OnlineUnavailable('complete verified local online model required') from error
