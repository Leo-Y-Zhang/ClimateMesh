"""Build the print-ready, one-page A4 PDFs of the user-test script and form.

    pip install markdown weasyprint
    python docs/user_test/build_pdfs.py

WeasyPrint needs the Pango library, which Linux and Raspberry Pi OS desktops
already have. The build refuses to write a PDF that would run past one page.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DOCUMENTS = ("facilitator_script", "observation_form")

STYLE = """
@page { size: A4; margin: 10mm 13mm; }
body { font-family: "DejaVu Sans", "Liberation Sans", Arial, sans-serif; font-size: 8.9pt;
       line-height: 1.28; color: #000; }
h1 { font-size: 13.5pt; margin: 0 0 1.5mm; }
h2 { font-size: 10pt; margin: 3mm 0 1mm; padding-bottom: 0.5mm; border-bottom: 0.6pt solid #000; }
p, ul, ol { margin: 0 0 1.3mm; }
ul, ol { padding-left: 5mm; }
li { margin: 0 0 0.5mm; }
code { font-family: "DejaVu Sans Mono", monospace; font-size: 8pt; }
table { width: 100%; border-collapse: collapse; margin: 0.5mm 0 1.6mm; }
th, td { border: 0.6pt solid #000; padding: 0.8mm 1.4mm; text-align: left;
         vertical-align: top; font-size: 8.4pt; }
th { background: #e6e6e6; font-weight: bold; }
.box { display: inline-block; width: 2.9mm; height: 2.9mm; border: 0.7pt solid #000;
       vertical-align: -0.4mm; margin-right: 0.6mm; }
.facilitator_script { font-size: 10pt; line-height: 1.33; }
.facilitator_script h2 { font-size: 11pt; margin-top: 3.6mm; }
.facilitator_script code { font-size: 8.8pt; }
.observation_form { font-size: 8.6pt; }
.observation_form h2 { margin-top: 2.2mm; }
.observation_form td { height: 5.3mm; }
.observation_form table:nth-of-type(2) td:nth-child(1) { width: 38%; }
.observation_form table:nth-of-type(2) td:nth-child(2) { width: 12%; }
.observation_form table:nth-of-type(3) td:nth-child(1) { width: 10%; }
.observation_form table:nth-of-type(3) td:nth-child(3) { width: 21%; }
.observation_form .answers td { height: 10.5mm; }
.observation_form .answers td:first-child { width: 36%; }
.observation_form table:nth-of-type(6) td:nth-child(1) { width: 36%; }
.observation_form table:nth-of-type(6) td:nth-child(3) { width: 21%; }
"""


def build(name: str) -> Path:
    import markdown
    from weasyprint import CSS, HTML

    text = (HERE / f"{name}.md").read_text(encoding="utf-8")
    body = markdown.markdown(text, extensions=["tables"]).replace(
        "[ ]", '<span class="box"></span>')
    # The follow-up answers need room to write: give that table taller rows.
    body = body.replace("<table>\n<thead>\n<tr>\n<th>Question</th>",
                        '<table class="answers">\n<thead>\n<tr>\n<th>Question</th>')
    title = text.splitlines()[0].lstrip("# ")
    page = (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
            f'</head><body class="{name}">{body}</body></html>')
    document = HTML(string=page).render(stylesheets=[CSS(string=STYLE)])
    if len(document.pages) != 1:
        raise SystemExit(f"{name}: {len(document.pages)} pages; it must fit on one A4 page")
    target = HERE / f"{name}.pdf"
    document.write_pdf(target)
    return target


def main() -> int:
    for name in DOCUMENTS:
        print(f"wrote {build(name).relative_to(HERE.parent.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
