// Amounts are in cents.
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { inflateSync } from 'node:zlib';
import { strFromU8, unzipSync } from 'fflate';
import { utils, write } from 'xlsx';
import { currency, money, optionalNumber, parseWorkbook } from '../src/parser.js';
import { buildWorkOrderPdf, buildZip, createDocument, FONT_FILES, slipLayout } from '../src/pdfs.js';

const fonts = Object.fromEntries(Object.entries(FONT_FILES).map(([name, file]) => [name, readFileSync(new URL(`../src/fonts/${file}`, import.meta.url), 'latin1')]));

const blanks = count => Array(count).fill(null);
const NEW_HEADER = [
  ['S.No', 'Name of Employee', "Father's Name", 'ESIC No.', 'Designation', 'No. of days worked', 'Daily rate (₹)', 'Amount of wage earned', null, null, 'Deduction (₹)', null, null, 'Net Amt.Paid (₹)'],
  [...blanks(7), 'Basic Wages (₹)', 'Special Reward (₹)', 'Total (₹)'],
  [...blanks(10), 'PF 12% on Cl. 8', 'ESIC .75% on Cl. 8', 'Total (₹)'], [], [], [],
];
const OLD_HEADER = [
  ['S.No', 'Name of Employee', 'Designation', 'No. of days worked', 'Daily rate ', 'Amount of wage earned', null, null, 'Deduction ', null, null, 'Net Amt.Paid'],
  [...blanks(5), 'Basic Wages', 'Special Reward', 'Total'],
  [...blanks(10), 'Total'],
  [...blanks(8), 'PF 12%', 'ESIC .75%'],
  [...blanks(8), 'ON Basic wages or', 'ON Basic wages '], [],
];

function workbook(headerRows, dataRows, { workOrder = 'HR/FNX/2627/0472', period = 'Wage Period: Nov-2026', bookType = 'xlsx' } = {}) {
  const sheet = utils.aoa_to_sheet([
    ['FORM-XVII'],
    ['Name of Establishment :- Techno - Creations'],
    [...blanks(10), 'BHEL Bhopal'],
    ['Nature & Location of work:- ', null, null, null, 'MAINT. WORK FNX', null, null, null, period],
    [workOrder ? `W. O. NO. :- ${workOrder}` : null],
    ...headerRows,
    headerRows[0].map((_, index) => `Cl. ${index + 1}`),
    ...dataRows,
    ['TOTAL'],
  ]);
  const book = utils.book_new();
  utils.book_append_sheet(book, sheet);
  return new Uint8Array(write(book, { type: 'array', bookType }));
}
const newFormat = (rows, options) => workbook(NEW_HEADER, rows, options);
const amounts = (slip, ...keys) => keys.map(key => slip[key]);
const isPdf = content => Buffer.from(content).subarray(0, 4).toString() === '%PDF';
const pageCount = content => Buffer.from(content).toString('latin1').match(/\/Type \/Page[^s]/g).length;

test('pdf amounts round to whole rupees', () => {
  assert.equal(currency(132649), '₹ 1,326');
  assert.equal(currency(132650), '₹ 1,327');
});

test('numbers are read exactly', () => {
  assert.deepEqual(['1.005', '-1.005', 70.56, 1124.5500000000002, '1,000', 'Rs. 50', 1e-7, 'abc', true].map(optionalNumber), [101, -101, 7056, 112455, 100000, 5000, 0, null, null]);
  assert.deepEqual([3150, 100, 123456789].map(money), ['31.5', '1', '1,234,567.89']);
});

test('new format reads father name and ESIC number', () => {
  const [slip] = parseWorkbook(newFormat([[1, 'Radhesyam Verma', 'Lal Ji Ram Verma', '1812495008', 'SW', 1, 588, 588, 0, 588, 70.56, 4.41, 74.97, 513.03, 'N']]));
  assert.deepEqual(amounts(slip, 'employee', 'fatherName', 'esicNumber'), ['Radhesyam Verma', 'Lal Ji Ram Verma', '1812495008']);
  assert.deepEqual(amounts(slip, 'days', 'rate', 'basic', 'total'), [100, 58800, 58800, 58800]);
  assert.deepEqual(amounts(slip, 'pf', 'esic', 'deduction', 'net'), [7056, 441, 7497, 51303]);
  assert.deepEqual(amounts(slip, 'workOrder', 'wagePeriod'), ['HR/FNX/2627/0472', 'Nov-2026']);
});

test('numeric ESIC number has no decimal point', () => {
  const [slip] = parseWorkbook(newFormat([[1, 'A', 'B', 8102142001.0, 'USW', 1, 484, 484, 0, 484, 58.08, 3.63, 61.71, 422.29]]));
  assert.equal(slip.esicNumber, '8102142001');
});

test('old format still works, as .xlsx and .xls', () => {
  for (const bookType of ['xlsx', 'biff8']) {
    const [slip] = parseWorkbook(workbook(OLD_HEADER, [[7, 'DINESH KUSHWAHA', 'SW', 15, 588, 8820, 0, 8820, 1058.4, 66.15, 1124.5500000000002, 7695.45, 'N']], { bookType }));
    assert.deepEqual(amounts(slip, 'employee', 'fatherName', 'esicNumber'), ['DINESH KUSHWAHA', '', '']);
    assert.deepEqual(amounts(slip, 'basic', 'pf', 'esic', 'deduction', 'net'), [882000, 105840, 6615, 112455, 769545]);
  }
});

test('blank, NaN and error cells do not break', () => {
  const slips = parseWorkbook(newFormat([
    [1, 'Blank Amounts', null, null, 'SW', 2, 500, null, null, null, null, null, null, null],
    [2, 'Nan Amounts', 'nan', 'NaN', 'SW', 2, 500, 1000, 'nan', null, '#N/A', { t: 'e', v: 0x0f }, '-', 'N/A'],
    [3, 'Zero Days', '', '', '', 0, 0, 0, 0, 0, 0, 0, 0, 0],
    [4, 'Text Garbage', 'X', 'Y', 'SW', 'abc', 'xyz', '1,000', 'Rs. 50', null, 120, 7.5, null, null],
  ]));
  const [blank, nan, zero, garbage] = slips;
  assert.deepEqual(amounts(blank, 'basic', 'total', 'deduction', 'net'), [100000, 100000, 0, 100000]);
  assert.deepEqual(amounts(nan, 'fatherName', 'esicNumber'), ['', '']);
  assert.deepEqual(amounts(nan, 'reward', 'total', 'pf', 'esic', 'deduction', 'net'), [0, 100000, 0, 0, 0, 100000]);
  assert.equal(zero.net, 0);
  assert.deepEqual(amounts(garbage, 'days', 'basic', 'reward', 'total', 'deduction', 'net'), [0, 100000, 5000, 105000, 12750, 92250]);
  assert.ok(isPdf(buildWorkOrderPdf(fonts, slips)));
});

test('negative zero is normalised', () => {
  const [slip] = parseWorkbook(newFormat([[1, 'A', 'B', 'C', 'SW', 1, 1, 1, 0, 1, 0, 0, 0, -0.0000001]]));
  assert.equal(currency(slip.net), '₹ 0');
});

test('long values and unicode render', () => {
  const longName = 'Shivansh Singh Bhadoria Kumar Prasad Vishwakarma Chaturvedi '.repeat(3);
  const slips = parseWorkbook(newFormat([
    [1, longName, longName, '81021420018102142001', 'Senior Supervisor Electrical Maintenance', 31.5, 9999999.99, 99999999999, 99999999999, 199999999998, 99999999, 99999999, 199999999, 99999999999.99],
    [2, 'रमेश कुमार', 'सुरेश', '1', 'SW', 1, 1, 1, 0, 1, 0, 0, 0, 1],
  ]));
  assert.ok(isPdf(buildWorkOrderPdf(fonts, slips, 'Bonus')));
  const { info } = slipLayout(createDocument(fonts), slips[1], 'Bonus');
  assert.match(info[0][0].lines[0], /^\?+ \?+$/);
});

test('long values are wrapped, never cut', () => {
  const longName = 'Shivansh Singh Bhadoria Kumar Prasad Vishwakarma Chaturvedi Shrivastava';
  const longEsic = '81021420018102142001';
  const [slip] = parseWorkbook(newFormat([[1, longName, `${longName} Senior`, longEsic, 'Senior Supervisor Electrical Maintenance', 31.5, 9999999.99, 99999999999, 99999999999, 199999999998, 99999999, 99999999, 199999999, 99999999999.99]]));
  const { info, amounts: pay, totals, extra } = slipLayout(createDocument(fonts), slip, 'Bonus');
  const fields = [...info, ...pay, totals].flat();
  const values = Object.fromEntries(fields.map(field => [field.label, field.lines]));
  assert.ok(fields.every(field => field.size === 10.5));
  assert.equal(values['1. Name of Employee: '].join(' '), longName);
  assert.equal(values["2. Father's Name: "].join(' '), `${longName} Senior`);
  assert.equal(values['3. ESIC No.: '].join(''), longEsic);
  assert.equal(values['4. Designation: '].join(' '), 'Senior Supervisor Electrical Maintenance');
  assert.ok(extra > 0);
  assert.ok(!Object.values(values).flat().some(line => line.includes('...')));
});

const plainRow = number => [number, `Employee ${number}`, 'Father', '1812495008', 'SW', 1, 588, 588, 0, 588, 70.56, 4.41, 74.97, 513.03];

test('normal slips stay three per page', () => {
  assert.equal(pageCount(buildWorkOrderPdf(fonts, parseWorkbook(newFormat([1, 2, 3, 4, 5, 6].map(plainRow))))), 2);
});

test('dotted cut lines split the page into three equal parts', () => {
  const cutLines = count => {
    const pdf = Buffer.from(buildWorkOrderPdf(fonts, parseWorkbook(newFormat(Array.from({ length: count }, (_, i) => plainRow(i + 1))))));
    const start = pdf.indexOf('stream\n', pdf.indexOf('/Type /Page')) + 7; // first page's drawing
    const drawing = inflateSync(pdf.subarray(start)).toString('latin1');
    return [...drawing.matchAll(/\[0\.? 4\.?\] 0\.? d\s+0\.? ([\d.]+) m/g)].map(match => Math.round(Number(match[1])));
  };
  assert.deepEqual(cutLines(3), [561, 281]); // 841.89 pt page, measured from the bottom
  assert.deepEqual(cutLines(1), [561]);
});

test('slip shows company, work order and net amount', () => {
  const layout = slipLayout(createDocument(fonts), parseWorkbook(newFormat([plainRow(1)]))[0], 'Bonus');
  assert.deepEqual([layout.titleLines, layout.workOrderLines], [['TECHNO CREATIONS'], ['HR/FNX/2627/0472']]);
  assert.deepEqual(layout.net.map(field => field.lines), [['₹ 513'], ['Nov-2026']]);
  assert.equal(layout.extra, 0);
});

test('a wage period stored as an Excel date is shown as month and year', () => {
  const date = { t: 'n', v: 46327, z: 'mmm-yy' };
  const sheetRows = [['FORM-XVII'], ['W. O. NO. :- 1', null, 'Wage Period:', date], ...NEW_HEADER, plainRow(1)];
  const book = utils.book_new();
  utils.book_append_sheet(book, utils.aoa_to_sheet(sheetRows));
  assert.equal(parseWorkbook(new Uint8Array(write(book, { type: 'array' })))[0].wagePeriod, 'Nov-2026');
});

test('missing work order is reported', () => {
  assert.throws(() => parseWorkbook(newFormat([[1, 'A', 'B', 'C', 'SW', 1, 1, 1, 0, 1, 0, 0, 0, 1]], { workOrder: null })), /Missing Work Order Number/);
});

test('a file that is not a workbook is reported', () => {
  assert.throws(() => parseWorkbook(new TextEncoder().encode('not an excel file')), /could not read this Excel file/);
});

test('ZIP has one PDF per work order, even when file names clash', () => {
  const slips = parseWorkbook(newFormat([plainRow(1)]));
  const zip = unzipSync(buildZip(fonts, ['A/1', 'A-1'].map(workOrder => ({ workOrder, slips })), { 'A/1': true }));
  assert.deepEqual(Object.keys(zip), ['A-1.pdf', 'A-1 (2).pdf']);
  assert.ok(Object.values(zip).every(pdf => strFromU8(pdf.subarray(0, 4)) === '%PDF'));
});

test('the supplied sample workbook is read in full', t => {
  const sample = join(homedir(), 'Downloads', 'FNX All Machines 0472.xlsx');
  if (!existsSync(sample)) return t.skip('The supplied sample workbook is unavailable.');
  const slips = parseWorkbook(new Uint8Array(readFileSync(sample)));
  assert.equal(slips.length, 84);
  assert.equal(slips[0].fatherName, 'Lal Ji Ram Verma');
  assert.deepEqual([...new Set(slips.map(slip => slip.workOrder))], ['HR/FNX/2627/0472']);
  assert.ok(isPdf(buildWorkOrderPdf(fonts, slips)));
});
