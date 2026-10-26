from types import SimpleNamespace

import pytest

from lecture_copilot.summaries.models import SummaryDraft
from lecture_copilot.summaries.quality import validate_generated_terms


@pytest.mark.parametrize('source,target,rejected', [
    ('The discount rate is 5 percent.', '折旧率为5%。', True),
    ('DISCOUNT RATES vary.', '折舊率不同。', True),
    ('The discount rate is 5 percent.', '折现率为5%。', False),
    ('The discount rate is 5 percent.', '贴现率不是折旧率。', False),
    ('The discount rate differs from the depreciation rate.', '折旧率与前者不同。', False),
    ('The reciprocal lattice is defined in wavevector space.', '晶胞在波矢空间定义。', True),
    ('Reciprocal lattices are discussed.', '单胞是讨论对象。', True),
    ('The reciprocal lattice is defined in wavevector space.', '倒格子在波矢空间定义。', False),
    ('The reciprocal lattice is defined in wavevector space.', '倒易晶格不是晶胞。', False),
    ('Compare the reciprocal lattice and unit cell.', '此处比较晶胞。', False),
    ('A unit cell repeats.', '晶胞重复排列。', False),
    ('Depreciation is discussed.', '折旧率很重要。', False),
    ('Discount rates are discussed.', '这里只讨论 discount rates，不是折旧率。', False),
])
def test_narrow_confusions_and_explicit_comparisons(source, target, rejected):
    evidence = SimpleNamespace(segments=[SimpleNamespace(id='0:0', text=source)])
    draft = SummaryDraft(points=[{'text': target, 'citations': ['0:0']}])
    before = draft.model_dump_json()
    if rejected:
        with pytest.raises(ValueError, match='terminology'):
            validate_generated_terms(draft, evidence)
    else:
        validate_generated_terms(draft, evidence)
    assert draft.model_dump_json() == before


def test_uncited_text_cannot_excuse_conflicting_term():
    source = SimpleNamespace(segments=[
        SimpleNamespace(id='0:0', text='The discount rate is 5 percent.'),
        SimpleNamespace(id='0:1', text='Depreciation is a different topic.')])
    draft = SummaryDraft(points=[{'text': '折旧率为5%。', 'citations': ['0:0']}])
    with pytest.raises(ValueError):
        validate_generated_terms(draft, source)
