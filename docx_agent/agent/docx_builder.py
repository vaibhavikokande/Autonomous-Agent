"""Renders a DocumentPlan + generated SectionContent into a polished .docx file."""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt, RGBColor

from .models import DocumentPlan, SectionContent

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "outputs")
os.makedirs(OUTPUT_DIR, exist_ok=True)

ACCENT_COLOR = RGBColor(0x1F, 0x4E, 0x79)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return slug[:40] or "document"


def build_docx(plan: DocumentPlan, sections: list[SectionContent]) -> str:
    """Builds the .docx file and returns its absolute file path."""
    doc = Document()

    # Base style tuning
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)

    # Title block
    title_para = doc.add_paragraph()
    title_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_run = title_para.add_run(plan.title)
    title_run.bold = True
    title_run.font.size = Pt(26)
    title_run.font.color.rgb = ACCENT_COLOR

    subtitle_para = doc.add_paragraph()
    subtitle_para.alignment = WD_ALIGN_PARAGRAPH.CENTER
    subtitle_run = subtitle_para.add_run(f"{plan.document_type}  |  Generated {datetime.now().strftime('%B %d, %Y')}")
    subtitle_run.italic = True
    subtitle_run.font.size = Pt(11)
    subtitle_run.font.color.rgb = RGBColor(0x60, 0x60, 0x60)

    doc.add_paragraph()

    if plan.assumptions:
        doc.add_heading("Assumptions Made by the Agent", level=2)
        for assumption in plan.assumptions:
            doc.add_paragraph(assumption, style="List Bullet")
        doc.add_paragraph()

    for section in sections:
        doc.add_heading(section.heading, level=1)

        if section.content_type == "paragraphs" and section.paragraphs:
            for para_text in section.paragraphs:
                doc.add_paragraph(para_text)

        elif section.content_type == "bullets" and section.bullets:
            for bullet in section.bullets:
                doc.add_paragraph(bullet, style="List Bullet")

        elif section.content_type == "table" and section.table_headers:
            table = doc.add_table(rows=1, cols=len(section.table_headers))
            table.style = "Light Grid Accent 1"
            header_cells = table.rows[0].cells
            for i, header in enumerate(section.table_headers):
                header_cells[i].text = header
                for run in header_cells[i].paragraphs[0].runs:
                    run.bold = True
            for row_data in section.table_rows:
                row_cells = table.add_row().cells
                for i, value in enumerate(row_data[: len(section.table_headers)]):
                    row_cells[i].text = str(value)
        else:
            # Fallback so no section ever renders empty
            doc.add_paragraph("(No content generated for this section.)")

        doc.add_paragraph()

    filename = f"{_slugify(plan.title)}-{uuid.uuid4().hex[:8]}.docx"
    filepath = os.path.join(OUTPUT_DIR, filename)
    doc.save(filepath)
    return filepath
