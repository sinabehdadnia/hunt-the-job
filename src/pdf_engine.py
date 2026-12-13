"""
ATS-compliant PDF generator using Playwright's headless print engine.
Visually styled resume with circular profile photo — German professional standard.
"""

import asyncio
import base64
import contextlib
import html as html_lib
import re
from pathlib import Path

import markdown
import yaml
from playwright.async_api import async_playwright

from src.cv import parse_cv

DATA_DIR = Path(__file__).parent.parent / "data"
PHOTO_PATH = DATA_DIR / "assets" / "cv_img-001.jpg"
RESUME_PATH = DATA_DIR / "master_resume.md"
PREFS_PATH = DATA_DIR / "preferences.yaml"


def _identity() -> dict:
    """Candidate facts for the PDF headers: name and contact details from the master CV (source of truth),
    subtitle and location line from the `pdf` section of data/preferences.yaml. Never the home address."""
    contact: dict = {}
    with contextlib.suppress(Exception):
        contact = parse_cv(RESUME_PATH.read_text()).contact
    pdf_cfg: dict = {}
    with contextlib.suppress(Exception):
        pdf_cfg = (yaml.safe_load(PREFS_PATH.read_text()) or {}).get("pdf") or {}
    return {"name": contact.get("name", ""), "email": contact.get("email", ""), "phone": contact.get("phone", ""),
            "subtitle": pdf_cfg.get("subtitle", ""), "location": pdf_cfg.get("location", "")}


def _resolve_photo_path() -> Path | None:
    """Find the candidate's uploaded CV photo (preferences path -> data/assets/profile_photo.* -> legacy path)."""
    candidates: list[Path] = []
    with contextlib.suppress(Exception):
        prefs = yaml.safe_load(PREFS_PATH.read_text(encoding="utf-8")) or {}
        for section in ("pdf", "apply"):
            p = str((prefs.get(section) or {}).get("photo_path") or "").strip()
            if p:
                path = Path(p).expanduser()
                if not path.is_absolute():
                    path = DATA_DIR.parent / path
                candidates.append(path)
    assets_dir = DATA_DIR / "assets"
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        candidates.append(assets_dir / f"profile_photo{ext}")
    candidates.append(PHOTO_PATH)
    for c in candidates:
        if c.is_file():
            return c
    return None


def _get_photo_b64() -> str | None:
    """Embed profile photo as base64 data URI so PDF is self-contained."""
    path = _resolve_photo_path()
    if not path:
        return None
    mime = {".png": "image/png", ".webp": "image/webp"}.get(path.suffix.lower(), "image/jpeg")
    data = path.read_bytes()
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


# JetBrains Mono (installed system-wide as a Nerd Font); Chromium embeds the glyphs it uses into the PDF.
FONT_STACK = "'JetBrainsMono Nerd Font', 'JetBrainsMono NF', 'JetBrains Mono', 'DejaVu Sans Mono', monospace"

_ICONS = {
    "location": '<svg class="contact-icon" viewBox="0 0 24 24"><path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5c-1.38 0-2.5-1.12-2.5-2.5s1.12-2.5 2.5-2.5 2.5 1.12 2.5 2.5-1.12 2.5-2.5 2.5z"/></svg>',
    "email": '<svg class="contact-icon" viewBox="0 0 24 24"><path d="M20 4H4c-1.1 0-1.99.9-1.99 2L2 18c0 1.1.9 2 2 2h16c1.1 0 2-.9 2-2V6c0-1.1-.9-2-2-2zm0 4l-8 5-8-5V6l8 5 8-5v2z"/></svg>',
    "phone": '<svg class="contact-icon" viewBox="0 0 24 24"><path d="M6.62 10.79c1.44 2.83 3.76 5.14 6.59 6.59l2.2-2.2c.27-.27.67-.36 1.02-.24 1.12.37 2.33.57 3.57.57.55 0 1 .45 1 1V20c0 .55-.45 1-1 1-9.39 0-17-7.61-17-17 0-.55.45-1 1-1h3.5c.55 0 1 .45 1 1 0 1.25.2 2.45.57 3.57.11.35.03.74-.25 1.02l-2.2 2.2z"/></svg>',
}

ATS_CSS = """
@page {
    size: A4;
    margin: 14mm 16mm 14mm 16mm;
}
* {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
}
body {
    font-family: __FONT__;
    font-variant-ligatures: none;
    font-size: 8.8pt;
    line-height: 1.45;
    color: #1a1a1a;
    background: #fff;
}

/* ── Header: name + contact on left, photo on right ── */
.header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    border-bottom: 2.5px solid #2c5f8a;
    padding-bottom: 10pt;
    margin-bottom: 10pt;
}
.header-left {
    flex: 1;
}
.header h1 {
    font-size: 19pt;
    font-weight: bold;
    color: #2c5f8a;
    letter-spacing: 0;
    margin-bottom: 2pt;
    border: none;
    padding: 0;
}
.header-subtitle {
    font-size: 9.5pt;
    color: #555;
    margin-bottom: 6pt;
    font-style: italic;
}
/* ── Contact row with vector icons ── */
.contact-row {
    font-size: 8pt;
    color: #444;
    display: flex;
    flex-wrap: wrap;
    gap: 12pt;
    margin-top: 5pt;
}
.contact-item {
    display: inline-flex;
    align-items: center;
    gap: 4pt;
}
.contact-icon {
    width: 11pt;
    height: 11pt;
    fill: #2c5f8a;
    flex-shrink: 0;
}
.photo-container {
    margin-left: 16pt;
    flex-shrink: 0;
}
.photo-container img {
    width: 96pt;
    height: 112pt;
    border-radius: 10pt;
    object-fit: cover;
    object-position: center 20%;
    display: block;
}

/* ── Section headings ── */
h2 {
    font-size: 9.5pt;
    font-weight: bold;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    color: #2c5f8a;
    border-bottom: 1px solid #c8daea;
    padding-bottom: 2pt;
    margin-top: 11pt;
    margin-bottom: 5pt;
}

/* ── Job title / role headers ── */
h3 {
    font-size: 9.2pt;
    font-weight: bold;
    color: #1a1a1a;
    margin-top: 7pt;
    margin-bottom: 1pt;
}

/* ── Paragraphs ── */
p {
    margin-bottom: 4pt;
    text-align: left;
}

/* ── Bullet lists ── */
ul {
    margin: 2pt 0 5pt 14pt;
    padding: 0;
}
li {
    margin-bottom: 2pt;
}

/* ── Bold / italic ── */
strong { font-weight: bold; }
em { font-style: italic; color: #444; }

/* ── Horizontal rules (between sections) ── */
hr {
    display: none;
}

/* ── Hide internal notes (blockquotes with ⚠️) ── */
blockquote {
    display: none;
}

/* ── Skill tag pills ── */
.skills-block {
    display: flex;
    flex-wrap: wrap;
    gap: 4pt;
    margin-top: 3pt;
}
.skill-tag {
    background: #e8f0f7;
    color: #2c5f8a;
    border-radius: 3pt;
    padding: 1pt 5pt;
    font-size: 7.8pt;
    font-weight: 600;
}
"""

HEADER_TEMPLATE = """
<div class="header">
  <div class="header-left">
    <h1>{name}</h1>
    <div class="header-subtitle">{subtitle}</div>
    {contact_row}
  </div>
  {photo_html}
</div>
"""


def _contact_row(ident: dict) -> str:
    items = [f'<span class="contact-item">{_ICONS[key]}{html_lib.escape(ident[key])}</span>'
             for key in ("location", "email", "phone") if ident.get(key)]
    return f'<div class="contact-row">{"".join(items)}</div>' if items else ""


def _escape_markup(md_text: str) -> str:
    """Posting-derived text (company, title) must never become HTML/JS in the print engine; Markdown would pass it through."""
    return md_text.replace("&", "&amp;").replace("<", "&lt;")


def _build_header(photo_b64: str | None) -> str:
    ident = _identity()
    photo_html = ""
    if photo_b64:
        photo_html = f'<div class="photo-container"><img src="{photo_b64}" alt="Profilfoto"></div>'

    return HEADER_TEMPLATE.format(
        name=html_lib.escape(ident["name"]),
        subtitle=html_lib.escape(ident["subtitle"]),
        contact_row=_contact_row(ident),
        photo_html=photo_html,
    )


def _md_to_html(md_text: str, title: str = "Lebenslauf") -> str:
    """Convert Markdown resume body to styled HTML with injected photo header."""
    # Strip internal notes (blockquotes with ⚠️)
    md_text = re.sub(r"^>.*$", "", md_text, flags=re.MULTILINE)

    # Strip top-level H1 titles (# Candidate Name, # Resume, # Lebenslauf, etc.)
    md_text = re.sub(r"^#\s+.*$", "", md_text, flags=re.MULTILINE)

    # Strip duplicate contact information section if generated
    md_text = re.sub(
        r"^##\s+(?:Contact\s+Information|Kontaktdaten|Kontakt|Personal\s+Details).*?(?=^##\s|\Z)",
        "",
        md_text,
        flags=re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )

    body_html = markdown.markdown(_escape_markup(md_text.strip()), extensions=["extra"])
    photo_b64 = _get_photo_b64()
    header_html = _build_header(photo_b64)
    title = html_lib.escape(title)

    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>{ATS_CSS.replace("__FONT__", FONT_STACK)}</style>
</head>
<body>
{header_html}
{body_html}
</body>
</html>"""


COVER_CSS = """
@page { size: A4; margin: 25mm 22mm 25mm 22mm; }
* { box-sizing: border-box; margin: 0; padding: 0; }
body {
    font-family: __FONT__;
    font-variant-ligatures: none;
    font-size: 9.6pt;
    line-height: 1.6;
    color: #1a1a1a;
}
.cl-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 24pt;
    border-bottom: 2px solid #2c5f8a;
    padding-bottom: 10pt;
}
.cl-name { font-size: 15pt; font-weight: bold; color: #2c5f8a; }
.cl-contact { font-size: 9pt; color: #555; text-align: right; line-height: 1.6; }
h1, h2, h3 { font-size: 9.6pt; font-weight: bold; margin: 12pt 0 4pt 0; }
p { margin-bottom: 10pt; text-align: left; hyphens: manual; }
ul { margin: 6pt 0 10pt 18pt; }
li { margin-bottom: 3pt; }
strong { font-weight: bold; }
blockquote { display: none; }
"""

# Applied in order only when a letter overflows one page (DIN 5008-like margins first, then denser type).
COVER_FIT_CSS = (
    "@page { margin: 18mm 20mm 16mm 25mm; } body { line-height: 1.5; } .cl-header { margin-bottom: 16pt; }"
    " p { margin-bottom: 8pt; }",
    "@page { margin: 15mm 18mm 13mm 22mm; } body { font-size: 9.2pt; line-height: 1.42; }"
    " .cl-header { margin-bottom: 12pt; } p { margin-bottom: 6pt; } h1, h2, h3 { margin: 8pt 0 3pt 0; }",
)


def _cover_contact(ident: dict) -> str:
    """Right-aligned contact block for the cover header; only fields the candidate actually has are rendered."""
    rows = []
    for key in ("email", "phone", "location"):
        if not ident.get(key):
            continue
        icon = _ICONS[key].replace('class="contact-icon"', 'style="width:10pt;height:10pt;fill:#2c5f8a;flex-shrink:0;"')
        rows.append(f'<div style="display:flex;align-items:center;justify-content:flex-end;'
                    f'gap:4pt;margin-bottom:2pt;"><span>{html_lib.escape(ident[key])}</span>{icon}</div>')
    return f'<div class="cl-contact">{"".join(rows)}</div>' if rows else ""


def _cover_to_html(md_text: str, title: str = "Anschreiben", extra_css: str = "") -> str:
    body_html = markdown.markdown(_escape_markup(md_text.strip()), extensions=["extra"])
    title = html_lib.escape(title)
    ident = _identity()
    return f"""<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>{COVER_CSS.replace("__FONT__", FONT_STACK)}{extra_css}</style>
</head>
<body>
<div class="cl-header">
  <div>
    <div class="cl-name">{html_lib.escape(ident["name"])}</div>
    <div style="font-size:9pt;color:#555;margin-top:3pt;">{html_lib.escape(ident["subtitle"])}</div>
  </div>
  {_cover_contact(ident)}
</div>
{body_html}
</body>
</html>"""


async def _render_pdf(html: str, out_path: Path) -> Path:
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page(java_script_enabled=False)
        await page.set_content(html, wait_until="networkidle")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        await page.pdf(
            path=str(out_path),
            format="A4",
            print_background=True,
        )
        await browser.close()
    return out_path


def render_resume_pdf(md_text: str, out_path: Path, title: str = "Lebenslauf", lang: str = "de") -> Path:
    """Markdown resume → styled PDF with circular profile photo."""
    html = _md_to_html(md_text, title).replace('<html lang="de">', f'<html lang="{lang}">', 1)
    return asyncio.run(_render_pdf(html, out_path))


def render_cover_pdf(md_text: str, out_path: Path, title: str = "Anschreiben", lang: str = "de") -> Path:
    """Markdown cover letter → clean one-page PDF when possible: a letter that overflows is re-rendered with the
    progressively tighter COVER_FIT_CSS layouts. Left-aligned (headless Chromium has no reliable German hyphenation,
    so justified text would leave rivers); the lang attribute is still set to the letter's language."""
    for extra_css in ("", *COVER_FIT_CSS):
        html = _cover_to_html(md_text, title, extra_css).replace('<html lang="de">', f'<html lang="{lang}">', 1)
        asyncio.run(_render_pdf(html, out_path))
        if pdf_page_count(out_path) <= 1:
            break
    return out_path


def pdf_page_count(path: Path) -> int:
    """Number of pages of a Chromium-generated PDF (counts /Type /Page objects, not /Pages)."""
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", Path(path).read_bytes()))
