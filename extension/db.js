// Shared by the service worker and offscreen document. Audio never enters sync storage.
export async function database() {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open('lectureflow-media', 1);
    r.onupgradeneeded = () => r.result.createObjectStore('chunks');
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}
export async function put(key, value) {
  const db = await database();
  await new Promise((resolve, reject) => {
    const t = db.transaction('chunks', 'readwrite');
    t.objectStore('chunks').put(value, key); t.oncomplete = resolve; t.onerror = () => reject(t.error);
  }); db.close();
}
export async function chunks() {
  const db = await database();
  const values = await new Promise((resolve, reject) => {
    const r = db.transaction('chunks').objectStore('chunks').getAll();
    r.onsuccess = () => resolve(r.result); r.onerror = () => reject(r.error);
  }); db.close(); return values;
}
export async function clear() {
  const db = await database();
  await new Promise((resolve, reject) => {
    const t = db.transaction('chunks', 'readwrite'); t.objectStore('chunks').clear();
    t.oncomplete = resolve; t.onerror = () => reject(t.error);
  }); db.close();
}
