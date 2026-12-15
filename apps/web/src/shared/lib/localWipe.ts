/**
 * Remote erase (Find My Device): delete everything this app stored on the device —
 * the end-to-end encryption keys (IndexedDB), preferences, caches and the push service worker.
 * The server already revoked this device's session; this removes what's left locally.
 */

const KNOWN_DATABASES = ['secure-messenger'];
let erasing = false;

export const ERASED_MARK = '#erased';

function deleteDatabase(name: string): Promise<void> {
  return new Promise((resolve) => {
    try {
      const req = indexedDB.deleteDatabase(name);
      req.onsuccess = req.onerror = req.onblocked = () => resolve();
    } catch { resolve(); }
  });
}

export async function eraseLocalData(): Promise<void> {
  const names = new Set(KNOWN_DATABASES);
  try {
    for (const db of (await indexedDB.databases?.()) ?? []) if (db.name) names.add(db.name);
  } catch { /* databases() is unsupported in some browsers; the known names are still deleted */ }
  await Promise.all([...names].map(deleteDatabase));
  try { localStorage.clear(); } catch { /* storage blocked */ }
  try { sessionStorage.clear(); } catch { /* storage blocked */ }
  try {
    for (const key of await caches.keys()) await caches.delete(key);
  } catch { /* Cache API unavailable */ }
  try {
    for (const reg of (await navigator.serviceWorker?.getRegistrations()) ?? []) {
      const sub = await reg.pushManager?.getSubscription().catch(() => null);
      await sub?.unsubscribe().catch(() => undefined);
      await reg.unregister();
    }
  } catch { /* no service workers */ }
}

/** Called once when the server says this device was erased by its owner. */
export async function handleRemoteErase(): Promise<void> {
  if (erasing) return;
  erasing = true;
  await eraseLocalData();
  // A hash-only change doesn't reload; reload explicitly so nothing from memory survives.
  location.replace('/' + ERASED_MARK);
  location.reload();
}
