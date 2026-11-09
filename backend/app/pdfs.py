from __future__ import annotations

import io
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .parser import PaymentSlip, money

COMPANY_ADDRESS = "HIG-37, L-SECTOR AYODHYA NAGAR BHOPAL (M.P.) - 462041"
CONTACT_PHONE = "9301130200"

SLIPS_PER_PAGE = 4
PAGE_MARGIN = 8 * mm
SLIP_GAP = 4 * mm


RUPEE = "\u20b9"

# ---------- fonts ----------
# Times New Roman is used when installed (Windows/macOS, or msttcorefonts on Linux).
# Otherwise the bundled Liberation Serif (metric-compatible with Times New Roman) is used.
# If the chosen font has no rupee glyph, only the rupee sign is drawn with bundled DejaVu Serif.
FONT_DIR = Path(__file__).resolve().parent / "fonts"
TIMES_CANDIDATES = [
    ("C:/Windows/Fonts/times.ttf", "C:/Windows/Fonts/timesbd.ttf"),
    ("/usr/share/fonts/truetype/msttcorefonts/Times_New_Roman.ttf", "/usr/share/fonts/truetype/msttcorefonts/Times_New_Roman_Bold.ttf"),
    ("/System/Library/Fonts/Supplemental/Times New Roman.ttf", "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf"),
    ("/Library/Fonts/Times New Roman.ttf", "/Library/Fonts/Times New Roman Bold.ttf"),
    (FONT_DIR / "LiberationSerif-Regular.ttf", FONT_DIR / "LiberationSerif-Bold.ttf"),
]
REGULAR, BOLD = "SlipSerif", "SlipSerif-Bold"
RUPEE_FONT = {REGULAR: "SlipRupee", BOLD: "SlipRupee-Bold"}


def has_glyph(font: str, char: str) -> bool:
    return ord(char) in pdfmetrics.getFont(font).face.charToGlyph


def _register_fonts():
    for regular, bold in TIMES_CANDIDATES:
        if Path(regular).is_file() and Path(bold).is_file():
            try:
                pdfmetrics.registerFont(TTFont(REGULAR, str(regular)))
                pdfmetrics.registerFont(TTFont(BOLD, str(bold)))
                break
            except Exception:
                continue
    else:
        raise RuntimeError("No serif font available for payment slips.")
    for base, fallback in ((REGULAR, "DejaVuSerif.ttf"), (BOLD, "DejaVuSerif-Bold.ttf")):
        if has_glyph(base, RUPEE):
            RUPEE_FONT[base] = base
        else:
            pdfmetrics.registerFont(TTFont(RUPEE_FONT[base], str(FONT_DIR / fallback)))


_register_fonts()


def pdf_text(value, font: str = REGULAR) -> str:
    """Collapse whitespace and replace characters the font cannot draw (e.g. Devanagari) with '?'."""
    text = " ".join(str(value if value is not None else "").split())
    return "".join(ch if ch == RUPEE or has_glyph(font, ch) else "?" for ch in text)


def _runs(text: str, font: str):
    """Split text so the rupee sign can use its own font; it is always bold, as in the sample slip."""
    run = ""
    for ch in text:
        if ch == RUPEE:
            if run:
                yield run, font
                run = ""
            yield ch, RUPEE_FONT[BOLD]
        else:
            run += ch
    if run:
        yield run, font


def text_width(text: str, font: str, size: float) -> float:
    return sum(stringWidth(part, part_font, size) for part, part_font in _runs(text, font))


def draw_text(c, x: float, y: float, text: str, font: str, size: float) -> float:
    for part, part_font in _runs(text, font):
        c.setFont(part_font, size)
        c.drawString(x, y, part)
        x += stringWidth(part, part_font, size)
    return x


def draw_centred(c, centre_x: float, y: float, text: str, font: str, size: float):
    draw_text(c, centre_x - text_width(text, font, size) / 2, y, text, font, size)


def currency(value: Decimal) -> str:
    rounded = value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return f"{RUPEE} {money(rounded)}"


BODY_SIZE = 10.5
LINE_GAP = 11.5       # distance between wrapped lines
ROW_GAP = 18          # distance between rows of fields
CELL_GAP = 8          # empty space kept between neighbouring fields


def wrap_text(text: str, font: str, size: float, width: float) -> list[str]:
    """Word-wrap text to width. A single word wider than the width (e.g. a long number) is split by character."""
    width = max(width, text_width("W", font, size))
    lines: list[str] = []
    line = ""
    for word in text.split(" "):
        candidate = f"{line} {word}" if line else word
        if text_width(candidate, font, size) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
            line = ""
        while text_width(word, font, size) > width:
            cut = len(word)
            while cut > 1 and text_width(word[:cut], font, size) > width:
                cut -= 1
            lines.append(word[:cut])
            word = word[cut:]
        line = word
    lines.append(line)
    return lines


@dataclass
class Field:
    x: float
    label: str
    label_font: str
    size: float
    label_w: float
    lines: list[str]


def natural_width(label: str, value: str, label_font: str) -> float:
    return text_width(label, label_font, BODY_SIZE) + text_width(value, REGULAR, BODY_SIZE)


def layout_field(x: float, max_width: float, label: str, value: str, label_font: str) -> Field:
    """Place 'label value' in max_width. A value wider than that wraps under itself; nothing is ever cut off."""
    label_w = text_width(label, label_font, BODY_SIZE)
    if label_w + text_width(value, REGULAR, BODY_SIZE) <= max_width:
        lines = [value]
    else:
        lines = wrap_text(value, REGULAR, BODY_SIZE, max_width - label_w)
    return Field(x, label, label_font, BODY_SIZE, label_w, lines)


def layout_row(x: float, width: float, cells) -> list[list[Field]]:
    """cells: list of (fraction_of_width, label, value, bold). Returns one or more lines of fields.

    1. Everything fits its usual column  -> the standard aligned layout from the sample slip.
    2. Fits on one line, just not in the usual columns -> columns are resized to the content.
    3. Too long for one line -> fields move onto extra lines; a field wider than the whole
       slip wraps its value onto several lines.
    """
    items = []
    for fraction, label, value, bold in cells:
        label_font = BOLD if bold else REGULAR
        value = pdf_text(value) or "-"
        items.append((fraction, label, value, label_font, natural_width(label, value, label_font)))

    if all(natural <= width * fraction - CELL_GAP for fraction, *_, natural in items):
        fields, cursor = [], x
        for fraction, label, value, label_font, _ in items:
            fields.append(layout_field(cursor, width * fraction - CELL_GAP, label, value, label_font))
            cursor += width * fraction
        return [fields]

    groups, current, used = [], [], 0.0
    for item in items:
        need = item[4] + CELL_GAP
        if current and used + need > width:
            groups.append(current)
            current, used = [], 0.0
        current.append(item)
        used += need
    groups.append(current)

    lines = []
    for group in groups:
        leftover = max(width - sum(item[4] + CELL_GAP for item in group), 0)
        fraction_total = sum(item[0] for item in group)
        fields, cursor = [], x
        for fraction, label, value, label_font, natural in group:
            cell_w = width if len(group) == 1 else natural + CELL_GAP + leftover * fraction / fraction_total
            fields.append(layout_field(cursor, cell_w - CELL_GAP, label, value, label_font))
            cursor += cell_w
        lines.append(fields)
    return lines


def extra_lines(fields: list[Field]) -> int:
    return max(len(field.lines) for field in fields) - 1


def draw_fields(c, y: float, fields: list[Field]):
    for field in fields:
        draw_text(c, field.x, y, field.label, field.label_font, field.size)
        for index, line in enumerate(field.lines):
            draw_text(c, field.x + field.label_w, y - index * LINE_GAP, line, REGULAR, field.size)


def slip_layout(slip: PaymentSlip, reward_label: str):
    """Work out every field (and how many lines it needs) before drawing, so the box can grow to fit."""
    width, _ = A4
    x = PAGE_MARGIN + 8 * mm
    content_w = width - 2 * x
    section_w = 78
    rest = content_w - section_w

    title = pdf_text(slip.establishment, BOLD).upper() or "M/S TECHNO CREATIONS"
    title_size = 14
    while title_size > 10 and text_width(title, BOLD, title_size) > content_w:
        title_size -= 0.5
    title_lines = wrap_text(title, BOLD, title_size, content_w)

    sections = [
        (None, layout_row(x, content_w, [
            (0.5, "1. Name of Employee: ", slip.employee, True),
            (0.5, "2. Father's Name: ", slip.father_name, True),
        ])),
        (None, layout_row(x, content_w, [
            (0.30, "3. ESIC No.: ", slip.esic_number, True),
            (0.24, "4. Designation: ", slip.designation, True),
            (0.17, "5. Days: ", money(slip.days), True),
            (0.29, "6. Rate Per Day: ", currency(slip.daily_rate), True),
        ])),
        ("7. Pay", layout_row(x + section_w, rest, [
            (0.33, "a. Basic Wages: ", currency(slip.basic_wages), False),
            (0.38, f"b. {reward_label}: ", currency(slip.special_reward), False),
            (0.29, "c. Total: ", currency(slip.total_pay), False),
        ])),
        ("8. Deductions", layout_row(x + section_w, rest, [
            (0.33, "a. PF: ", currency(slip.pf), False),
            (0.38, "b. ESIC: ", currency(slip.esic), False),
            (0.29, "c. Total: ", currency(slip.total_deduction), False),
        ])),
        (None, layout_row(x, content_w, [
            (0.5, "9. Net Amount Paid: ", currency(slip.net_paid), True),
            (0.5, "10. Wage Period: ", slip.wage_period, True),
        ])),
    ]
    # Flatten into drawable rows; the section label ("7. Pay") goes on the first line only.
    rows = [(section if index == 0 else None, fields) for section, lines in sections for index, fields in enumerate(lines)]
    extra = (
        (len(title_lines) - 1) * (title_size + 2)
        + (len(rows) - len(sections)) * ROW_GAP
        + sum(extra_lines(fields) for _, fields in rows) * LINE_GAP
    )
    return title_lines, title_size, rows, extra


def draw_slip(c: canvas.Canvas, layout, top_y: float, slip_height: float):
    """Draw one wage slip inside the box [top_y - slip_height, top_y]."""
    title_lines, title_size, rows, _ = layout
    width, _ = A4
    margin = PAGE_MARGIN
    x = margin + 8 * mm
    right_edge = width - x

    c.setStrokeColor(HexColor("#1e293b"))
    c.setLineWidth(0.8)
    c.roundRect(margin, top_y - slip_height, width - 2 * margin, slip_height, 2.5 * mm, stroke=1, fill=0)
    y = top_y - 16

    # Header
    c.setFillColor(HexColor("#0f172a"))
    for index, line in enumerate(title_lines):
        if index:
            y -= title_size + 2
        draw_centred(c, width / 2, y, line, BOLD, title_size)
    y -= 13
    draw_centred(c, width / 2, y, COMPANY_ADDRESS, REGULAR, 9)
    y -= 14
    draw_centred(c, width / 2, y, "(Wage Slip)", BOLD, 10.5)
    y -= 9
    c.setStrokeColor(HexColor("#64748b"))
    c.setLineWidth(0.5)
    c.line(x, y, right_edge, y)
    y -= 19

    # Fields 1-10; a row with wrapped values pushes the following rows down.
    for index, (section, fields) in enumerate(rows):
        if section:
            draw_text(c, x, y, section, BOLD, BODY_SIZE)
        draw_fields(c, y, fields)
        y -= extra_lines(fields) * LINE_GAP
        if index < len(rows) - 1:
            y -= ROW_GAP
    y -= 16

    # Footer disclaimer
    c.setStrokeColor(HexColor("#cbd5e1"))
    c.setLineWidth(0.5)
    c.line(x, y, right_edge, y)
    y -= 12
    c.setFillColor(HexColor("#475569"))
    draw_centred(
        c,
        width / 2,
        y,
        f"This is a computer-generated document and does not require a signature. "
        f"For any inquiries, please contact: {CONTACT_PHONE}",
        REGULAR,
        8,
    )


def build_work_order_pdf(slips: list[PaymentSlip], reward_label: str = "Special Reward") -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4, pageCompression=1)
    pdf.setTitle(f"Payment slips - {slips[0].work_order}" if slips else "Payment slips")

    _, height = A4
    usable_height = height - 2 * PAGE_MARGIN
    # Normal slips keep the usual 4-per-page size; a slip with wrapped lines is taller, and the
    # next slip moves to a new page when it would not fit.
    base_height = (usable_height - (SLIPS_PER_PAGE - 1) * SLIP_GAP) / SLIPS_PER_PAGE
    top_y = height - PAGE_MARGIN
    for index, slip in enumerate(slips):
        layout = slip_layout(slip, reward_label)
        slip_height = base_height + layout[3]
        if index and top_y - slip_height < PAGE_MARGIN - 0.5:
            pdf.showPage()
            top_y = height - PAGE_MARGIN
        draw_slip(pdf, layout, top_y, slip_height)
        top_y -= slip_height + SLIP_GAP

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
