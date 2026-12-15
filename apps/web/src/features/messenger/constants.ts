export const DISAPPEARING_TIMERS: { label: string; value: number | null }[] = [
  { label: 'Off', value: null },
  { label: '5 min', value: 300 },
  { label: '1 hour', value: 3600 },
  { label: '1 day', value: 86400 },
  { label: '1 week', value: 604800 },
];

// Realtime WebSocket nudges are the normal path. Keep HTTP polling as a slower fallback so a
// disconnected socket does not generate a request every three seconds on every open client.
export const POLL_VISIBLE_MS = 15000;
export const POLL_HIDDEN_MS = 60000;
export const MAX_MESSAGE_CHARS = 4000;
