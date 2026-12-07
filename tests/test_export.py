"""Pruebas de exportación de datos extraídos."""

from __future__ import annotations

import io
import json
import zipfile

from fastapi.testclient import TestClient

from app.web.deps import demo_quota


def test_export_json_returns_structured_data(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042/export/json")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert "attachment;" in response.headers["content-disposition"]
    assert "MSG-1042" in response.headers["content-disposition"]
    payload = response.json()
    assert payload["message"]["id"] == "MSG-1042"
    assert payload["analysis"]["category"] == "factura"
    assert payload["analysis"]["extracted"]["invoice_number"] == "FN-2026-0881"
    assert "body_text" not in json.dumps(payload)


def test_export_csv_has_bom_and_headers(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042/export/csv")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    text = response.content.decode("utf-8-sig")
    assert "Campo;Valor" in text
    assert "FN-2026-0881" in text
    assert "1.248,50" in text


def test_export_markdown_contains_summary(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042/export/md")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/markdown")
    body = response.text
    assert "# Datos extraídos - MailBrain" in body
    assert "Factura FN-2026-0881" in body


def test_export_vcard_contains_contact_fields(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042/export/vcf")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/vcard")
    body = response.text
    assert "BEGIN:VCARD" in body
    assert "EMAIL;TYPE=INTERNET:" in body
    assert "END:VCARD" in body


def test_export_xlsx_is_valid_workbook(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042/export/xlsx")

    assert response.status_code == 200
    assert "spreadsheetml" in response.headers["content-type"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
    assert "xl/workbook.xml" in names
    assert "xl/worksheets/sheet1.xml" in names


def test_export_docx_is_valid_document(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042/export/docx")

    assert response.status_code == 200
    assert "wordprocessingml" in response.headers["content-type"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        names = archive.namelist()
    assert "word/document.xml" in names


def test_export_pdf_is_valid_pdf(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042/export/pdf")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.content.startswith(b"%PDF")
    assert len(response.content) > 1000


def test_export_without_analysis_returns_404(client: TestClient) -> None:
    response = client.get("/messages/MSG-1039/export/json")
    assert response.status_code == 404


def test_export_unknown_format_returns_404(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042/export/txt")
    assert response.status_code == 404


def test_export_does_not_consume_quota(client: TestClient) -> None:
    before = demo_quota().snapshot().used
    response = client.get("/messages/MSG-1042/export/json")
    assert response.status_code == 200
    assert demo_quota().snapshot().used == before


def test_message_page_shows_download_menu_when_analyzed(client: TestClient) -> None:
    response = client.get("/messages/MSG-1042")

    assert response.status_code == 200
    assert "Descargar" in response.text
    assert "/messages/MSG-1042/export/json" in response.text
    assert "/messages/MSG-1042/export/csv" in response.text
    assert "/messages/MSG-1042/export/pdf" in response.text
    assert "/messages/MSG-1042/export/docx" in response.text
    assert "/messages/MSG-1042/export/md" in response.text
    assert "/messages/MSG-1042/export/vcf" in response.text
    assert "/messages/MSG-1042/export/xlsx" in response.text


def test_message_page_hides_download_menu_when_pending(client: TestClient) -> None:
    response = client.get("/messages/MSG-1039")

    assert response.status_code == 200
    assert "export-menu" not in response.text
