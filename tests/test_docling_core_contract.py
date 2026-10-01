import json

from docling_core.types.doc import (
    BoundingBox,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    TableCell,
    TableData,
)

from lecture_copilot.ingestion.docling_adapter import normalize_docling_document
from lecture_copilot.ingestion.models import ParsedDocument, SourceDocument, SourceFormat


def test_actual_docling_core_document_preserves_content_and_provenance() -> None:
    source = SourceDocument(
        filename="synthetic.pdf",
        source_format=SourceFormat.PDF,
        media_type="application/pdf",
        size_bytes=1,
        sha256="b" * 64,
    )
    doc = DoclingDocument(name="Synthetic course")
    provenance = ProvenanceItem(
        page_no=2,
        charspan=(0, 7),
        bbox=BoundingBox(l=10, t=80, r=50, b=20, coord_origin="BOTTOMLEFT"),
    )
    doc.add_text(label=DocItemLabel.TITLE, text="Physics", prov=provenance)
    doc.add_heading(text="Energy", level=1, prov=provenance)
    formula = doc.add_text(label=DocItemLabel.FORMULA, text="E = hf", prov=provenance)
    formula.prov.append(provenance.model_copy(update={"page_no": 3}))
    doc.add_table(
        data=TableData(
            num_rows=1,
            num_cols=2,
            table_cells=[
                TableCell(
                    text="Merged header",
                    row_span=1,
                    col_span=2,
                    start_row_offset_idx=0,
                    end_row_offset_idx=1,
                    start_col_offset_idx=0,
                    end_col_offset_idx=2,
                    column_header=True,
                )
            ],
        ),
        prov=provenance,
    )
    doc.add_picture(prov=provenance)

    parsed = normalize_docling_document(source, doc)
    # Round-trip domain JSON, rather than relying on Docling objects downstream.
    restored = ParsedDocument.model_validate_json(parsed.model_dump_json())
    assert [e.kind.value for e in restored.elements] == [
        "title",
        "heading",
        "formula",
        "table",
        "image",
    ]
    assert restored.elements[2].text == "E = hf"
    assert restored.elements[2].locator.section_path == ["Physics", "Energy"]
    assert restored.elements[2].additional_locators[0].page_number == 3
    table = restored.elements[3]
    assert "Merged header" in table.text
    assert json.loads(table.metadata["table_data_json"])["table_cells"][0]["col_span"] == 2
    assert all(e.source_document_id == source.id for e in restored.elements)
