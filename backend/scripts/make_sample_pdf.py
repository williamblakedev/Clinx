"""Generate a small synthetic clinical report PDF for the end-to-end demo.

Usage:
    python -m scripts.make_sample_pdf [output_path]

Produces a digital (text-based) PDF so the pipeline can demonstrate extraction
without requiring OCR. All data is fictional.
"""

from __future__ import annotations

import sys

from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas


def build(path: str) -> None:
    c = canvas.Canvas(path, pagesize=letter)
    width, height = letter
    y = height - inch

    def line(text: str, dy: int = 18, font: str = "Helvetica", size: int = 11) -> None:
        nonlocal y
        c.setFont(font, size)
        c.drawString(inch, y, text)
        y -= dy

    line("CLINICAL STUDY REPORT (SYNTHETIC)", font="Helvetica-Bold", size=14)
    line("Study: CLX-2026-001  |  Site: Auckland Research Unit", dy=26)

    line("Patient Demographics", font="Helvetica-Bold", size=12)
    line("Subject ID: SUBJ-0042")
    line("Age: 57")
    line("Sex: Female")
    line("Date of Birth: 1968-03-14", dy=26)

    line("Vital Signs", font="Helvetica-Bold", size=12)
    line("Blood Pressure: 138/86 mmHg  (2026-05-21)")
    line("Heart Rate: 78 bpm  (2026-05-21)")
    line("Temperature: 36.8 C  (2026-05-21)", dy=26)

    line("Laboratory Results", font="Helvetica-Bold", size=12)
    line("Haemoglobin: 13.2 g/dL  (Ref 12.0-15.5)  2026-05-20")
    line("White Blood Cell Count: 6.4 x10^9/L  (Ref 4.0-11.0)  2026-05-20")
    line("Creatinine: 82 umol/L  (Ref 45-90)  2026-05-20")

    c.showPage()
    c.save()
    print(f"Wrote sample PDF to {path}")


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "sample_report.pdf"
    build(out)
