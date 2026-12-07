async function db() {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open('lectureflow-export', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('files');
    r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
  });
}
export async function saveExport(blob) {
  const d = await db(); await new Promise((resolve, reject) => {
    const t = d.transaction('files', 'readwrite'); t.objectStore('files').put(blob, 'current');
    t.oncomplete = resolve; t.onerror = () => reject(t.error);
  }); d.close();
}
export async function readExport() {
  const d = await db(); const result = await new Promise((resolve, reject) => {
    const r = d.transaction('files').objectStore('files').get('current');
    r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
  }); d.close(); return result;
}
