import { StrictMode, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import bold from './fonts/LiberationSerif-Bold.ttf?url';
import regular from './fonts/LiberationSerif-Regular.ttf?url';
import rupeeBold from './fonts/DejaVuSerif-Bold.ttf?url';
import rupeeRegular from './fonts/DejaVuSerif.ttf?url';
import { parseWorkbook } from './parser.js';
import { buildWorkOrderPdf, buildZip, safeFilename } from './pdfs.js';
import './styles.css';

const MAX_UPLOAD_BYTES = 15 * 1024 * 1024;
const FONT_URLS = { regular, bold, rupeeRegular, rupeeBold };

async function loadFonts() {
  const entries = await Promise.all(Object.entries(FONT_URLS).map(async ([name, url]) => {
    const response = await fetch(url);
    if (!response.ok) throw new Error('Could not load the slip fonts. Check your connection and try again.');
    const bytes = new Uint8Array(await response.arrayBuffer());
    return [name, Array.from(bytes, byte => String.fromCharCode(byte)).join('')];
  }));
  return Object.fromEntries(entries);
}

const download = (blob, name) => { const url = URL.createObjectURL(blob); Object.assign(document.createElement('a'), { href: url, download: name }).click(); URL.revokeObjectURL(url); };

function App() {
  const input = useRef();
  const fonts = useRef();
  const [file, setFile] = useState();
  const [orders, setOrders] = useState();
  const [bonusOrders, setBonusOrders] = useState({});
  const [zip, setZip] = useState();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function inspect(next) {
    setError(''); setOrders(); setBonusOrders({}); setZip();
    if (!next) return;
    if (!/\.xls(x)?$/i.test(next.name)) return setError('Choose an Excel .xlsx or .xls file.');
    if (next.size > MAX_UPLOAD_BYTES) return setError('The Excel file is larger than 15 MB.');
    setFile(next); setBusy(true);
    try {
      const slips = parseWorkbook(new Uint8Array(await next.arrayBuffer()));
      const groups = Object.groupBy(slips, slip => slip.workOrder);
      setOrders(Object.keys(groups).sort().map(workOrder => ({ workOrder, slips: groups[workOrder] })));
    } catch (event) { setError(event.message); setFile(); } finally { setBusy(false); }
  }

  async function run(task) {
    setBusy(true); setError('');
    try { fonts.current ??= await loadFonts(); task(); } catch (event) { setError(event.message); } finally { setBusy(false); }
  }
  const generate = () => run(() => setZip(new Blob([buildZip(fonts.current, orders, bonusOrders)], { type: 'application/zip' })));
  const one = ({ workOrder, slips }) => run(() => download(
    new Blob([buildWorkOrderPdf(fonts.current, slips, bonusOrders[workOrder] ? 'Bonus' : 'Special Reward')], { type: 'application/pdf' }),
    `${safeFilename(workOrder)}.pdf`,
  ));

  return <main><section className="hero"><p className="eyebrow">DOCUMENT UTILITY</p><h1>Payment Slip Generator</h1><p>Upload your FORM-XVII Excel file. We group every employee by Work Order and create ready-to-download PDFs.</p></section><section className="card"><h2>1. Upload your Excel file</h2><input ref={input} className="sr" id="upload" type="file" accept=".xlsx,.xls" onChange={event => inspect(event.target.files?.[0])}/><label className="dropzone" htmlFor="upload" onDragOver={event => event.preventDefault()} onDrop={event => { event.preventDefault(); inspect(event.dataTransfer.files?.[0]); }}><strong>Drop your Excel file here</strong><span>or choose a .xlsx or .xls file from your computer</span><b>Choose Excel file</b></label>{busy && <p className="status" role="status">Processing your file...</p>}{error && <p className="error" role="alert">{error}</p>}{orders && <><div className="summary"><div><strong>{file.name}</strong><span>Excel file ready</span></div><div><strong>{orders.reduce((sum, order) => sum + order.slips.length, 0)}</strong><span>payment slips found</span></div><div><strong>{orders.length}</strong><span>Work Orders found</span></div></div><h2>2. Choose the wording per Work Order</h2><p className="hint">Tick a box only when Special Reward should be shown as Bonus on that Work Order’s payment slips.</p><div className="orders">{orders.map(order => <div className="order" key={order.workOrder}><label><input type="checkbox" checked={Boolean(bonusOrders[order.workOrder])} onChange={event => { setBonusOrders({ ...bonusOrders, [order.workOrder]: event.target.checked }); setZip(); }}/><span>{order.workOrder}<small>{order.slips.length} payment slips</small></span></label><button disabled={busy} onClick={() => one(order)}>Download PDF</button></div>)}</div><h2>3. Generate and download</h2><button className="primary" disabled={busy} onClick={generate}>Generate Payment Slips</button>{zip && <button className="primary download-zip" onClick={() => download(zip, 'payment_slips.zip')}>Download ZIP</button>}</>}</section><footer>Your file never leaves this computer. The slips are made in your browser.</footer></main>;
}

createRoot(document.getElementById('root')).render(<StrictMode><App /></StrictMode>);
