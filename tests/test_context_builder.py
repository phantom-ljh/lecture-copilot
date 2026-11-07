from uuid import uuid4

import pytest
from pydantic import ValidationError

from lecture_copilot.context.builder import ContextBuildError, RuleBasedContextBuilder
from lecture_copilot.context.models import CourseContextPack
from lecture_copilot.ingestion.models import (
    ElementKind,
    ParsedDocument,
    ParsedElement,
    SourceDocument,
    SourceFormat,
    SourceLocator,
)
from lecture_copilot.models import Course


def document(*items: tuple[ElementKind, str], name="course.docx") -> ParsedDocument:
    source = SourceDocument(
        filename=name,
        source_format=SourceFormat.DOCX,
        media_type="application/octet-stream",
        size_bytes=1,
        sha256="a" * 64,
    )
    return ParsedDocument(
        source=source,
        parser_name="synthetic",
        elements=[
            ParsedElement(
                source_document_id=source.id,
                element_index=i,
                kind=kind,
                text=text,
                locator=SourceLocator(page_number=2),
                additional_locators=[SourceLocator(page_number=3)],
            )
            for i, (kind, text) in enumerate(items)
        ],
    )


def test_accounting_course_context_is_grounded_and_round_trips() -> None:
    doc = document(
        (ElementKind.TITLE, "Management Accounting"),
        (ElementKind.HEADING, "Budgeting"),
        (
            ElementKind.PARAGRAPH,
            (
                "  Depreciation: allocation of asset cost.\n"
                "Cost Volume Profit (CVP)\nGST (Goods and Services Tax)"
            ),
        ),
        (ElementKind.FORMULA, "Contribution = Revenue - Variable cost"),
    )
    pack = RuleBasedContextBuilder().build(Course(name="Accounting"), [doc])
    restored = CourseContextPack.model_validate_json(pack.model_dump_json())
    assert [entry.name for entry in restored.topics] == ["Management Accounting", "Budgeting"]
    assert restored.glossary[0].term == "Depreciation"
    assert restored.glossary[0].definition == "allocation of asset cost."
    assert restored.glossary[0].review_required
    assert [(entry.acronym, entry.expansion) for entry in restored.acronyms] == [
        ("CVP", "Cost Volume Profit"),
        ("GST", "Goods and Services Tax"),
    ]
    assert restored.formulas[0].text.startswith("Contribution")
    assert "CVP" in restored.asr_phrase_hints
    for entry in [*restored.topics, *restored.glossary, *restored.acronyms, *restored.formulas]:
        for evidence in entry.evidence:
            original = doc.elements[evidence.element_index]
            assert evidence.quote == original.text[evidence.start_char : evidence.end_char]
            assert evidence.source_document_id == doc.source.id
            assert evidence.element_id == original.id
            assert evidence.additional_locators[0].page_number == 3


def test_physics_and_chinese_explicit_definitions_without_inferred_formulas() -> None:
    doc = document(
        (ElementKind.HEADING, "Reciprocal lattice"),
        (
            ElementKind.PARAGRAPH,
            (
                "Phonon means a quantum of lattice vibration.\n"
                "波矢：描述波传播方向和空间频率的矢量。\nE = hf\nFCC BCC are mentioned only."
            ),
        ),
        (ElementKind.PARAGRAPH, "Face Centered Cubic (FCC)\nIncorrect Long Form (ABC)"),
    )
    pack = RuleBasedContextBuilder().build(Course(name="Solid State Physics"), [doc])
    assert [entry.term for entry in pack.glossary] == ["Phonon", "波矢"]
    assert [entry.acronym for entry in pack.acronyms] == ["FCC"]
    assert pack.formulas == []


def test_repeated_entries_merge_evidence_but_conflicts_remain_visible() -> None:
    documents = [
        document((ElementKind.PARAGRAPH, "Tax: government levy.\nGoods and Services Tax (GST)")),
        document((ElementKind.PARAGRAPH, "Tax: government levy.\nGeneral Sales Tax (GST)")),
        document((ElementKind.PARAGRAPH, "Tax: a different definition.")),
    ]
    pack = RuleBasedContextBuilder().build(Course(name="Tax"), documents)
    assert len(pack.glossary) == 2
    assert len(pack.glossary[0].evidence) == 2
    assert len(pack.acronyms) == 2
    assert "conflicting_glossary_definitions" in pack.warnings
    assert "conflicting_acronym_expansions" in pack.warnings
    assert pack.asr_phrase_hints.count("GST") == 1


def test_topics_preserve_sections_and_do_not_become_glossary_definitions() -> None:
    doc = document((ElementKind.HEADING, "Budget: Overview"))
    doc.elements[0].locator.section_path = ["Accounting", "Budget: Overview"]
    pack = RuleBasedContextBuilder().build(Course(name="Accounting"), [doc])
    assert pack.topics[0].section_path == ["Accounting", "Budget: Overview"]
    assert pack.glossary == []


def test_hyphenated_expansions_and_function_word_initials_are_supported() -> None:
    doc = document(
        (
            ElementKind.PARAGRAPH,
            """Cost-Volume-Profit (CVP)
Certificate of Entitlement (COE)
GST (Goods and Services Tax)""",
        )
    )
    pack = RuleBasedContextBuilder().build(Course(name="Course"), [doc])
    assert [(entry.acronym, entry.expansion) for entry in pack.acronyms] == [
        ("CVP", "Cost-Volume-Profit"),
        ("COE", "Certificate of Entitlement"),
        ("GST", "Goods and Services Tax"),
    ]


def test_no_text_and_parser_limitations_remain_visible() -> None:
    doc = document((ElementKind.IMAGE, ""))
    doc.warnings = ["no_text_extracted", "pdf_native_text_only"]
    pack = RuleBasedContextBuilder().build(Course(name="Unknown subject"), [doc])
    assert "no_readable_text" in pack.warnings
    assert "no_explicit_topics" in pack.warnings
    assert pack.sources[0].warnings == doc.warnings
    assert not pack.asr_phrase_hints


def test_fingerprint_ignores_reparse_ids_but_changes_with_text() -> None:
    original = document((ElementKind.PARAGRAPH, "Tax: government levy."))
    reparsed = original.model_copy(deep=True)
    reparsed.source.id = uuid4()
    reparsed.elements[0].id = uuid4()
    reparsed.elements[0].source_document_id = reparsed.source.id
    builder = RuleBasedContextBuilder()
    course = Course(name="Tax")
    first = builder.build(course, [original])
    assert first.content_fingerprint == builder.build(course, [reparsed]).content_fingerprint
    reparsed.elements[0].text = "Tax: changed meaning."
    assert first.content_fingerprint != builder.build(course, [reparsed]).content_fingerprint


def test_duplicate_ids_and_input_budget_are_rejected() -> None:
    doc = document((ElementKind.PARAGRAPH, "a" * 1_000_001))
    builder = RuleBasedContextBuilder()
    with pytest.raises(ContextBuildError, match="IDs must be unique"):
        builder.build(Course(name="Course"), [doc, doc])
    with pytest.raises(ContextBuildError, match="text/metadata limit"):
        builder.build(Course(name="Course"), [doc])
    with pytest.raises(ContextBuildError, match="between 1 and 20"):
        builder.build(Course(name="Course"), [])


def test_pack_rejects_evidence_with_unknown_document() -> None:
    doc = document((ElementKind.HEADING, "Physics"))
    pack = RuleBasedContextBuilder().build(Course(name="Course"), [doc])
    data = pack.model_dump(mode="json")
    data["topics"][0]["evidence"][0]["source_document_id"] = str(uuid4())
    with pytest.raises(ValidationError, match="reference a context source"):
        CourseContextPack.model_validate(data)


def test_flattened_syllabus_keeps_lesson_topics_without_fake_definitions():
    text = ("  Week 2: Accounting equation and GAAP\r\n"
            " Lecture No:1.7 Walkthrough of Balance Sheet I\r\n"
            "INTENDED AUDIENCE: Any Interested Learners\r\n"
            "Assets: resources controlled by a business.\r\n"
            "Cost Volume Profit (CVP)")
    doc = document((ElementKind.PARAGRAPH, text))
    pack = RuleBasedContextBuilder().build(Course(name="Financial Accounting"), [doc])
    assert [entry.term for entry in pack.glossary] == ['Assets']
    assert [entry.name for entry in pack.topics] == [
        'Week 2: Accounting equation and GAAP',
        'Lecture No:1.7 Walkthrough of Balance Sheet I']
    assert [entry.acronym for entry in pack.acronyms] == ['CVP']
    assert 'course_outline_metadata_not_glossary' in pack.warnings
    for entry in [*pack.topics, *pack.glossary, *pack.acronyms]:
        evidence = entry.evidence[0]
        assert text[evidence.start_char:evidence.end_char] == evidence.quote
        assert evidence.locator.page_number == 2
        assert evidence.additional_locators[0].page_number == 3
        assert evidence.source_document_id == doc.source.id


@pytest.mark.parametrize('label,meaning', [
    ('Lecture number', 'an identifier attached to a lecture.'),
    ('Week', 'a period of seven days.'),
    ('Lecture notes', 'written notes used in class.'),
    ('Week 2 costs', 'expenses incurred in the second week.'),
])
def test_structure_rules_preserve_actual_definitions(label, meaning):
    doc = document((ElementKind.PARAGRAPH, f'{label}: {meaning}'))
    pack = RuleBasedContextBuilder().build(Course(name='Definitions'), [doc])
    assert [(entry.term, entry.definition) for entry in pack.glossary] == [(label, meaning)]
    assert not pack.topics


def test_outline_topic_dedup_preserves_multiple_source_locations():
    doc = document((ElementKind.PARAGRAPH, 'Lecture No:1.7 Balance Sheet'),
                   (ElementKind.LIST_ITEM, 'Lecture No:1.7 Balance Sheet'))
    pack = RuleBasedContextBuilder().build(Course(name='Syllabus'), [doc])
    assert not pack.glossary and len(pack.topics) == 1
    assert [item.element_index for item in pack.topics[0].evidence] == [0, 1]
