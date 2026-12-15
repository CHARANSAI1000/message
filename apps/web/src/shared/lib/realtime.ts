/** WebSocket to the server: instant "sync" nudges and relayed (end-to-end encrypted) call signals. */

type Handler = (event: Record<string, unknown>) => void;

export class Realtime {
  private ws: WebSocket | null = null;
  private handlers = new Map<string, Set<Handler>>();
  private retry = 0;
  private timer: number | undefined;
  private pinger: number | undefined;
  private stableTimer: number | undefined;
  private closed = false;
  connected = false;

  constructor(private onStatus: (connected: boolean) => void = () => undefined) {
    this.connect();
  }

  private connect() {
    if (this.closed) return;
    const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/v1/ws`;
    const ws = new WebSocket(url);
    this.ws = ws;
    ws.onopen = () => {
      this.setConnected(true);
      this.handlers.get('open')?.forEach((h) => h({ type: 'open' }));  // re-subscribe after reconnects
      this.pinger = window.setInterval(() => this.send({ type: 'ping' }), 25000);
      window.clearTimeout(this.stableTimer);
      this.stableTimer = window.setTimeout(() => { this.retry = 0; }, 10000);
    };
    ws.onmessage = (e) => {
      try {
        const event = JSON.parse(String(e.data)) as Record<string, unknown>;
        this.handlers.get(String(event.type))?.forEach((h) => h(event));
      } catch { /* ignore malformed frames */ }
    };
    ws.onclose = (event) => {
      window.clearInterval(this.pinger);
      window.clearTimeout(this.stableTimer);
      this.setConnected(false);
      if (this.closed) return;
      console.warn(`[realtime] WebSocket closed (code ${event.code}${event.reason ? `: ${event.reason}` : ''}); retry ${this.retry + 1}`);
      const delay = Math.min(30000, 1000 * 2 ** this.retry++) * (0.75 + Math.random() / 2);
      this.timer = window.setTimeout(() => this.connect(), delay);
    };
    ws.onerror = () => console.warn('[realtime] WebSocket transport error; check the browser Network panel for the handshake response');
  }

  private setConnected(v: boolean) {
    this.connected = v;
    this.onStatus(v);
  }

  on(type: string, handler: Handler): () => void {
    if (!this.handlers.has(type)) this.handlers.set(type, new Set());
    this.handlers.get(type)!.add(handler);
    return () => this.handlers.get(type)?.delete(handler);
  }

  send(event: Record<string, unknown>): boolean {
    if (this.ws?.readyState !== WebSocket.OPEN) return false;
    this.ws.send(JSON.stringify(event));
    return true;
  }

  close() {
    this.closed = true;
    window.clearTimeout(this.timer);
    window.clearInterval(this.pinger);
    window.clearTimeout(this.stableTimer);
    this.ws?.close();
  }
}
