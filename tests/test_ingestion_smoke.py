"""Generated-format smoke tests: no user course materials or model downloads."""

from io import BytesIO

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("docling", reason="Install lecture-copilot[smoke] for real-file tests")
pytest.importorskip("reportlab", reason="Install lecture-copilot[smoke] for PDF generation")

from docx import Document
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from lecture_copilot.config import settings
from lecture_copilot.main import app


def synthetic_file(format: str) -> bytes:
    output = BytesIO()
    if format == "pdf":
        canvas = Canvas(output)
        for text in ["Contribution = Revenue - Variable cost", "Photon energy E = hf"]:
            canvas.drawString(72, 720, text)
            canvas.showPage()
        canvas.save()
    elif format == "docx":
        doc = Document()
        doc.add_heading("Management Accounting", 0)
        doc.add_paragraph("Contribution = Revenue - Variable cost")
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).merge(table.cell(0, 1)).text = "Budget"
        table.cell(1, 0).text = "Revenue"
        table.cell(1, 1).text = "100"
        doc.save(output)
    elif format == "pptx":
        presentation = Presentation()
        for title, text in [
            ("Accounting", "Contribution = Revenue - Variable cost"),
            ("Physics", "Photon energy E = hf"),
        ]:
            slide = presentation.slides.add_slide(presentation.slide_layouts[1])
            slide.shapes.title.text = title
            slide.placeholders[1].text = text
        presentation.save(output)
    elif format == "xlsx":
        workbook = Workbook()
        workbook.active.title = "Accounting"
        workbook.active.append(["Contribution", "Revenue - Variable cost"])
        sheet = workbook.create_sheet("Physics")
        sheet.append(["Photon", "E = hf"])
        workbook.save(output)
    else:
        raise ValueError(format)
    return output.getvalue()


@pytest.mark.parametrize("format", ["pdf", "pptx", "docx", "xlsx"])
def test_real_generated_file_through_parse_api(format) -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/ingestion/parse",
            files={
                "files": (f"synthetic.{format}", synthetic_file(format)),
            },
        )
    assert response.status_code == 200
    body = response.json()
    assert body["rejected"] == []
    assert len(body["parsed"]) == 1
    parsed = body["parsed"][0]
    assert parsed["source"]["source_format"] == format
    assert "Contribution" in " ".join(e["text"] for e in parsed["elements"])
    assert all(e["source_document_id"] == parsed["source"]["id"] for e in parsed["elements"])
    if format in {"pdf", "pptx", "xlsx"}:
        key = "slide_number" if format == "pptx" else "page_number"
        assert {e["locator"][key] for e in parsed["elements"]} >= {1, 2}
    if format == "pdf":
        assert "pdf_native_text_only" in parsed["warnings"]
    if format == "docx":
        assert any(
            e["kind"] == "table" and "table_data_json" in e["metadata"] for e in parsed["elements"]
        )


def test_image_only_pdf_reports_no_text_without_inventing_content() -> None:
    output = BytesIO()
    canvas = Canvas(output)
    canvas.drawImage(ImageReader(Image.new("RGB", (50, 50), "white")), 72, 600, 100, 100)
    canvas.save()
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/ingestion/parse",
            files={
                "files": ("image-only.pdf", output.getvalue()),
            },
        )
    body = response.json()
    assert body["rejected"] == []
    parsed = body["parsed"][0]
    assert "no_text_extracted" in parsed["warnings"]
    assert not any(e["text"].strip() for e in parsed["elements"])


def test_real_bad_pdf_does_not_prevent_next_file() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/ingestion/parse",
            files=[
                ("files", ("broken.pdf", b"%PDF-1.7\ninvalid body")),
                ("files", ("valid.docx", synthetic_file("docx"))),
            ],
        )
    body = response.json()
    assert [item["code"] for item in body["rejected"]] == ["parser_failed"]
    assert [item["source"]["filename"] for item in body["parsed"]] == ["valid.docx"]


def test_real_page_limit_rejects_without_silent_truncation(monkeypatch) -> None:
    monkeypatch.setattr(settings, "parse_max_pages", 1)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/ingestion/parse",
            files={
                "files": ("two-pages.pdf", synthetic_file("pdf")),
            },
        )
    body = response.json()
    assert body["parsed"] == []
    assert body["rejected"][0]["code"] == "parser_failed"


def test_real_docx_upload_to_course_context() -> None:
    output = BytesIO()
    doc = Document()
    doc.add_heading("Management Accounting", 0)
    doc.add_paragraph("Depreciation: allocation of asset cost.\nCost Volume Profit (CVP)")
    doc.save(output)
    with TestClient(app) as client:
        parsed = client.post(
            "/api/v1/ingestion/parse",
            files={
                "files": ("synthetic-context.docx", output.getvalue()),
            },
        ).json()
        assert not parsed["rejected"]
        response = client.post(
            "/api/v1/context/build",
            json={
                "course": {"name": "Accounting"},
                "documents": parsed["parsed"],
            },
        )
    assert response.status_code == 200
    pack = response.json()
    assert pack["topics"][0]["name"] == "Management Accounting"
    assert pack["glossary"][0]["term"] == "Depreciation"
    assert pack["acronyms"][0]["acronym"] == "CVP"
    assert (
        pack["glossary"][0]["evidence"][0]["source_document_id"]
        == parsed["parsed"][0]["source"]["id"]
    )
