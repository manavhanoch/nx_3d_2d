// Recovery after a refresh, a closed tab or a crash. In this browser only:
//   settings per STEP file (content hash): tolerance mode, view, datum, engraving, title block, custom dimensions, part
//   the last session: which file and part were open and whether a sheet was on show
//   the last STEP file itself, in IndexedDB, so it can be sent to the server again (after a refresh or a server restart)
// Sheet edits are kept by layout.js.
// shortcut: one STEP file kept (the last one); keep several if people switch between files often.

const SETTINGS = 'drawing-studio:settings:';
const LAST = 'drawing-studio:last-session';

const read = (k) => {
  try {
    return JSON.parse(localStorage.getItem(k));
  } catch {
    return null;
  }
};
const write = (k, v) => {
  try {
    localStorage.setItem(k, JSON.stringify(v));
  } catch {
    // storage full or blocked: work goes on, it just is not kept
  }
};

export const loadSettings = (hash) => read(SETTINGS + hash);
// Grid & snap preferences: one set for every sheet.
export const loadGrid = () => read('drawing-studio:grid');
export const saveGrid = (g) => write('drawing-studio:grid', g);
export const loadSymbols = () => read('drawing-studio:symbols'); // the Add symbol bar as customized (symbols.js)
export const saveSymbols = (v) => write('drawing-studio:symbols', v);
export const saveSettings = (hash, s) => hash && write(SETTINGS + hash, s);
export const loadLast = () => read(LAST);
export const saveLast = (s) => write(LAST, s);
export function clearLast() {
  try {
    localStorage.removeItem(LAST);
  } catch {
    // nothing to clear
  }
}

function db() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open('drawing-studio', 1);
    req.onupgradeneeded = () => req.result.createObjectStore('files');
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function run(mode, fn) {
  const d = await db();
  try {
    return await new Promise((resolve, reject) => {
      const tx = d.transaction('files', mode);
      const req = fn(tx.objectStore('files'));
      tx.oncomplete = () => resolve(req?.result);
      tx.onerror = tx.onabort = () => reject(tx.error);
    });
  } finally {
    d.close();
  }
}

/** Keep the STEP file (only the last one). False when the browser refuses (private mode, quota). */
export async function keepFile(hash, file) {
  try {
    await run('readwrite', (s) => {
      s.clear();
      return s.put({ name: file.name, type: file.type, blob: file }, hash);
    });
    return true;
  } catch {
    return false;
  }
}

/** The kept STEP file for this hash as a File, or null. */
export async function keptFile(hash) {
  try {
    const v = await run('readonly', (s) => s.get(hash));
    return v ? new File([v.blob], v.name, { type: v.type }) : null;
  } catch {
    return null;
  }
}

export async function forgetFile() {
  try {
    await run('readwrite', (s) => s.clear());
  } catch {
    // nothing kept
  }
}
