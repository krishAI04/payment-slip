# Payment Slip Generator

A small Excel-to-PDF utility that runs entirely in the browser: the Excel file is never uploaded. It reads the supplied FORM-XVII workbook structure, validates every employee record, groups slips by Work Order, and downloads all Work Order PDFs as one ZIP.

## Run locally

1. Install Node 22+.
2. In `frontend`, run `npm install` then `npm run dev`.
3. Open the shown URL and choose an `.xlsx` or legacy `.xls` file.

`npm test` runs the tests.

## Deploy

The app is a static site: run `npm ci && npm run build` in `frontend` and host `frontend/dist` on any static host.

On Render, `render.yaml` defines it as the free static site `payment-slip-static`. It also still defines the older Python web service `payment-slip` (`backend`), which can be removed once the static site is in use.

## Workbook mapping

The parser finds each `FORM-XVII` section and uses its local heading area for Work Order, establishment, location, work description, and wage period. It locates columns by their header text (so inserted or reordered columns still work), reading: Name of Employee, Father's Name, ESIC No., Designation, No. of days worked, Daily rate, Basic Wages, Special Reward, Total, PF, ESIC, Total deductions, and Net Amount Paid. Father's Name and ESIC No. are optional (older sheets without them still work). It reads the active sheet, or the first sheet with `FORM-XVII` sections.

Blank, `NaN`, `-`, `N/A` and Excel error cells (`#N/A`, `#VALUE!`, ...) never stop generation: Basic falls back to days × rate, Total pay to basic + reward, Total deduction to PF + ESIC, Net to total − deductions, and anything else to 0. On the PDF, every value is printed in full and fields never overlap: a long name first pushes the right-hand column over, and a value that still does not fit wraps onto several lines. Such a slip grows taller, and the next slip moves to a new page if needed; normal slips stay 3 per page.

Each A4 page holds three slips. Sections that share the same Work Order are combined in one PDF. Filename-invalid characters are replaced with hyphens.

## Template adjustments

Company address and contact phone are static values from the supplied wage-slip sample and are kept in `frontend/src/pdfs.js`. Update `COMPANY_ADDRESS`, `CONTACT_PHONE`, or `drawSlip` to change the visual template. The remaining values come from Excel.

Slips use the bundled Liberation Serif in `frontend/src/fonts`, which is metric-compatible with Times New Roman. It has no `₹` glyph, so that sign is drawn with the bundled DejaVu Serif. Both bundled fonts are freely licensed (licence files are next to them).

Each Work Order has a checkbox in the app: ticked prints "Bonus" on its slips, unticked prints "Special Reward". Nothing is uploaded or stored.
