"""Build source-bound multi-sentence inputs without rewriting or aligning outputs."""
import json
from dataclasses import dataclass

from lecture_copilot.translation.models import TranslationRequest
from lecture_copilot.translation.review_suite import ReviewSuite, digest


@dataclass(frozen=True)
class ContextUnit:
    id: str
    source_text: str
    source_sha256: str
    sentence_ids: tuple[str, ...]


@dataclass(frozen=True)
class ContextBatch:
    units: tuple[ContextUnit, ...]
    parent_suite_sha256: str

    @property
    def sha256(self):
        return digest(json.dumps({
            'policy': 'five-sentence-context-v1', 'parent': self.parent_suite_sha256,
            'windows': [{'id': u.id, 'source_sha256': u.source_sha256,
                         'sentence_ids': u.sentence_ids} for u in self.units],
        }, sort_keys=True))


def context_batch(suite):
    # Revalidate even a previously constructed, subsequently mutated suite.
    suite = ReviewSuite.model_validate_json(suite.model_dump_json())
    by_id = {u.id: u for u in suite.units}
    units = []
    for window in suite.summary_windows:
        text = ' '.join(by_id[uid].source_text for uid in window.unit_ids)
        TranslationRequest(text=text)
        units.append(ContextUnit(window.id, text, digest(text), tuple(window.unit_ids)))
    return ContextBatch(tuple(units), suite.sha256)


def context_probes(suite, sentence_probes):
    """Presence somewhere in a window does not prove sentence-level alignment."""
    batch = context_batch(suite)
    windows = {uid: window.id for window in batch.units for uid in window.sentence_ids}
    return [{'unit_id': windows[p['unit_id']], 'concept': p['unit_id'] + ':' + p['concept'],
             'target_variants': list(p['target_variants'])} for p in sentence_probes]
