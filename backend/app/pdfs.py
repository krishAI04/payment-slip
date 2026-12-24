from __future__ import annotations

import io
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from reportlab.lib.colors import black
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .parser import PaymentSlip, money

COMPANY_ADDRESS = "HIG-37, L-SECTOR AYODHYA NAGAR BHOPAL(M.P.) - 462041"
CONTACT_PHONE = "9301130200"

SLIPS_PER_PAGE = 3
PAGE_MARGIN = 8 * mm   # top and bottom of the page
SLIP_GAP = 6 * mm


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
    """Split text so the rupee sign can use its own font, in the same weight as the text."""
    run = ""
    for ch in text:
        if ch == RUPEE:
            if run:
                yield run, font
                run = ""
            yield ch, RUPEE_FONT[font]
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
NET_SIZE = 13
LINE_GAP = 11.5       # distance between wrapped lines
CELL_GAP = 8          # empty space kept between neighbouring fields

BOX_X = 20.5          # outer border to page edge
FRAME_GAP = 3.6       # outer border to inner border
TEXT_X = 35.7         # left column text
MIDDLE = A4[0] / 2
COLUMN_X = MIDDLE + 10.8  # right column text
LEFT_VALUE = 99       # label start to value start, fields 1-3
RIGHT_VALUE = 99      # label start to value start, fields 4-6
TITLE_SPACING = 0.12  # letter spacing of the company name, as a fraction of its size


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
    """A label and its value: the value starts at value_x, or ends there when align_right is set."""
    x: float
    label: str
    value_x: float
    lines: list[str]
    align_right: bool = False
    label_font: str = REGULAR
    value_font: str = REGULAR
    size: float = BODY_SIZE


def info_rows(left, right) -> list[list[Field]]:
    """Fields 1-6 in two columns. The right column gives way to a long name when it has room to spare."""
    left = [(label, pdf_text(value, BOLD) or "-") for label, value in left]
    right = [(label, pdf_text(value, BOLD) or "-") for label, value in right]
    right_edge = A4[0] - TEXT_X
    left_value_x = TEXT_X + LEFT_VALUE
    wanted = left_value_x + max(text_width(value, BOLD, BODY_SIZE) for _, value in left) + CELL_GAP
    furthest = right_edge - RIGHT_VALUE - max(text_width(value, BOLD, BODY_SIZE) for _, value in right)
    column_x = max(COLUMN_X, min(wanted, furthest))
    rows = []
    for (left_label, left_value), (right_label, right_value) in zip(left, right):
        rows.append([
            Field(TEXT_X, left_label, left_value_x,
                  wrap_text(left_value, BOLD, BODY_SIZE, column_x - CELL_GAP - left_value_x), value_font=BOLD),
            Field(column_x, right_label, column_x + RIGHT_VALUE,
                  wrap_text(right_value, BOLD, BODY_SIZE, right_edge - column_x - RIGHT_VALUE), value_font=BOLD),
        ])
    return rows


def table_row(left, right, font: str = REGULAR, size: float = BODY_SIZE) -> list[Field]:
    """One 'label ... value' cell on each side of the middle line, values aligned to the right."""
    fields = []
    for x, edge, (label, value) in ((TEXT_X, MIDDLE - 10.8, left), (COLUMN_X, A4[0] - TEXT_X, right)):
        room = edge - x - text_width(label, font, size)
        lines = wrap_text(pdf_text(value, font) or "-", font, size, room)
        fields.append(Field(x, label, edge, lines, True, font, font, size))
    return fields


def extra_height(fields: list[Field]) -> float:
    return max((len(field.lines) - 1) * LINE_GAP * field.size / BODY_SIZE for field in fields)


def draw_fields(c, y: float, fields: list[Field]):
    for field in fields:
        draw_text(c, field.x, y, field.label, field.label_font, field.size)
        for index, line in enumerate(field.lines):
            x = field.value_x - (text_width(line, field.value_font, field.size) if field.align_right else 0)
            draw_text(c, x, y - index * LINE_GAP * field.size / BODY_SIZE, line, field.value_font, field.size)


@dataclass
class Header:
    title_lines: list[str]
    title_size: float
    work_order_lines: list[str]


def title_width(text: str, size: float) -> float:
    return text_width(text, BOLD, size) + size * TITLE_SPACING * (len(text) - 1)


WORK_ORDER_LABEL = "Work Order No.: "


def slip_layout(slip: PaymentSlip, reward_label: str):
    """Work out every field (and how many lines it needs) before drawing, so the box can grow to fit."""
    content_w = A4[0] - 2 * TEXT_X
    # The workbook writes the name as "Techno - Creations"; the slip prints it without the dash.
    title = pdf_text(slip.establishment, BOLD).upper().replace(" - ", " ") or "TECHNO CREATIONS"
    title_size = 19
    while title_size > 11 and title_width(title, title_size) > content_w:
        title_size -= 0.5
    # Wrapping measures without letter spacing, so leave room for it.
    title_lines = [title] if title_width(title, title_size) <= content_w else wrap_text(title, BOLD, title_size, content_w * 0.8)
    work_order = pdf_text(slip.work_order, BOLD) or "-"
    header = Header(title_lines, title_size, wrap_text(
        work_order, BOLD, BODY_SIZE, content_w - text_width(WORK_ORDER_LABEL, REGULAR, BODY_SIZE)))

    rows = [(None, fields) for fields in info_rows(
        [("1. Name of Employee: ", slip.employee), ("2. Father's Name: ", slip.father_name), ("3. ESIC No.: ", slip.esic_number)],
        [("4. Designation: ", slip.designation), ("5. Days Worked: ", money(slip.days)), ("6. Rate Per Day: ", currency(slip.daily_rate))],
    )]
    rows += [("table", fields) for fields in (
        table_row(("a. Basic Wages: ", currency(slip.basic_wages)), ("a. PF: ", currency(slip.pf))),
        table_row((f"b. {reward_label}: ", currency(slip.special_reward)), ("b. ESIC: ", currency(slip.esic))),
        table_row(("c. Total: ", currency(slip.total_pay)), ("c. Total: ", currency(slip.total_deduction)), BOLD),
    )]
    net = table_row(("9. Net Amount Paid: ", currency(slip.net_paid)), ("10. Wage Period: ", slip.wage_period), BOLD, NET_SIZE)
    extra = (
        (len(title_lines) - 1) * (title_size + 2)
        + (len(header.work_order_lines) - 1) * LINE_GAP
        + sum(extra_height(fields) for _, fields in rows)
        + extra_height(net)
    )
    return header, net, rows, extra


def draw_slip(c: canvas.Canvas, layout, top_y: float, slip_height: float):
    """Draw one wage slip inside the box [top_y - slip_height, top_y]."""
    header, net, rows, _ = layout
    left, right = BOX_X + FRAME_GAP, A4[0] - BOX_X - FRAME_GAP
    bottom = top_y - slip_height

    def rule(y: float, thickness: float = 0.7):
        c.setLineWidth(thickness)
        c.line(left, y, right, y)

    c.setStrokeColor(black)
    c.setFillColor(black)
    c.setLineWidth(1.9)
    c.rect(BOX_X, bottom, A4[0] - 2 * BOX_X, slip_height)
    c.setLineWidth(0.7)
    c.rect(left, bottom + FRAME_GAP, right - left, slip_height - 2 * FRAME_GAP)

    # Company, address, work order
    y = top_y - 26
    for index, line in enumerate(header.title_lines):
        if index:
            y -= header.title_size + 2
        c.setFont(BOLD, header.title_size)
        c.drawString(MIDDLE - title_width(line, header.title_size) / 2, y, line, charSpace=header.title_size * TITLE_SPACING)
    y -= 15
    draw_centred(c, MIDDLE, y, COMPANY_ADDRESS, REGULAR, 9.5)
    y -= 14
    first, *others = header.work_order_lines
    label_w = text_width(WORK_ORDER_LABEL, REGULAR, BODY_SIZE)
    x = MIDDLE - (label_w + text_width(first, BOLD, BODY_SIZE)) / 2
    draw_text(c, x, y, WORK_ORDER_LABEL, REGULAR, BODY_SIZE)
    draw_text(c, x + label_w, y, first, BOLD, BODY_SIZE)
    for line in others:
        y -= LINE_GAP
        draw_centred(c, MIDDLE, y, line, BOLD, BODY_SIZE)
    y -= 16.5
    draw_centred(c, MIDDLE, y, "(Wage Slip)", BOLD, 11.5)
    y -= 7
    rule(y)

    # Fields 1-6
    for _, fields in rows[:3]:
        y -= 15
        draw_fields(c, y, fields)
        y -= extra_height(fields)
    y -= 9
    rule(y)
    table_top = y

    # 7. Pay | 8. Deductions
    y -= 12.5
    draw_centred(c, (left + MIDDLE) / 2, y, "7. Pay", BOLD, 11.5)
    draw_centred(c, (MIDDLE + right) / 2, y, "8. Deductions", BOLD, 11.5)
    y -= 5.5
    rule(y)
    for _, fields in rows[3:5]:
        y -= 13.5
        draw_fields(c, y, fields)
        y -= extra_height(fields)
    y -= 6.5
    rule(y)
    y -= 12.5
    draw_fields(c, y, rows[5][1])
    y -= extra_height(rows[5][1]) + 5.5
    rule(y, 1.4)

    # 9. Net amount | 10. Wage period
    y -= 17
    draw_fields(c, y, net)
    y -= extra_height(net) + 10
    rule(y, 1.4)
    c.setLineWidth(0.7)
    c.line(MIDDLE, table_top, MIDDLE, y)

    y = (y + bottom + FRAME_GAP) / 2 - 2.8
    draw_centred(
        c,
        MIDDLE,
        y,
        f"This is a computer-generated document and does not require a signature. "
        f"For any inquiries, please contact: {CONTACT_PHONE}",
        REGULAR,
        9.3,
    )


def build_work_order_pdf(slips: list[PaymentSlip], reward_label: str = "Special Reward") -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4, pageCompression=1)
    pdf.setTitle(f"Payment slips - {slips[0].work_order}" if slips else "Payment slips")

    _, height = A4
    usable_height = height - 2 * PAGE_MARGIN
    # Normal slips keep the usual 3-per-page size; a slip with wrapped lines is taller, and the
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
