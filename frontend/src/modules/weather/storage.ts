/** localStorage helpers: every key is namespaced `wx:` and no access may throw (private mode, quota, SSR/tests). */
const PREFIX = 'wx:';

export function readJson<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(PREFIX + key);
    return raw == null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}

export function writeJson(key: string, value: unknown): void {
  try { localStorage.setItem(PREFIX + key, JSON.stringify(value)); } catch { /* storage unavailable */ }
}

export function readString(key: string): string | null {
  try { return localStorage.getItem(PREFIX + key); } catch { return null; }
}

export function writeString(key: string, value: string): void {
  try { localStorage.setItem(PREFIX + key, value); } catch { /* storage unavailable */ }
}
