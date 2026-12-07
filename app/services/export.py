"""Exportación de datos extraídos de un análisis a formatos descargables.

Los formatos se generan en memoria a partir del resultado canónico
(`EmailAnalysis`). No se incluye el cuerpo completo del correo por privacidad;
solo metadatos y datos extraídos.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import datetime

from app.i18n import t
from app.schemas.messages import MessageDetail


@dataclass(frozen=True)
class ExportPayload:
    content: bytes
    media_type: str
    extension: str


FORMATS = ("json", "csv", "xlsx", "pdf", "docx", "md", "vcf")


def _filename(message: MessageDetail, extension: str) -> str:
    safe_id = "".join(ch for ch in message.id if ch.isalnum() or ch in ("-", "_")) or "mensaje"
    return f"mailbrain-{safe_id}-datos-extraidos.{extension}"


def _action_label(kind: str) -> str:
    key = f"message.action.{kind}"
    label = t(key)
    return label if label != key else kind.replace("_", " ").capitalize()


def _provider_label(message: MessageDetail) -> str:
    if message.provider is None:
        return ""
    key = f"provider.{message.provider.value}"
    label = t(key)
    return label if label != key else message.provider.value


def _value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        return "; ".join(str(item) for item in value if str(item).strip())
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value)


def export_rows(message: MessageDetail) -> list[tuple[str, str]]:
    """Pares etiqueta/valor listos para tabla o documento."""

    analysis = message.analysis
    if analysis is None:
        return []
    extracted = analysis.extracted
    actions = [
        f"{_action_label(action.kind)}" + (f" ({action.detail})" if action.detail else "")
        for action in analysis.actions
    ]
    return [
        (t("export.field.id"), message.id),
        (t("message.from"), f"{message.sender_name} <{message.sender_email}>"),
        (t("message.to"), ", ".join(message.recipients)),
        (t("message.date"), _value(message.sent_at)),
        (t("export.field.subject"), message.subject),
        (t("message.category"), t(f"category.{analysis.category.value}")),
        (t("message.priority"), t(f"priority.{analysis.priority.value}")),
        (t("message.summary"), analysis.summary),
        (t("extract.name"), _value(extracted.name)),
        (t("extract.company"), _value(extracted.company)),
        (t("extract.phone"), _value(extracted.phone)),
        (t("extract.email"), _value(extracted.email)),
        (t("extract.order_number"), _value(extracted.order_number)),
        (t("extract.invoice_number"), _value(extracted.invoice_number)),
        (t("extract.date"), _value(extracted.date)),
        (t("extract.amount"), _value(extracted.amount)),
        (t("extract.references"), _value(extracted.references)),
        (t("extract.deadlines"), _value(extracted.deadlines)),
        (t("extract.requested_actions"), _value(extracted.requested_actions)),
        (t("message.actions"), _value(actions)),
        (t("export.field.provider"), _provider_label(message)),
        (t("export.field.model"), _value(message.model)),
    ]


def build_payload(message: MessageDetail) -> dict[str, object]:
    analysis = message.analysis
    assert analysis is not None
    return {
        "message": {
            "id": message.id,
            "sender_name": message.sender_name,
            "sender_email": message.sender_email,
            "recipients": message.recipients,
            "subject": message.subject,
            "sent_at": message.sent_at.isoformat(),
        },
        "analysis": {
            "summary": analysis.summary,
            "category": analysis.category.value,
            "category_label": t(f"category.{analysis.category.value}"),
            "priority": analysis.priority.value,
            "priority_label": t(f"priority.{analysis.priority.value}"),
            "extracted": analysis.extracted.model_dump(mode="json"),
            "actions": [action.model_dump(mode="json") for action in analysis.actions],
            "provider": message.provider.value if message.provider else None,
            "model": message.model,
        },
        "exported_at": datetime.now().replace(microsecond=0).isoformat(),
        "source": "MailBrain demo",
    }


def export_json(message: MessageDetail) -> ExportPayload:
    content = json.dumps(build_payload(message), ensure_ascii=False, indent=2).encode("utf-8")
    return ExportPayload(content, "application/json; charset=utf-8", "json")


def export_csv(message: MessageDetail) -> ExportPayload:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_MINIMAL)
    writer.writerow([t("export.field"), t("export.value")])
    for label, value in export_rows(message):
        writer.writerow([label, value])
    # BOM para que Excel abra UTF-8 correctamente.
    content = ("\ufeff" + buffer.getvalue()).encode("utf-8")
    return ExportPayload(content, "text/csv; charset=utf-8", "csv")


def export_markdown(message: MessageDetail) -> ExportPayload:
    lines = [f"# {t('export.title')}", "", f"**{t('export.field.subject')}:** {message.subject}", ""]
    lines.append(f"## {t('message.summary')}")
    lines.append("")
    lines.append(message.analysis.summary if message.analysis else "")
    lines.append("")
    lines.append(f"## {t('message.extracted')}")
    lines.append("")
    for label, value in export_rows(message):
        if label in {t("message.summary")}:
            continue
        if value:
            lines.append(f"- **{label}:** {value}")
    content = ("\n".join(lines) + "\n").encode("utf-8")
    return ExportPayload(content, "text/markdown; charset=utf-8", "md")


def export_vcard(message: MessageDetail) -> ExportPayload:
    extracted = message.analysis.extracted if message.analysis else None
    name = (extracted.name if extracted else None) or message.sender_name or "Contacto"
    company = (extracted.company if extracted else None) or ""
    phone = (extracted.phone if extracted else None) or ""
    email = (extracted.email if extracted else None) or message.sender_email or ""
    note = (message.analysis.summary if message.analysis else "") or ""
    lines = [
        "BEGIN:VCARD",
        "VERSION:3.0",
        f"FN:{name}",
        f"N:{name};;;;",
    ]
    if company:
        lines.append(f"ORG:{company}")
    if phone:
        lines.append(f"TEL;TYPE=WORK,VOICE:{phone}")
    if email:
        lines.append(f"EMAIL;TYPE=INTERNET:{email}")
    if note:
        safe_note = note.replace("\n", " ").replace(";", ",")
        lines.append(f"NOTE:{safe_note}")
    lines.append("END:VCARD")
    content = ("\r\n".join(lines) + "\r\n").encode("utf-8")
    return ExportPayload(content, "text/vcard; charset=utf-8", "vcf")


def export_xlsx(message: MessageDetail) -> ExportPayload:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Datos extraidos"
    sheet.append([t("export.field"), t("export.value")])
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for label, value in export_rows(message):
        sheet.append([label, value])
    sheet.column_dimensions["A"].width = 28
    sheet.column_dimensions["B"].width = 80
    output = io.BytesIO()
    workbook.save(output)
    return ExportPayload(
        output.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "xlsx",
    )


def export_docx(message: MessageDetail) -> ExportPayload:
    from docx import Document

    document = Document()
    document.add_heading(t("export.title"), 0)
    document.add_paragraph(f"{t('export.field.subject')}: {message.subject}")
    document.add_heading(t("message.summary"), level=1)
    document.add_paragraph(message.analysis.summary if message.analysis else "")
    document.add_heading(t("message.extracted"), level=1)
    table = document.add_table(rows=1, cols=2)
    table.style = "Light List Accent 1"
    header = table.rows[0].cells
    header[0].text = t("export.field")
    header[1].text = t("export.value")
    for label, value in export_rows(message):
        if label == t("message.summary"):
            continue
        row = table.add_row().cells
        row[0].text = label
        row[1].text = value
    output = io.BytesIO()
    document.save(output)
    return ExportPayload(
        output.getvalue(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "docx",
    )


def _pdf_lines(text: str, max_chars: int = 95) -> list[str]:
    words = (text or "").replace("\r", " ").split()
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def export_pdf(message: MessageDetail) -> ExportPayload:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    output = io.BytesIO()
    pdf = canvas.Canvas(output, pagesize=A4)
    width, height = A4
    y = height - 20 * mm

    def ensure_space(lines: int = 1) -> None:
        nonlocal y
        needed = lines * 5 * mm
        if y - needed < 18 * mm:
            pdf.showPage()
            y = height - 20 * mm

    def write_line(text: str, *, bold: bool = False, size: int = 10) -> None:
        nonlocal y
        ensure_space()
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        pdf.drawString(18 * mm, y, text[:140])
        y -= 6 * mm

    write_line(t("export.title"), bold=True, size=14)
    write_line(f"{t('export.field.subject')}: {message.subject}", bold=True)
    y -= 2 * mm
    write_line(t("message.summary"), bold=True, size=11)
    for line in _pdf_lines(message.analysis.summary if message.analysis else "", 100):
        write_line(line)
    y -= 2 * mm
    write_line(t("message.extracted"), bold=True, size=11)
    for label, value in export_rows(message):
        if label == t("message.summary") or not value:
            continue
        for index, line in enumerate(_pdf_lines(f"{label}: {value}", 100)):
            prefix = "" if index == 0 else "  "
            write_line(prefix + line)
    pdf.save()
    return ExportPayload(output.getvalue(), "application/pdf", "pdf")


_EXPORTERS = {
    "json": export_json,
    "csv": export_csv,
    "xlsx": export_xlsx,
    "pdf": export_pdf,
    "docx": export_docx,
    "md": export_markdown,
    "vcf": export_vcard,
}


def export_message(message: MessageDetail, fmt: str) -> ExportPayload:
    if message.analysis is None:
        raise ValueError("message has no analysis")
    exporter = _EXPORTERS.get(fmt.lower())
    if exporter is None:
        raise ValueError(f"unsupported format: {fmt}")
    return exporter(message)


def content_disposition(message: MessageDetail, extension: str) -> str:
    return f'attachment; filename="{_filename(message, extension)}"'


__all__ = [
    "FORMATS",
    "ExportPayload",
    "content_disposition",
    "export_message",
]
