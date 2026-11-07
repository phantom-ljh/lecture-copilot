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


@pytest.mark.parametrize('source,target,rejected', [
    ('The discount rate is 8 percent.', '折现率为8个百分点。', True),
    ('The rate is 8%.', '利率为８個百分點。', True),
    ('The rate is 0.5 per cent.', '利率为0.5个百分点。', True),
    ('The rate changed by 8 percentage points.', '利率变动8%。', True),
    ('The rate changed by 8 percentage points.', '利率变动百分之8。', True),
    ('The discount rate is 8 percent.', '折现率为8%。', False),
    ('The discount rate is 8 percent.', '折现率为百分之8。', False),
    ('The rate changed by 8 percentage points.', '利率变动8个百分点。', False),
    ('The rate is 8 percent.', '应写8%，不是8个百分点。', False),
    ('The rate was 10 percent and is now 18 percent.', '利率增加8个百分点。', False),
    ('The rate is 8 percent; it rose 8 percentage points.', '利率增加8个百分点。', False),
    ('There are 8 participants.', '误写为8个百分点。', False),
    ('The rate is eight percent.', '利率为8个百分点。', False),
    ('The rate is 8 percent.', '利率为10个百分点。', False),
])
def test_percent_points_guard_is_narrow_and_does_not_rewrite(source, target, rejected):
    evidence = SimpleNamespace(segments=[SimpleNamespace(id='0:0', text=source)])
    draft = SummaryDraft(points=[{'text': target, 'citations': ['0:0']}])
    before = draft.model_dump_json()
    if rejected:
        with pytest.raises(ValueError, match='percent'):
            validate_generated_terms(draft, evidence)
    else:
        validate_generated_terms(draft, evidence)
    assert draft.model_dump_json() == before


def test_uncited_percentage_points_do_not_excuse_rate_unit_change():
    source = SimpleNamespace(segments=[
        SimpleNamespace(id='0:0', text='The rate is 8 percent.'),
        SimpleNamespace(id='0:1', text='Another rate increased by 8 percentage points.')])
    draft = SummaryDraft(points=[{'text': '折现率为8个百分点。', 'citations': ['0:0']}])
    with pytest.raises(ValueError, match='percent'):
        validate_generated_terms(draft, source)


@pytest.mark.parametrize('target', ['这不是8个百分点。', '不能把它写作8%而非8个百分点。'])
def test_explicit_negative_or_comparison_is_not_rejected(target):
    from lecture_copilot.summaries.quality import validate_percent_units
    validate_percent_units(target, 'The rate is 8 percent.')


@pytest.mark.parametrize('source,target,rejected', [
    ('Use displacement, not distance, to calculate average velocity.', '计算平均速率应使用位移，而非路程。', True),
    ('Use displacement to calculate average velocity.', '使用位移计算平均速度。', False),
    ('Average velocity is not average speed.', '平均速率不是这里的概念。', False),
    ('Use distance to calculate average speed.', '使用路程计算平均速率。', False),
    ('Average velocity is discussed.', '平均速度并非平均速率。', False),
])
def test_average_velocity_cannot_be_relabelled_as_speed(source, target, rejected):
    evidence = SimpleNamespace(segments=[SimpleNamespace(id='0:0', text=source)])
    draft = SummaryDraft(points=[{'text': target, 'citations': ['0:0']}])
    if rejected:
        with pytest.raises(ValueError, match='terminology'):
            validate_generated_terms(draft, evidence)
    else:
        validate_generated_terms(draft, evidence)


@pytest.mark.parametrize('citations,rejected', [(['0:2'], True), (['0:1', '0:2'], False)])
def test_correct_number_requires_citation_to_its_evidence(citations, rejected):
    source = SimpleNamespace(segments=[
        SimpleNamespace(id='0:0', text='The first slide shows 50 participants.'),
        SimpleNamespace(id='0:1', text='Correction: the final sample contains 45 participants.'),
        SimpleNamespace(id='0:2', text='Use the corrected sample size in the summary.')])
    draft = SummaryDraft(points=[{'text': '最终样本为45人。', 'citations': citations}])
    if rejected:
        with pytest.raises(ValueError, match='supporting citation'):
            validate_generated_terms(draft, source)
    else:
        validate_generated_terms(draft, source)


@pytest.mark.parametrize('cited,target,uncited', [
    ('Five participants withdrew.', '5人退出。', 'There are 5 boxes.'),
    ('Forty-five participants remained.', '45人留下。', 'There are 45 boxes.'),
    ('共有四十五人。', '共有45人。', 'There are 45 boxes.'),
    ('The price is 12 and cost is 7.', '差额为5。', 'The difference is 5.'),
    ('This is a provisional observation.', '属于初步观察。', 'There are 45 participants.'),
])
def test_citation_guard_does_not_claim_to_check_arithmetic_or_written_numbers(cited, target, uncited):
    from lecture_copilot.summaries.quality import validate_numeric_citation_scope
    validate_numeric_citation_scope(target, cited, uncited)
