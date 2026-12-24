import io
import re
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from openpyxl import Workbook

from app.parser import ValidationError, parse_workbook
from app.pdfs import build_work_order_pdf, currency, slip_layout
from app.main import make_outputs

NEW_HEADER = ["S.No", "Name of Employee", "Father's Name", "ESIC No.", "Designation", "No. of days worked", "Daily rate (₹)", "Amount of wage earned", None, None, "Deduction (₹)", None, None, "Net Amt.Paid (₹)"]
NEW_SUB1 = [None] * 7 + ["Basic Wages (₹)", "Special Reward (₹)", "Total (₹)"]
NEW_SUB2 = [None] * 10 + ["PF 12% on Cl. 8", "ESIC .75% on Cl. 8", "Total (₹)"]
OLD_HEADER = ["S.No", "Name of Employee", "Designation", "No. of days worked", "Daily rate ", "Amount of wage earned", None, None, "Deduction ", None, None, "Net Amt.Paid"]
OLD_SUB1 = [None] * 5 + ["Basic Wages", "Special Reward", "Total"]
OLD_SUB2 = [None] * 10 + ["Total"]
OLD_SUB3 = [None] * 8 + ["PF 12%", "ESIC .75%"]
OLD_SUB4 = [None] * 8 + ["ON Basic wages or", "ON Basic wages "]


def workbook_bytes(header_rows, data_rows, work_order="HR/FNX/2627/0472", period="Wage Period: Nov-2026"):
    wb = Workbook()
    ws = wb.active
    ws.append(["FORM-XVII"])
    ws.append(["Name of Establishment :- Techno - Creations"])
    ws.append([None] * 10 + ["BHEL Bhopal"])
    ws.append(["Nature & Location of work:- ", None, None, None, "MAINT. WORK FNX", None, None, None, period])
    ws.append([f"W. O. NO. :- {work_order}"] if work_order else [None])
    for row in header_rows:
        ws.append(row)
    ws.append([f"Cl. {i}" for i in range(1, len(header_rows[0]) + 1)])
    for row in data_rows:
        ws.append(row)
    ws.append(["TOTAL"])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def new_format(rows, **kwargs):
    return workbook_bytes([NEW_HEADER, NEW_SUB1, NEW_SUB2, [], [], []], rows, **kwargs)


class SuppliedWorkbookTests(TestCase):
    def test_pdf_amounts_round_to_whole_rupees(self):
        self.assertEqual(currency(Decimal("1326.49")), "₹ 1,326")
        self.assertEqual(currency(Decimal("1326.50")), "₹ 1,327")

    def test_new_format_reads_father_name_and_esic_number(self):
        content = new_format([[1, "Radhesyam Verma", "Lal Ji Ram Verma", "1812495008", "SW", 1, 588, 588, 0, 588, 70.56, 4.41, 74.97, 513.03, "N"]])
        slip = parse_workbook(content)[0]
        self.assertEqual((slip.employee, slip.father_name, slip.esic_number), ("Radhesyam Verma", "Lal Ji Ram Verma", "1812495008"))
        self.assertEqual((slip.days, slip.daily_rate, slip.basic_wages, slip.total_pay), (Decimal("1"), Decimal("588"), Decimal("588"), Decimal("588")))
        self.assertEqual((slip.pf, slip.esic, slip.total_deduction, slip.net_paid), (Decimal("70.56"), Decimal("4.41"), Decimal("74.97"), Decimal("513.03")))
        self.assertEqual((slip.work_order, slip.wage_period), ("HR/FNX/2627/0472", "Nov-2026"))

    def test_numeric_esic_number_has_no_decimal_point(self):
        content = new_format([[1, "A", "B", 8102142001.0, "USW", 1, 484, 484, 0, 484, 58.08, 3.63, 61.71, 422.29]])
        self.assertEqual(parse_workbook(content)[0].esic_number, "8102142001")

    def test_old_format_still_works(self):
        content = workbook_bytes([OLD_HEADER, OLD_SUB1, OLD_SUB2, OLD_SUB3, OLD_SUB4, []], [[7, "DINESH KUSHWAHA", "SW", 15, 588, 8820, 0, 8820, 1058.4, 66.15, 1124.5500000000002, 7695.45, "N"]])
        slip = parse_workbook(content)[0]
        self.assertEqual((slip.father_name, slip.esic_number), ("", ""))
        self.assertEqual((slip.basic_wages, slip.pf, slip.esic, slip.total_deduction, slip.net_paid), (Decimal("8820"), Decimal("1058.40"), Decimal("66.15"), Decimal("1124.55"), Decimal("7695.45")))

    def test_blank_nan_and_error_cells_do_not_break(self):
        rows = [
            [1, "Blank Amounts", None, None, "SW", 2, 500, None, None, None, None, None, None, None],
            [2, "Nan Amounts", "nan", "NaN", "SW", 2, 500, 1000, "nan", float("nan"), "#N/A", "#VALUE!", "-", "N/A"],
            [3, "Zero Days", "", "", "", 0, 0, 0, 0, 0, 0, 0, 0, 0],
            [4, "Text Garbage", "X", "Y", "SW", "abc", "xyz", "1,000", "Rs. 50", None, 120, 7.5, None, None],
        ]
        slips = {slip.employee: slip for slip in parse_workbook(new_format(rows))}
        blank = slips["Blank Amounts"]
        self.assertEqual((blank.basic_wages, blank.total_pay, blank.total_deduction, blank.net_paid), (Decimal("1000"), Decimal("1000"), Decimal("0"), Decimal("1000")))
        nan = slips["Nan Amounts"]
        self.assertEqual((nan.father_name, nan.esic_number), ("", ""))
        self.assertEqual((nan.special_reward, nan.total_pay, nan.pf, nan.esic, nan.total_deduction, nan.net_paid), (Decimal("0"), Decimal("1000"), Decimal("0"), Decimal("0"), Decimal("0"), Decimal("1000")))
        self.assertEqual(slips["Zero Days"].net_paid, Decimal("0"))
        garbage = slips["Text Garbage"]
        self.assertEqual((garbage.days, garbage.basic_wages, garbage.special_reward, garbage.total_pay, garbage.total_deduction, garbage.net_paid), (Decimal("0"), Decimal("1000"), Decimal("50"), Decimal("1050"), Decimal("127.50"), Decimal("922.50")))
        self.assertTrue(build_work_order_pdf(list(slips.values())).startswith(b"%PDF"))

    def test_negative_zero_is_normalised(self):
        slip = parse_workbook(new_format([[1, "A", "B", "C", "SW", 1, 1, 1, 0, 1, 0, 0, 0, -0.0000001]]))[0]
        self.assertEqual(str(slip.net_paid), "0")

    def test_long_values_and_unicode_render(self):
        long_name = "Shivansh Singh Bhadoria Kumar Prasad Vishwakarma Chaturvedi " * 3
        rows = [[1, long_name, long_name, "81021420018102142001", "Senior Supervisor Electrical Maintenance", 31.5, 9999999.99, 99999999999, 99999999999, 199999999998, 99999999, 99999999, 199999999, 99999999999.99],
                [2, "रमेश कुमार", "सुरेश", "1", "SW", 1, 1, 1, 0, 1, 0, 0, 0, 1]]
        slips = parse_workbook(new_format(rows))
        pdf = build_work_order_pdf(slips, "Bonus")
        self.assertTrue(pdf.startswith(b"%PDF"))

    def test_long_values_are_wrapped_never_cut(self):
        long_name = "Shivansh Singh Bhadoria Kumar Prasad Vishwakarma Chaturvedi Shrivastava"
        long_esic = "81021420018102142001"
        rows = [[1, long_name, long_name + " Senior", long_esic, "Senior Supervisor Electrical Maintenance", 31.5, 9999999.99, 99999999999, 99999999999, 199999999998, 99999999, 99999999, 199999999, 99999999999.99]]
        slip = parse_workbook(new_format(rows))[0]
        _, _, layout_rows, extra = slip_layout(slip, "Bonus")
        values = {field.label: field.lines for _, fields in layout_rows for field in fields}
        self.assertTrue(all(field.size == 10.5 for _, fields in layout_rows for field in fields))
        self.assertEqual(" ".join(values["1. Name of Employee: "]), long_name)
        self.assertEqual(" ".join(values["2. Father's Name: "]), long_name + " Senior")
        self.assertEqual("".join(values["3. ESIC No.: "]), long_esic)
        self.assertEqual(" ".join(values["4. Designation: "]), "Senior Supervisor Electrical Maintenance")
        self.assertGreater(extra, 0)
        self.assertFalse(any("..." in line for lines in values.values() for line in lines))

    def test_normal_slips_stay_three_per_page(self):
        rows = [[i, f"Employee {i}", "Father", "1812495008", "SW", 1, 588, 588, 0, 588, 70.56, 4.41, 74.97, 513.03] for i in range(1, 7)]
        slips = parse_workbook(new_format(rows))
        self.assertEqual(len(re.findall(rb"/Type /Page[^s]", build_work_order_pdf(slips))), 2)

    def test_slip_shows_company_work_order_and_net_amount(self):
        slip = parse_workbook(new_format([[1, "A", "B", "1812495008", "SW", 1, 588, 588, 0, 588, 70.56, 4.41, 74.97, 513.03]]))[0]
        header, net, _, extra = slip_layout(slip, "Bonus")
        self.assertEqual((header.title_lines, header.work_order_lines), (["TECHNO CREATIONS"], ["HR/FNX/2627/0472"]))
        self.assertEqual([field.lines for field in net], [["₹ 513"], ["Nov-2026"]])
        self.assertEqual(extra, 0)

    def test_missing_work_order_is_reported(self):
        with self.assertRaises(ValidationError):
            parse_workbook(new_format([[1, "A", "B", "C", "SW", 1, 1, 1, 0, 1, 0, 0, 0, 1]], work_order=None))

    def test_not_a_workbook_is_reported(self):
        with self.assertRaises(ValidationError):
            parse_workbook(b"not an excel file")

    def test_groups_records_and_builds_pdf(self):
        sample = Path(r"C:\Users\hp\Downloads\FNX All Machines 0472.xlsx")
        if not sample.exists():
            self.skipTest("The supplied sample workbook is unavailable.")
        slips = parse_workbook(sample.read_bytes())
        self.assertEqual(len(slips), 84)
        self.assertEqual(slips[0].father_name, "Lal Ji Ram Verma")
        outputs = make_outputs(slips)
        self.assertEqual(list(outputs), ["HR/FNX/2627/0472"])
        self.assertTrue(all(pdf.startswith(b"%PDF") for pdf in outputs.values()))
