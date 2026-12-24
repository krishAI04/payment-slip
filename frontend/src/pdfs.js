import { zipSync } from 'fflate';
import { jsPDF } from 'jspdf';
import { currency, money } from './parser.js';

const COMPANY_ADDRESS = 'HIG-37, L-SECTOR AYODHYA NAGAR BHOPAL(M.P.) - 462041';
const CONTACT_PHONE = '9301130200';
const FOOTER = `This is a computer-generated document and does not require a signature. For any inquiries, please contact: ${CONTACT_PHONE}`;
const WORK_ORDER_LABEL = 'Work Order No.: ';

// All sizes are in points (1/72 inch), measured from the top left of an A4 page.
const PAGE_W = 595.28, PAGE_H = 841.89;
const SLIPS_PER_PAGE = 3;
const SLIP_GAP = 26.45; // the cut line runs through the middle
const PAGE_MARGIN = SLIP_GAP / 2; // top and bottom; half a gap, so the cut lines split the page into equal parts
const BODY_SIZE = 10.5, HEADING_SIZE = 11.5, NET_SIZE = 13;
const LINE_GAP = 11.5; // distance between wrapped lines
const CELL_GAP = 8; // empty space kept between neighbouring fields
const BOX_X = 20.5; // outer border to page edge
const FRAME_GAP = 3.6; // outer border to inner border
const TEXT_X = 35.7; // left column text
const RIGHT_EDGE = PAGE_W - TEXT_X;
const MIDDLE = PAGE_W / 2;
const COLUMN_X = MIDDLE + 10.8; // right column text
const VALUE_X = 99; // label start to value start, fields 1-6
const TITLE_SPACING = 0.12; // letter spacing of the company name, as a fraction of its size

// Liberation Serif has the same letter widths as Times New Roman but no rupee sign, which comes from DejaVu Serif.
const RUPEE = '₹';
const RUPEE_FONT = { regular: 'rupeeRegular', bold: 'rupeeBold' };
export const FONT_FILES = {
  regular: 'LiberationSerif-Regular.ttf', bold: 'LiberationSerif-Bold.ttf',
  rupeeRegular: 'DejaVuSerif.ttf', rupeeBold: 'DejaVuSerif-Bold.ttf',
};

/** fonts: the FONT_FILES keys mapped to the files' contents as binary strings. */
export function createDocument(fonts) {
  const doc = new jsPDF({ unit: 'pt', format: 'a4', compress: true });
  for (const [name, content] of Object.entries(fonts)) {
    doc.addFileToVFS(`${name}.ttf`, content);
    doc.addFont(`${name}.ttf`, name, 'normal');
  }
  return doc;
}

/** Replace characters the font cannot draw (e.g. Devanagari) with '?'. */
function pdfText(doc, value, font = 'regular') {
  const { metadata } = doc.setFont(font, 'normal').getFont();
  return Array.from(value, char => (char === RUPEE || metadata.characterToGlyph(char.codePointAt(0)) ? char : '?')).join('');
}

/** Split text so the rupee sign can use its own font. */
const runs = (text, font) => text.split(/(₹)/).filter(Boolean).map(part => [part, part === RUPEE ? RUPEE_FONT[font] : font]);
const runWidth = (doc, text, font, size) => doc.setFont(font, 'normal').setFontSize(size).getTextWidth(text);
const textWidth = (doc, text, font, size) => runs(text, font).reduce((sum, [part, partFont]) => sum + runWidth(doc, part, partFont, size), 0);

function drawText(doc, x, y, text, font, size) {
  for (const [part, partFont] of runs(text, font)) {
    const width = runWidth(doc, part, partFont, size); // also selects the font
    doc.text(part, x, y);
    x += width;
  }
}

const drawCentred = (doc, centre, y, text, font, size) => drawText(doc, centre - textWidth(doc, text, font, size) / 2, y, text, font, size);

/** Word-wrap text to width. A single word wider than the width (e.g. a long number) is split by character. */
function wrapText(doc, text, font, size, width) {
  const fits = part => textWidth(doc, part, font, size) <= width;
  const lines = [];
  let line = '';
  for (let word of text.split(' ')) {
    const candidate = line ? `${line} ${word}` : word;
    if (fits(candidate)) { line = candidate; continue; }
    if (line) lines.push(line);
    while (!fits(word)) {
      let cut = word.length;
      while (cut > 1 && !fits(word.slice(0, cut))) cut--;
      lines.push(word.slice(0, cut));
      word = word.slice(cut);
    }
    line = word;
  }
  lines.push(line);
  return lines;
}

/** Fields 1-6 in two columns. The right column gives way to a long name when it has room to spare. */
function infoRows(doc, left, right) {
  const printable = ([label, value]) => ({ label, value: pdfText(doc, value, 'bold') || '-' });
  const widest = cells => Math.max(...cells.map(cell => textWidth(doc, cell.value, 'bold', BODY_SIZE)));
  left = left.map(printable);
  right = right.map(printable);
  const leftValueX = TEXT_X + VALUE_X;
  const columnX = Math.max(COLUMN_X, Math.min(leftValueX + widest(left) + CELL_GAP, RIGHT_EDGE - VALUE_X - widest(right)));
  const field = (x, { label, value }, width) => ({
    x, label, valueX: x + VALUE_X, lines: wrapText(doc, value, 'bold', BODY_SIZE, width), labelFont: 'regular', valueFont: 'bold', size: BODY_SIZE,
  });
  return left.map((cell, index) => [
    field(TEXT_X, cell, columnX - CELL_GAP - leftValueX),
    // 0.01: columnX may be placed so the widest value fits exactly; don't let rounding wrap it.
    field(columnX, right[index], RIGHT_EDGE - columnX - VALUE_X + 0.01),
  ]);
}

/** One 'label ... value' cell on each side of the middle line, values aligned to the right. */
function tableRow(doc, left, right, font = 'regular', size = BODY_SIZE) {
  return [[TEXT_X, MIDDLE - 10.8, left], [COLUMN_X, RIGHT_EDGE, right]].map(([x, edge, [label, value]]) => ({
    x, label, valueX: edge, alignRight: true, labelFont: font, valueFont: font, size,
    lines: wrapText(doc, pdfText(doc, value, font) || '-', font, size, edge - x - textWidth(doc, label, font, size)),
  }));
}

const lineGap = field => LINE_GAP * field.size / BODY_SIZE;
const extraHeight = fields => Math.max(...fields.map(field => (field.lines.length - 1) * lineGap(field)));

function drawFields(doc, y, fields) {
  for (const field of fields) {
    drawText(doc, field.x, y, field.label, field.labelFont, field.size);
    field.lines.forEach((line, index) => {
      const x = field.valueX - (field.alignRight ? textWidth(doc, line, field.valueFont, field.size) : 0);
      drawText(doc, x, y + index * lineGap(field), line, field.valueFont, field.size);
    });
  }
}

const titleWidth = (doc, text, size) => textWidth(doc, text, 'bold', size) + size * TITLE_SPACING * (text.length - 1);

/** Work out every field (and how many lines it needs) before drawing, so the box can grow to fit. */
export function slipLayout(doc, slip, rewardLabel) {
  const contentW = RIGHT_EDGE - TEXT_X;
  // The workbook writes the name as "Techno - Creations"; the slip prints it without the dash.
  const title = pdfText(doc, slip.establishment, 'bold').toUpperCase().replaceAll(' - ', ' ') || 'TECHNO CREATIONS';
  let titleSize = 19;
  while (titleSize > 11 && titleWidth(doc, title, titleSize) > contentW) titleSize -= 0.5;
  // Wrapping measures without letter spacing, so leave room for it.
  const titleLines = titleWidth(doc, title, titleSize) <= contentW ? [title] : wrapText(doc, title, 'bold', titleSize, contentW * 0.8);
  const workOrderLines = wrapText(doc, pdfText(doc, slip.workOrder, 'bold'), 'bold', BODY_SIZE, contentW - textWidth(doc, WORK_ORDER_LABEL, 'regular', BODY_SIZE));

  const info = infoRows(doc,
    [['1. Name of Employee: ', slip.employee], ["2. Father's Name: ", slip.fatherName], ['3. ESIC No.: ', slip.esicNumber]],
    [['4. Designation: ', slip.designation], ['5. Days Worked: ', money(slip.days)], ['6. Rate Per Day: ', currency(slip.rate)]]);
  const amounts = [
    tableRow(doc, ['a. Basic Wages: ', currency(slip.basic)], ['a. PF: ', currency(slip.pf)]),
    tableRow(doc, [`b. ${rewardLabel}: `, currency(slip.reward)], ['b. ESIC: ', currency(slip.esic)]),
  ];
  const totals = tableRow(doc, ['c. Total: ', currency(slip.total)], ['c. Total: ', currency(slip.deduction)], 'bold');
  const net = tableRow(doc, ['9. Net Amount Paid: ', currency(slip.net)], ['10. Wage Period: ', slip.wagePeriod], 'bold', NET_SIZE);
  const extra = (titleLines.length - 1) * (titleSize + 2)
    + (workOrderLines.length - 1) * LINE_GAP
    + [...info, ...amounts, totals, net].reduce((sum, fields) => sum + extraHeight(fields), 0);
  return { titleLines, titleSize, workOrderLines, info, amounts, totals, net, extra };
}

/** Draw one wage slip inside the box [top, top + height]. */
function drawSlip(doc, layout, top, height) {
  const left = BOX_X + FRAME_GAP, right = PAGE_W - left;
  const rule = (y, thickness = 0.7) => doc.setLineWidth(thickness).line(left, y, right, y);
  const rowOfFields = (y, fields) => { drawFields(doc, y, fields); return y + extraHeight(fields); };

  doc.setLineWidth(1.9).rect(BOX_X, top, PAGE_W - 2 * BOX_X, height);
  doc.setLineWidth(0.7).rect(left, top + FRAME_GAP, right - left, height - 2 * FRAME_GAP);

  // Company, address, work order
  let y = top + 26;
  layout.titleLines.forEach((line, index) => {
    if (index) y += layout.titleSize + 2;
    const x = MIDDLE - titleWidth(doc, line, layout.titleSize) / 2; // also selects the font
    doc.text(line, x, y, { charSpace: layout.titleSize * TITLE_SPACING });
  });
  drawCentred(doc, MIDDLE, y += 15, COMPANY_ADDRESS, 'regular', 9.5);
  y += 14;
  const [first, ...others] = layout.workOrderLines;
  const labelW = textWidth(doc, WORK_ORDER_LABEL, 'regular', BODY_SIZE);
  const x = MIDDLE - (labelW + textWidth(doc, first, 'bold', BODY_SIZE)) / 2;
  drawText(doc, x, y, WORK_ORDER_LABEL, 'regular', BODY_SIZE);
  drawText(doc, x + labelW, y, first, 'bold', BODY_SIZE);
  for (const line of others) drawCentred(doc, MIDDLE, y += LINE_GAP, line, 'bold', BODY_SIZE);
  drawCentred(doc, MIDDLE, y += 16.5, '(Wage Slip)', 'bold', HEADING_SIZE);
  rule(y += 7);

  // Fields 1-6
  for (const fields of layout.info) y = rowOfFields(y + 15, fields);
  rule(y += 9);
  const tableTop = y;

  // 7. Pay | 8. Deductions
  y += 12.5;
  drawCentred(doc, (left + MIDDLE) / 2, y, '7. Pay', 'bold', HEADING_SIZE);
  drawCentred(doc, (MIDDLE + right) / 2, y, '8. Deductions', 'bold', HEADING_SIZE);
  rule(y += 5.5);
  for (const fields of layout.amounts) y = rowOfFields(y + 13.5, fields);
  rule(y += 6.5);
  y = rowOfFields(y + 12.5, layout.totals) + 5.5;
  rule(y, 1.4);

  // 9. Net amount | 10. Wage period
  y = rowOfFields(y + 17, layout.net) + 10;
  rule(y, 1.4);
  doc.setLineWidth(0.7).line(MIDDLE, tableTop, MIDDLE, y);

  drawCentred(doc, MIDDLE, (y + top + height - FRAME_GAP) / 2 + 2.8, FOOTER, 'regular', 9.3);
}

/** Dotted line across the whole page, showing where to tear. */
function drawCutLine(doc, y) {
  // Zero-length dashes with round ends print as dots.
  doc.setLineWidth(1.1).setLineCap('round').setLineDashPattern([0, 4], 0).line(0, y, PAGE_W, y);
  doc.setLineCap('butt').setLineDashPattern([], 0);
}

/** One PDF (as an ArrayBuffer) with every slip given. */
export function buildWorkOrderPdf(fonts, slips, rewardLabel = 'Special Reward') {
  const doc = createDocument(fonts);
  doc.setProperties({ title: `Payment slips - ${slips[0].workOrder}` });
  // Normal slips keep the usual 3-per-page size; a slip with wrapped lines is taller, and the
  // next slip moves to a new page when it would not fit.
  const baseHeight = (PAGE_H - 2 * PAGE_MARGIN - (SLIPS_PER_PAGE - 1) * SLIP_GAP) / SLIPS_PER_PAGE;
  let top = PAGE_MARGIN;
  slips.forEach((slip, index) => {
    const layout = slipLayout(doc, slip, rewardLabel);
    const height = baseHeight + layout.extra;
    if (index && top + height > PAGE_H - PAGE_MARGIN + 0.5) {
      doc.addPage();
      top = PAGE_MARGIN;
    }
    drawSlip(doc, layout, top, height);
    top += height + SLIP_GAP;
    const cutY = top - SLIP_GAP / 2;
    if (cutY < PAGE_H - 1) drawCutLine(doc, cutY); // the last slip of a full page ends at the paper's edge
  });
  return doc.output('arraybuffer');
}

export const safeFilename = value => value.replace(/[<>:"/\\|?*]+/g, '-').replace(/^[ .-]+|[ .-]+$/g, '') || 'work-order';

/** ZIP with one PDF per Work Order. orders: [{ workOrder, slips }]; bonusOrders: { [workOrder]: true }. */
export function buildZip(fonts, orders, bonusOrders) {
  const files = {};
  for (const { workOrder, slips } of orders) {
    const base = safeFilename(workOrder);
    let name = base;
    // "A/1" and "A-1" give the same file name; number the second one instead of overwriting the first.
    for (let copy = 2; `${name}.pdf` in files; copy++) name = `${base} (${copy})`;
    files[`${name}.pdf`] = new Uint8Array(buildWorkOrderPdf(fonts, slips, bonusOrders[workOrder] ? 'Bonus' : 'Special Reward'));
  }
  return zipSync(files);
}
