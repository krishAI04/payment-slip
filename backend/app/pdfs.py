from __future__ import annotations

import io
from decimal import Decimal, ROUND_HALF_UP

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

from .parser import PaymentSlip, money

COMPANY_ADDRESS = "HIG-37 L-SECTOR AYODHYA NAGAR BHOPAL (M.P.) - 462041"
CONTACT_PHONE = "9301130200"

SLIPS_PER_PAGE = 4
PAGE_MARGIN = 8 * mm
SLIP_GAP = 4 * mm


def currency(value: Decimal) -> str:
    rounded = value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return f"Rs. {money(rounded)}"


BODY_SIZE = 10.5
MIN_SIZE = 8


def pdf_text(value) -> str:
    """Standard PDF fonts only cover Latin-1; swap the rupee sign and drop anything else unprintable."""
    text = str(value if value is not None else "").replace("₹", "Rs.")
    text = " ".join(text.split())
    return text.encode("latin-1", "replace").decode("latin-1")


def fit_text(text, font, size, max_width):
    """Truncate text with an ellipsis if it won't fit in max_width."""
    if stringWidth(text, font, size) <= max_width:
        return text
    ell = "..."
    while text and stringWidth(text + ell, font, size) > max_width:
        text = text[:-1]
    return text.rstrip() + ell if text else ""


def draw_field(c, x, y, max_width, label, value, bold=True, align="left"):
    """Draw 'label value' inside a cell of max_width.
    Long values first shrink the font, then get an ellipsis, so text never runs into the next cell."""
    label_font = "Helvetica-Bold" if bold else "Helvetica"
    value = pdf_text(value) or "-"
    size = BODY_SIZE
    while size > MIN_SIZE and stringWidth(label, label_font, size) + stringWidth(value, "Helvetica", size) > max_width:
        size -= 0.25
    label_w = stringWidth(label, label_font, size)
    value = fit_text(value, "Helvetica", size, max(max_width - label_w, 0))
    total_w = label_w + stringWidth(value, "Helvetica", size)
    start_x = x + max_width - total_w if align == "right" else x
    c.setFont(label_font, size)
    c.drawString(start_x, y, label)
    c.setFont("Helvetica", size)
    c.drawString(start_x + label_w, y, value)


def draw_row(c, x, y, width, fields, gap=8):
    """fields: list of (fraction_of_width, label, value, bold, align)."""
    cursor = x
    for fraction, label, value, bold, align in fields:
        cell_w = width * fraction
        draw_field(c, cursor, y, cell_w - gap, label, value, bold, align)
        cursor += cell_w


def draw_slip(c: canvas.Canvas, slip: PaymentSlip, top_y: float, slot_height: float, reward_label: str):
    """Draw one wage slip inside the box [top_y - slot_height, top_y]."""
    width, _ = A4
    margin = PAGE_MARGIN
    box_bottom = top_y - slot_height
    inner_width = width - 2 * margin

    c.setStrokeColor(HexColor("#1e293b"))
    c.setLineWidth(0.8)
    c.roundRect(margin, box_bottom, inner_width, slot_height, 2.5 * mm, stroke=1, fill=0)

    pad = 8 * mm
    x = margin + pad
    right_edge = width - margin - pad
    content_w = right_edge - x
    y = top_y - 16

    # Header
    c.setFillColor(HexColor("#0f172a"))
    title = pdf_text(slip.establishment).upper() or "M/S TECHNO CREATIONS"
    c.setFont("Helvetica-Bold", 14)
    c.drawCentredString(width / 2, y, fit_text(title, "Helvetica-Bold", 14, content_w))
    y -= 13
    c.setFont("Helvetica", 9)
    c.drawCentredString(width / 2, y, COMPANY_ADDRESS)
    y -= 14
    c.setFont("Helvetica-Bold", 10.5)
    c.drawCentredString(width / 2, y, "(Wage Slip)")
    y -= 9
    c.setStrokeColor(HexColor("#64748b"))
    c.setLineWidth(0.5)
    c.line(x, y, right_edge, y)
    y -= 19

    # 1-2: Employee / Father's name
    draw_row(c, x, y, content_w, [
        (0.5, "1. Name of Employee: ", slip.employee, True, "left"),
        (0.5, "2. Father's Name: ", slip.father_name, True, "left"),
    ])
    y -= 18

    # 3-6: ESIC No / Designation / Days / Rate
    draw_row(c, x, y, content_w, [
        (0.30, "3. ESIC No.: ", slip.esic_number, True, "left"),
        (0.24, "4. Designation: ", slip.designation, True, "left"),
        (0.17, "5. Days: ", money(slip.days), True, "left"),
        (0.29, "6. Rate Per Day: ", currency(slip.daily_rate), True, "left"),
    ])
    y -= 18

    # 7: Pay
    section_w = 78
    rest = content_w - section_w
    c.setFont("Helvetica-Bold", BODY_SIZE)
    c.drawString(x, y, "7. Pay")
    draw_row(c, x + section_w, y, rest, [
        (0.33, "a. Basic Wages: ", currency(slip.basic_wages), False, "left"),
        (0.38, f"b. {reward_label}: ", currency(slip.special_reward), False, "left"),
        (0.29, "c. Total: ", currency(slip.total_pay), False, "left"),
    ])
    y -= 18

    # 8: Deductions
    c.setFont("Helvetica-Bold", BODY_SIZE)
    c.drawString(x, y, "8. Deductions")
    draw_row(c, x + section_w, y, rest, [
        (0.33, "a. PF: ", currency(slip.pf), False, "left"),
        (0.38, "b. ESIC: ", currency(slip.esic), False, "left"),
        (0.29, "c. Total: ", currency(slip.total_deduction), False, "left"),
    ])
    y -= 18

    # 9-10: Net paid / Wage period
    draw_row(c, x, y, content_w, [
        (0.5, "9. Net Amount Paid: ", currency(slip.net_paid), True, "left"),
        (0.5, "10. Wage Period: ", slip.wage_period, True, "left"),
    ])
    y -= 16

    # Footer disclaimer
    c.setStrokeColor(HexColor("#cbd5e1"))
    c.setLineWidth(0.5)
    c.line(x, y, right_edge, y)
    y -= 12
    c.setFillColor(HexColor("#475569"))
    c.setFont("Helvetica-Oblique", 8)
    c.drawCentredString(
        width / 2,
        y,
        f"This is a computer-generated document and does not require a signature. "
        f"For any inquiries, please contact: {CONTACT_PHONE}",
    )


def build_work_order_pdf(slips: list[PaymentSlip], reward_label: str = "Special Reward") -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4, pageCompression=1)
    pdf.setTitle(f"Payment slips - {slips[0].work_order}" if slips else "Payment slips")

    width, height = A4
    usable_height = height - 2 * PAGE_MARGIN
    slot_height = (usable_height - (SLIPS_PER_PAGE - 1) * SLIP_GAP) / SLIPS_PER_PAGE

    for i, slip in enumerate(slips):
        pos = i % SLIPS_PER_PAGE
        if pos == 0 and i != 0:
            pdf.showPage()

        top_y = height - PAGE_MARGIN - pos * (slot_height + SLIP_GAP)
        draw_slip(pdf, slip, top_y, slot_height, reward_label)

    pdf.showPage()
    pdf.save()
    return buffer.getvalue()
