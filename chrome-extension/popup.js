const APP_URL = 'http://localhost:4200';
const BACKEND_URL = 'http://127.0.0.1:8000';
const BATCH_KEY = 'd4mBatchItems';

const sendBtn = document.getElementById('send-btn');
const addBatchBtn = document.getElementById('add-batch-btn');
const openAppBtn = document.getElementById('open-app-btn');
const statusRow = document.getElementById('status-row');
const spinnerEl = document.getElementById('spinner');
const statusTextEl = document.getElementById('status-text');
const pageTitleEl = document.getElementById('page-title');
const pageHostEl = document.getElementById('page-host');
const statusBadgeEl = document.getElementById('status-badge');

const clipSection = document.getElementById('clip-section');
const clipTitleEl = document.getElementById('clip-title');
const clipDlBtn = document.getElementById('clip-dl-btn');
const clipBatchBtn = document.getElementById('clip-batch-btn');

const batchSection = document.getElementById('batch-section');
const batchCountEl = document.getElementById('batch-count');
const batchListEl = document.getElementById('batch-list');
const batchClearBtn = document.getElementById('batch-clear-btn');
const batchDlBtn = document.getElementById('batch-dl-btn');

let activeUrl = '';
let activeTitle = '';
let clipUrl = '';
let clipTitle = '';
let batchItems = [];

function formatDuration(sec) {
  if (!sec || sec <= 0) return '';
  const h = Math.floor(sec / 3600);
  const m = Math.floor((sec % 3600) / 60);
  const s = Math.floor(sec % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function updateBatchButtons() {
  if (activeUrl && batchItems.some((i) => i.url === activeUrl)) {
    addBatchBtn.textContent = 'In Batch ✓';
    addBatchBtn.disabled = true;
  } else {
    addBatchBtn.textContent = '+ Batch';
    addBatchBtn.disabled = sendBtn.disabled;
  }
  if (clipUrl && batchItems.some((i) => i.url === clipUrl)) {
    clipBatchBtn.textContent = 'In Batch ✓';
    clipBatchBtn.disabled = true;
  } else {
    clipBatchBtn.textContent = '+ Batch';
    clipBatchBtn.disabled = false;
  }
}

function renderBatch() {
  const count = batchItems.length;
  chrome.action.setBadgeText({ text: count > 0 ? String(count) : '' });
  if (count > 0) {
    chrome.action.setBadgeBackgroundColor({ color: '#4576EB' });
  }
  updateBatchButtons();

  if (count === 0) {
    batchSection.hidden = true;
    batchListEl.innerHTML = '';
    return;
  }

  batchSection.hidden = false;
  batchCountEl.textContent = `Batch (${count})`;
  batchDlBtn.textContent = `Download Batch (${count})`;

  batchListEl.innerHTML = '';
  batchItems.forEach((item, idx) => {
    const row = document.createElement('div');
    row.className = 'batch-item';

    const title = document.createElement('span');
    title.className = 'batch-item-title';
    title.textContent = item.title || item.url;
    title.title = item.url;

    const rm = document.createElement('button');
    rm.className = 'remove-btn';
    rm.type = 'button';
    rm.textContent = '✕';
    rm.title = 'Remove from batch';
    rm.addEventListener('click', () => removeFromBatch(idx));

    row.appendChild(title);
    row.appendChild(rm);
    batchListEl.appendChild(row);
  });
}

function loadBatch() {
  chrome.storage.local.get({ [BATCH_KEY]: [] }, (res) => {
    batchItems = Array.isArray(res[BATCH_KEY]) ? res[BATCH_KEY] : [];
    renderBatch();
  });
}

function addToBatch(url, title) {
  if (!url || batchItems.some((i) => i.url === url)) return;
  batchItems = [...batchItems, { url, title: title || url }];
  chrome.storage.local.set({ [BATCH_KEY]: batchItems }, renderBatch);
}

function removeFromBatch(index) {
  batchItems = batchItems.filter((_, i) => i !== index);
  chrome.storage.local.set({ [BATCH_KEY]: batchItems }, renderBatch);
}

function setStatus(state, message) {
  statusBadgeEl.classList.remove('active', 'checking');
  statusRow.classList.remove('ready', 'error');

  if (state === 'checking') {
    statusBadgeEl.textContent = 'Fetching…';
    statusBadgeEl.classList.add('checking');
    spinnerEl.hidden = false;
    statusTextEl.textContent = 'Fetching video info…';
    sendBtn.disabled = true;
    addBatchBtn.disabled = true;
    openAppBtn.hidden = true;
  } else if (state === 'ready') {
    statusBadgeEl.textContent = 'Downloadable';
    statusBadgeEl.classList.add('active');
    spinnerEl.hidden = true;
    statusRow.classList.add('ready');
    statusTextEl.textContent = message || '✓ Ready — you can download this video.';
    sendBtn.disabled = false;
    openAppBtn.hidden = true;
    updateBatchButtons();
  } else {
    statusBadgeEl.textContent = 'Unavailable';
    spinnerEl.hidden = true;
    statusRow.classList.add('error');
    statusTextEl.textContent = message || "Can't download a video from this page.";
    sendBtn.disabled = true;
    addBatchBtn.disabled = true;
    openAppBtn.hidden = false;
  }
}

async function fetchVideoInfo(url) {
  if (!url || !/^https?:\/\//i.test(url)) return { ok: false, reason: 'Open a web page with a video to download.' };
  if (/youtube\.com\/live/i.test(url)) return { ok: false, reason: 'Live streams cannot be downloaded.' };

  const res = await fetch(`${BACKEND_URL}/api/fetch`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ urls: [url] }),
  });
  if (!res.ok) return { ok: false, reason: "Couldn't verify this video. Make sure the backend is running." };

  const data = await res.json();
  const item = data?.items?.[0];
  if (!item) return { ok: false, reason: "Can't find a downloadable video on this page." };
  if (item.durationSec == null) return { ok: false, reason: 'Live streams or unknown-duration videos cannot be downloaded.' };

  return { ok: true, item };
}

async function checkDownloadable(url) {
  setStatus('checking');
  try {
    const result = await fetchVideoInfo(url);
    if (!result.ok) {
      setStatus('unavailable', result.reason);
      return;
    }
    if (result.item.title) {
      activeTitle = result.item.title;
      pageTitleEl.textContent = activeTitle;
    }
    const dur = formatDuration(result.item.durationSec);
    setStatus('ready', dur ? `✓ Ready to download (${dur})` : '✓ Ready — you can download this video.');
  } catch {
    setStatus('unavailable', 'Down4More backend is not reachable on 127.0.0.1:8000.');
  }
}

function readClipboardFallback() {
  const ta = document.createElement('textarea');
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.focus();
  document.execCommand('paste');
  const text = ta.value;
  ta.remove();
  return text;
}

async function checkClipboard(currentTabUrl) {
  let text = '';
  try {
    text = (await navigator.clipboard.readText()).trim();
  } catch {
    try {
      text = readClipboardFallback().trim();
    } catch {
      return;
    }
  }
  if (!/^https?:\/\//i.test(text) || text === currentTabUrl) return;
  try {
    const result = await fetchVideoInfo(text);
    if (!result.ok) return;
    clipUrl = text;
    clipTitle = result.item.title || text;
    clipTitleEl.textContent = clipTitle;
    clipSection.hidden = false;
    updateBatchButtons();
  } catch {
    // Ignore backend errors for clipboard check
  }
}

loadBatch();

chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
  const tab = tabs[0];
  if (!tab?.url) {
    setStatus('unavailable');
    checkClipboard('');
    return;
  }

  activeUrl = tab.url;
  activeTitle = tab.title || 'Current page';
  pageTitleEl.textContent = activeTitle;
  try {
    pageHostEl.textContent = new URL(tab.url).hostname;
  } catch {
    pageHostEl.textContent = tab.url;
  }

  checkDownloadable(tab.url);
  checkClipboard(tab.url);
});

sendBtn.addEventListener('click', () => {
  if (!activeUrl || sendBtn.disabled) return;
  sendBtn.disabled = true;
  sendBtn.textContent = 'Opening Down4More…';
  chrome.tabs.create({ url: `${APP_URL}/?url=${encodeURIComponent(activeUrl)}` });
});

addBatchBtn.addEventListener('click', () => {
  addToBatch(activeUrl, activeTitle);
});

clipDlBtn.addEventListener('click', () => {
  if (!clipUrl) return;
  chrome.tabs.create({ url: `${APP_URL}/?url=${encodeURIComponent(clipUrl)}` });
});

clipBatchBtn.addEventListener('click', () => {
  addToBatch(clipUrl, clipTitle);
});

batchClearBtn.addEventListener('click', () => {
  batchItems = [];
  chrome.storage.local.set({ [BATCH_KEY]: [] }, renderBatch);
});

batchDlBtn.addEventListener('click', () => {
  if (batchItems.length === 0) return;
  const joined = batchItems.map((i) => encodeURIComponent(i.url)).join(',');
  batchItems = [];
  chrome.storage.local.set({ [BATCH_KEY]: [] }, renderBatch);
  chrome.tabs.create({ url: `${APP_URL}/?urls=${joined}` });
});

openAppBtn.addEventListener('click', () => {
  chrome.tabs.create({ url: APP_URL });
});
