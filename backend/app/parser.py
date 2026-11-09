from __future__ import annotations

import datetime as dt
import io
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from openpyxl import load_workbook
import xlrd


class ValidationError(Exception):
    def __init__(self, message: str, rows: list[int] | None = None):
        self.message, self.rows = message, rows or []


@dataclass
class PaymentSlip:
    row: int
    work_order: str
    employee: str
    designation: str
    days: Decimal
    daily_rate: Decimal
    basic_wages: Decimal
    special_reward: Decimal
    total_pay: Decimal
    pf: Decimal
    esic: Decimal
    total_deduction: Decimal
    net_paid: Decimal
    wage_period: str
    establishment: str
    location: str
    nature_of_work: str
    father_name: str = ""
    esic_number: str = ""

    def public(self):
        return {"workOrder": self.work_order, "employee": self.employee, "amount": money(self.net_paid), "row": self.row}


# Cell contents that mean "no value": blanks, dashes, NaN and Excel error codes.
MISSING_TEXT = {"", "-", "--", "N/A", "NA", "NAN", "NONE", "NULL", "NIL", "#N/A", "#VALUE!", "#DIV/0!", "#REF!", "#NAME?", "#NUM!", "#NULL!"}
ZERO = Decimal("0")
CENTS = Decimal("0.01")


def clean(value) -> str:
    if value is None or (isinstance(value, float) and value != value):  # None or NaN
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (dt.datetime, dt.date)):
        return value.strftime("%b-%Y")
    text = re.sub(r"\s+", " ", str(value)).strip()
    return "" if text.upper() in MISSING_TEXT else text


def optional_number(value) -> Decimal | None:
    """Parse a cell as money/quantity. Returns None for blank, NaN, error or non-numeric cells."""
    if isinstance(value, bool):
        return None
    text = clean(value).replace(",", "").replace("₹", "").replace("Rs.", "").replace("Rs", "").strip()
    if not text:
        return None
    try:
        result = Decimal(text)
    except (InvalidOperation, ValueError):
        return None
    if not result.is_finite():
        return None
    result = result.quantize(CENTS, ROUND_HALF_UP)
    return ZERO if result == 0 else result  # normalise -0.00


def text_after(value, marker: str) -> str:
    return re.sub(re.escape(marker), "", clean(value), flags=re.I).strip(" :-")


def serial_number(value) -> int | None:
    number = optional_number(value)
    if number is None or number <= 0 or number != number.to_integral_value():
        return None
    return int(number)


def header_value(rows: list[list], marker: str) -> str:
    """Find 'Marker: value' in the header rows. Falls back to the next filled cell when the value is in its own cell."""
    for values in rows:
        for index, value in enumerate(values):
            if marker.lower() not in clean(value).lower():
                continue
            inline = text_after(value, marker)
            if inline:
                return inline
            return next((clean(other) for other in values[index + 1:] if clean(other)), "")
    return ""


# ---------- column detection ----------

def find_header_row(ws, start: int, end: int) -> int | None:
    for row in range(start, min(end, start + 15)):
        if any("name of employee" in clean(ws.cell(row, column).value).lower() for column in range(1, ws.max_column + 1)):
            return row
    return None


def detect_columns(ws, header_row: int, end: int) -> dict[str, int]:
    """Map fields to column numbers by reading the (multi-row) table header, so inserted/moved columns still work."""
    last_header = header_row
    for row in range(header_row + 1, min(end, header_row + 15)):
        if serial_number(ws.cell(row, 1).value) is not None and clean(ws.cell(row, 2).value):
            break
        last_header = row
    labels: dict[int, str] = {}
    for column in range(1, ws.max_column + 1):
        parts = [clean(ws.cell(row, column).value) for row in range(header_row, last_header + 1)]
        labels[column] = " ".join(part for part in parts if part).lower()

    def first(predicate, after: int = 0, before: int = 10_000) -> int | None:
        return next((column for column, label in labels.items() if after < column < before and label and predicate(label)), None)

    columns: dict[str, int | None] = {}
    columns["employee"] = first(lambda s: "name of employee" in s)
    columns["father"] = first(lambda s: "father" in s or "husband" in s)
    columns["esic_no"] = first(lambda s: re.search(r"esic\s*(no|number|ip)", s) is not None)
    columns["designation"] = first(lambda s: "designation" in s)
    columns["days"] = first(lambda s: "days" in s)
    columns["rate"] = first(lambda s: "rate" in s and "esic" not in s and "pf" not in s)
    columns["pf"] = first(lambda s: re.search(r"\bpf\b|p\.f", s) is not None)
    is_esic_deduction = lambda s: "esic" in s and re.search(r"esic\s*(no|number|ip)", s) is None
    columns["esic"] = first(is_esic_deduction, after=columns["pf"] or 0)
    columns["net"] = first(lambda s: "net" in s)
    deductions_start = columns["pf"] or columns["esic"] or columns["net"] or 10_000
    columns["basic"] = first(lambda s: "basic" in s, before=deductions_start)
    columns["reward"] = first(lambda s: "reward" in s or "bonus" in s, before=deductions_start)
    pay_start = max(c for c in (columns["basic"], columns["reward"], columns["rate"]) if c) if any((columns["basic"], columns["reward"], columns["rate"])) else 0
    columns["total"] = first(lambda s: "total" in s, after=pay_start, before=deductions_start)
    columns["deduction"] = first(lambda s: "total" in s, after=max(c for c in (columns["pf"], columns["esic"]) if c) if (columns["pf"] or columns["esic"]) else deductions_start, before=columns["net"] or 10_000)
    if columns["employee"] is None or (columns["net"] is None and columns["basic"] is None and columns["days"] is None):
        raise ValidationError(f'Could not find the payment table columns (e.g. "Name of Employee", "Net Amt. Paid") near Excel row {header_row}.', [header_row])
    return {key: value for key, value in columns.items() if value is not None}


# ---------- workbook ----------

def open_sheets(content: bytes) -> list:
    try:
        if content.startswith(b"\xd0\xcf\x11\xe0"):
            workbook = xlrd.open_workbook(file_contents=content)
            return [XlsSheet(workbook.sheet_by_index(index)) for index in range(workbook.nsheets)]
        workbook = load_workbook(io.BytesIO(content), data_only=True, read_only=False)
        active = workbook.active
        return [active] + [sheet for sheet in workbook.worksheets if sheet is not active]
    except Exception:
        raise ValidationError("We could not read this Excel file. Please upload a valid .xlsx workbook.")


def form_starts(ws) -> list[int]:
    return [row for row in range(1, ws.max_row + 1) if clean(ws.cell(row, 1).value).upper().replace(" ", "") == "FORM-XVII"]


def parse_workbook(content: bytes) -> list[PaymentSlip]:
    # Use the active (first) sheet; fall back to the first sheet that has FORM-XVII sections.
    sheets = open_sheets(content)
    worksheet, starts = next(((sheet, form_starts(sheet)) for sheet in sheets if form_starts(sheet)), (None, []))
    if not starts:
        raise ValidationError('This file does not contain the required "FORM-XVII" payment sections.')
    slips: list[PaymentSlip] = []
    for index, start in enumerate(starts):
        end = starts[index + 1] if index + 1 < len(starts) else worksheet.max_row + 1
        header_row = find_header_row(worksheet, start, end)
        if header_row is None:
            raise ValidationError(f'Could not find the "Name of Employee" table header near Excel row {start}.', [start])
        header = [[worksheet.cell(row, column).value for column in range(1, worksheet.max_column + 1)] for row in range(start, header_row)]
        all_header_values = [value for row in header for value in row]
        work_order = header_value(header, "W. O. NO.") or header_value(header, "W.O. NO.") or header_value(header, "Work Order")
        if not work_order:
            raise ValidationError(f"Missing Work Order Number near Excel row {start}.", [start])
        establishment = header_value(header, "Name of Establishment")
        wage_period = header_value(header, "Wage Period")
        nature = next((clean(value) for value in all_header_values if "MAINT" in clean(value).upper() or "TEST" in clean(value).upper()), "")
        location = next((clean(value) for value in all_header_values if "BHEL" in clean(value).upper()), "")
        columns = detect_columns(worksheet, header_row, end)

        def cell(row: int, key: str):
            column = columns.get(key)
            return worksheet.cell(row, column).value if column else None

        for row in range(header_row + 1, end):
            employee = clean(cell(row, "employee"))
            if serial_number(worksheet.cell(row, 1).value) is None or not employee:
                continue
            slips.append(build_slip(row, cell, employee, work_order, wage_period, establishment, location, nature))
    if not slips:
        raise ValidationError("No employee payment records were found in the FORM-XVII sections.")
    return slips


def build_slip(row, cell, employee, work_order, wage_period, establishment, location, nature) -> PaymentSlip:
    """Blank/NaN/error amounts never break generation: they are derived from the other columns or treated as 0."""
    value = lambda key: optional_number(cell(row, key))
    days = value("days") or ZERO
    rate = value("rate") or ZERO
    basic = value("basic")
    if basic is None:
        basic = (days * rate).quantize(CENTS, ROUND_HALF_UP)
    reward = value("reward") or ZERO
    total = value("total")
    if total is None:
        total = basic + reward
    pf = value("pf") or ZERO
    esic = value("esic") or ZERO
    deduction = value("deduction")
    if deduction is None:
        deduction = pf + esic
    net = value("net")
    if net is None:
        net = total - deduction
    return PaymentSlip(
        row, work_order, employee, clean(cell(row, "designation")), days, rate, basic, reward, total, pf, esic, deduction, net,
        wage_period, establishment, location, nature, clean(cell(row, "father")), clean(cell(row, "esic_no")),
    )


class XlsSheet:
    """Tiny adapter so legacy .xls cells use the same 1-based access as openpyxl."""

    def __init__(self, sheet):
        self.sheet = sheet
        self.max_row = sheet.nrows
        self.max_column = sheet.ncols

    def cell(self, row: int, column: int):
        value = None
        if row <= self.sheet.nrows and column <= self.sheet.ncols:
            if self.sheet.cell_type(row - 1, column - 1) not in (xlrd.XL_CELL_ERROR, xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                value = self.sheet.cell_value(row - 1, column - 1)
        return type("Cell", (), {"value": value})()


def money(value: Decimal) -> str:
    return f"{value:,.2f}".rstrip("0").rstrip(".")
