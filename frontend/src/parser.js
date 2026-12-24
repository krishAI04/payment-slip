import { read, utils, SSF } from 'xlsx';

// Money, days and rates are kept as whole hundredths (cents) so sums are exact.

// Cell contents that mean "no value": blanks, dashes, NaN and Excel error codes.
const MISSING_TEXT = new Set(['', '-', '--', 'N/A', 'NA', 'NAN', 'NONE', 'NULL', 'NIL', '#N/A', '#VALUE!', '#DIV/0!', '#REF!', '#NAME?', '#NUM!', '#NULL!']);
const ESIC_NUMBER = /esic\s*(no|number|ip)/;
const LAST = 10_000;

export function clean(value) {
  const text = String(value ?? '').replace(/\s+/g, ' ').trim();
  return MISSING_TEXT.has(text.toUpperCase()) ? '' : text;
}

const roundHalfUp = value => Math.sign(value) * Math.round(Math.abs(value)) || 0; // "|| 0" also turns -0 into 0

/** Parse a cell as cents. Returns null for blank, NaN, error or non-numeric cells. */
export function optionalNumber(value) {
  if (typeof value === 'boolean') return null;
  const text = clean(value).replace(/,|₹|Rs\.?/g, '').trim();
  const match = /^([+-]?(?:\d+\.?\d*|\.\d+))(?:e([+-]?\d+))?$/i.exec(text);
  if (!match) return null;
  // Shift the decimal point in the text, not by multiplying: 1.005 * 100 is 100.49999999999999.
  const cents = Number(`${match[1]}e${Number(match[2] ?? 0) + 2}`);
  return Number.isFinite(cents) ? roundHalfUp(cents) : null;
}

function isSerialNumber(value) {
  const cents = optionalNumber(value);
  return cents !== null && cents > 0 && cents % 100 === 0;
}

export const money = cents => (cents / 100).toLocaleString('en-US', { maximumFractionDigits: 2 });
export const currency = cents => `₹ ${roundHalfUp(cents / 100).toLocaleString('en-US')}`;

/** Find 'Marker: value' in the header rows. Falls back to the next filled cell when the value is in its own cell. */
function headerValue(rows, marker) {
  for (const values of rows) {
    for (const [index, value] of values.entries()) {
      const text = clean(value);
      if (!text.toLowerCase().includes(marker.toLowerCase())) continue;
      const inline = text.replaceAll(new RegExp(marker.replace(/[.]/g, '\\.'), 'gi'), '').replace(/^[ :-]+|[ :-]+$/g, '');
      return inline || values.slice(index + 1).map(clean).find(Boolean) || '';
    }
  }
  return '';
}

/** 1-based cell access over a SheetJS sheet. Dates become "Nov-2026"; errors count as blank. */
class Sheet {
  constructor(sheet) {
    this.sheet = sheet;
    const { e } = utils.decode_range(sheet['!ref'] || 'A1');
    this.maxRow = e.r + 1;
    this.maxColumn = e.c + 1;
  }

  cell(row, column) {
    const cell = this.sheet[utils.encode_cell({ r: row - 1, c: column - 1 })];
    if (!cell || cell.t === 'e') return null;
    if (cell.t === 'n' && cell.z && SSF.is_date(cell.z)) return SSF.format('mmm-yyyy', cell.v);
    return cell.v;
  }

  row(row) {
    return Array.from({ length: this.maxColumn }, (_, index) => this.cell(row, index + 1));
  }
}

function openSheets(bytes) {
  const isXls = [0xd0, 0xcf, 0x11, 0xe0].every((byte, index) => bytes[index] === byte);
  const isZip = bytes[0] === 0x50 && bytes[1] === 0x4b;
  try {
    // SheetJS reads any text as CSV, so other files have to be refused here.
    if (!isXls && !isZip) throw new Error();
    const workbook = read(bytes, { type: 'array', cellNF: true });
    const names = [...workbook.SheetNames];
    const active = isXls ? 0 : Number(workbook.Workbook?.WBView?.[0]?.activeTab ?? 0);
    if (names[active]) names.unshift(...names.splice(active, 1));
    return names.map(name => new Sheet(workbook.Sheets[name]));
  } catch {
    throw new Error('We could not read this Excel file. Please upload a valid .xlsx workbook.');
  }
}

function formStarts(sheet) {
  const starts = [];
  for (let row = 1; row <= sheet.maxRow; row++) {
    if (clean(sheet.cell(row, 1)).toUpperCase().replaceAll(' ', '') === 'FORM-XVII') starts.push(row);
  }
  return starts;
}

function findHeaderRow(sheet, start, end) {
  for (let row = start; row < Math.min(end, start + 15); row++) {
    if (sheet.row(row).some(value => clean(value).toLowerCase().includes('name of employee'))) return row;
  }
  return null;
}

/** Map fields to column numbers by reading the (multi-row) table header, so inserted/moved columns still work. */
function detectColumns(sheet, headerRow, end) {
  const headerRows = [sheet.row(headerRow)];
  for (let row = headerRow + 1; row < Math.min(end, headerRow + 15); row++) {
    if (isSerialNumber(sheet.cell(row, 1)) && clean(sheet.cell(row, 2))) break;
    headerRows.push(sheet.row(row));
  }
  const labels = headerRows[0].map((_, index) => headerRows.map(row => clean(row[index])).filter(Boolean).join(' ').toLowerCase());

  // Column numbers start at 1, so 0 means "not found".
  const first = (test, after = 0, before = LAST) => labels.findIndex((label, index) => index + 1 > after && index + 1 < before && label && test(label)) + 1;

  const columns = {
    employee: first(s => s.includes('name of employee')),
    father: first(s => s.includes('father') || s.includes('husband')),
    esicNumber: first(s => ESIC_NUMBER.test(s)),
    designation: first(s => s.includes('designation')),
    days: first(s => s.includes('days')),
    rate: first(s => s.includes('rate') && !s.includes('esic') && !s.includes('pf')),
    pf: first(s => /\bpf\b|p\.f/.test(s)),
    net: first(s => s.includes('net')),
  };
  columns.esic = first(s => s.includes('esic') && !ESIC_NUMBER.test(s), columns.pf);
  const deductionsStart = columns.pf || columns.esic || columns.net || LAST;
  columns.basic = first(s => s.includes('basic'), 0, deductionsStart);
  columns.reward = first(s => s.includes('reward') || s.includes('bonus'), 0, deductionsStart);
  columns.total = first(s => s.includes('total'), Math.max(columns.basic, columns.reward, columns.rate), deductionsStart);
  columns.deduction = first(s => s.includes('total'), Math.max(columns.pf, columns.esic) || deductionsStart, columns.net || LAST);
  if (!columns.employee || !(columns.net || columns.basic || columns.days)) {
    throw new Error(`Could not find the payment table columns (e.g. "Name of Employee", "Net Amt. Paid") near Excel row ${headerRow}.`);
  }
  return columns;
}

/** Blank/NaN/error amounts never break generation: they are derived from the other columns or treated as 0. */
function buildSlip(cell) {
  const value = key => optionalNumber(cell(key));
  const days = value('days') ?? 0;
  const rate = value('rate') ?? 0;
  const basic = value('basic') ?? roundHalfUp(days * rate / 100);
  const reward = value('reward') ?? 0;
  const total = value('total') ?? basic + reward;
  const pf = value('pf') ?? 0;
  const esic = value('esic') ?? 0;
  const deduction = value('deduction') ?? pf + esic;
  const net = value('net') ?? total - deduction;
  return {
    employee: clean(cell('employee')), fatherName: clean(cell('father')), esicNumber: clean(cell('esicNumber')), designation: clean(cell('designation')),
    days, rate, basic, reward, total, pf, esic, deduction, net,
  };
}

/** Read every payment slip from an .xlsx/.xls file given as a Uint8Array. */
export function parseWorkbook(bytes) {
  // Use the active (first) sheet; fall back to the first sheet that has FORM-XVII sections.
  const sheet = openSheets(bytes).find(candidate => formStarts(candidate).length);
  if (!sheet) throw new Error('This file does not contain the required "FORM-XVII" payment sections.');
  const slips = [];
  const starts = formStarts(sheet);
  for (const [index, start] of starts.entries()) {
    const end = starts[index + 1] ?? sheet.maxRow + 1;
    const headerRow = findHeaderRow(sheet, start, end);
    if (!headerRow) throw new Error(`Could not find the "Name of Employee" table header near Excel row ${start}.`);
    const header = Array.from({ length: headerRow - start }, (_, offset) => sheet.row(start + offset));
    const workOrder = headerValue(header, 'W. O. NO.') || headerValue(header, 'W.O. NO.') || headerValue(header, 'Work Order');
    if (!workOrder) throw new Error(`Missing Work Order Number near Excel row ${start}.`);
    const establishment = headerValue(header, 'Name of Establishment');
    const wagePeriod = headerValue(header, 'Wage Period');
    const columns = detectColumns(sheet, headerRow, end);
    for (let row = headerRow + 1; row < end; row++) {
      const cell = key => (columns[key] ? sheet.cell(row, columns[key]) : null);
      if (!isSerialNumber(sheet.cell(row, 1)) || !clean(cell('employee'))) continue;
      slips.push({ workOrder, establishment, wagePeriod, ...buildSlip(cell) });
    }
  }
  if (!slips.length) throw new Error('No employee payment records were found in the FORM-XVII sections.');
  return slips;
}
