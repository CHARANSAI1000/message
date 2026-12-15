/**
 * Find My Device — the part that runs on EVERY signed-in device while the app is open.
 *
 * - Checks in (heartbeat) every minute while visible, and at once when the owner sends a command
 *   (WebSocket "device_command" nudge), so commands run within a second or two.
 * - Reports its location every 5 minutes while open (only if the owner turned Find My Device on here).
 * - Runs commands: locate, ring / stop ring, lost mode. Erase is handled by the API client
 *   (401 "device_wiped" → localWipe).
 * - In the installed Android app, Firebase wakes native code for locate/ring even when the app is
 *   closed; while it is open we leave locate/ring to native too, so nothing runs twice.
 */

import { ApiError } from '../../../shared/api/client';
import { devicesApi, type PendingCommand, type SelfIn, type SelfState } from '../api';
import { describeAgent } from '../../../shared/lib/format';
import { findMyDeviceAvailable, getFmdDeviceInfo } from './findMyDeviceNative';
import { isNative, nativePushToken, onNativePushToken, platform } from '../../../shared/lib/native';
import type { Realtime } from '../../../shared/lib/realtime';
import { startFindAlarm, stopFindAlarm } from '../../../shared/lib/sounds';

const SETUP_KEY = 'fmd:setup';
const INSTALL_KEY = 'fmd:install';
const HEARTBEAT_MS = 60_000;
const REPORT_MS = 5 * 60_000;

export type AgentState = {
  status: 'off' | 'not_setup' | 'active' | 'error';
  deviceId: string | null;
  findEnabled: boolean;
  lost: { message: string; contact: string } | null;
  ringing: boolean;
  error: string;
};

type Setup = { name: string; findEnabled: boolean };

function readSetup(): Setup | null {
  try {
    const raw = JSON.parse(localStorage.getItem(SETUP_KEY) || 'null') as Setup | null;
    return raw && typeof raw.name === 'string' ? raw : null;
  } catch { return null; }
}

function writeSetup(setup: Setup | null) {
  try {
    if (setup) localStorage.setItem(SETUP_KEY, JSON.stringify(setup)); else localStorage.removeItem(SETUP_KEY);
  } catch { /* storage blocked: setup is asked again next time */ }
}

/** Random per-install id; the server keeps only its hash. Never shown or sent anywhere else. */
function installId(): string {
  try {
    const existing = localStorage.getItem(INSTALL_KEY);
    if (existing && /^[A-Za-z0-9_-]{16,64}$/.test(existing)) return existing;
  } catch { /* fall through */ }
  const bytes = crypto.getRandomValues(new Uint8Array(24));
  const id = btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  try { localStorage.setItem(INSTALL_KEY, id); } catch { /* ephemeral */ }
  return id;
}

export function defaultDeviceName(): string {
  return describeAgent(navigator.userAgent).name;
}

type BatteryManagerLike = { level: number; charging: boolean };

async function battery(): Promise<{ pct: number | null; charging: boolean | null }> {
  try {
    const nav = navigator as Navigator & { getBattery?: () => Promise<BatteryManagerLike> };
    const b = await nav.getBattery?.();
    if (b) return { pct: Math.round(b.level * 100), charging: b.charging };
  } catch { /* unsupported */ }
  return { pct: null, charging: null };
}

/** Tell people exactly where to allow location (the browser stops asking after one "Don't allow"). */
function locationHelp(): string {
  const ua = navigator.userAgent;
  const mac = /Macintosh/.test(ua) && !/Mobile/.test(ua);
  const safari = /Safari\//.test(ua) && !/Chrome\/|Edg\//.test(ua);
  if (/iPhone|iPad/.test(ua)) return 'Location is blocked. Turn it on in Settings → Privacy & Security → Location Services (and for this browser), then try again.';
  if (/Android/.test(ua)) return 'Location is blocked. Allow it for this site (tap the icon next to the address), and check that phone location is on, then try again.';
  if (mac && safari) return 'Location is blocked. Allow it in Safari → Settings for this website → Location, and in System Settings → Privacy & Security → Location Services → Safari. Then reload and try again.';
  if (mac) return 'Location is blocked. Allow it for this site (icon next to the address) and in System Settings → Privacy & Security → Location Services for your browser. Then reload and try again.';
  return 'Location is blocked. Allow it for this site (icon next to the address) and in your system\'s location settings, then reload and try again.';
}

export function currentPosition(highAccuracy: boolean, timeoutMs = 20_000): Promise<GeolocationPosition> {
  return new Promise((resolve, reject) => {
    if (!('geolocation' in navigator)) { reject(new Error('Location is not available on this device')); return; }
    navigator.geolocation.getCurrentPosition(resolve, (err) => {
      reject(new Error(err.code === err.PERMISSION_DENIED ? locationHelp()
        : err.code === err.TIMEOUT ? 'Finding your location took too long. Check that Wi-Fi or GPS is on, then try again.'
        : 'Your location is unavailable right now. Check that Location Services and Wi-Fi are on, then try again.'));
    }, { enableHighAccuracy: highAccuracy, timeout: timeoutMs, maximumAge: highAccuracy ? 0 : 60_000 });
  });
}

export class DeviceAgent {
  state: AgentState = { status: 'off', deviceId: null, findEnabled: false, lost: null, ringing: false, error: '' };
  private listeners = new Set<(s: AgentState) => void>();
  private timers: number[] = [];
  private unsubs: (() => void)[] = [];
  private lastReport = 0;
  private busy = false;
  private disposed = false;
  private handled = new Set<string>();

  constructor(private rt: Realtime | null) {}

  // ------------------------------------------------------------ lifecycle
  async start(): Promise<void> {
    const setup = readSetup();
    if (!setup) {
      this.set({ status: 'not_setup' });
    } else {
      try {
        await this.register(setup);
      } catch (e) {
        this.set({ status: 'error', error: e instanceof Error ? e.message : 'Find My Device is unavailable' });
      }
    }
    if (this.disposed) return;
    this.timers.push(window.setInterval(() => void this.tick(), HEARTBEAT_MS));
    const onVisible = () => { if (!document.hidden) void this.tick(); };
    document.addEventListener('visibilitychange', onVisible);
    this.unsubs.push(() => document.removeEventListener('visibilitychange', onVisible));
    if (this.rt) {
      this.unsubs.push(this.rt.on('device_command', (e) => {
        if (e.device_id === this.state.deviceId) void this.tick(true);
      }));
      this.unsubs.push(this.rt.on('open', () => void this.tick(true)));
    }
    // Late native token (push registration finishes after start): send it so the app can be woken.
    this.unsubs.push(onNativePushToken(() => { const s = readSetup(); if (s) void this.register(s).catch(() => undefined); }));
  }

  dispose() {
    this.disposed = true;
    this.timers.forEach((t) => window.clearInterval(t));
    this.unsubs.forEach((u) => u());
    stopFindAlarm();
  }

  on(listener: (s: AgentState) => void): () => void {
    this.listeners.add(listener);
    listener(this.state);
    return () => { this.listeners.delete(listener); };
  }

  // ------------------------------------------------------------ owner actions on this device
  /** Turn Find My Device on for this device (asks for location permission first). */
  async enable(name: string): Promise<void> {
    await currentPosition(false, 15_000); // triggers the permission prompt; throws if refused
    const setup = { name: name.trim().slice(0, 60) || defaultDeviceName(), findEnabled: true };
    writeSetup(setup);
    await this.register(setup);
    await this.report(null, true);
  }

  async setFindEnabled(enabled: boolean): Promise<void> {
    const setup = readSetup() ?? { name: defaultDeviceName(), findEnabled: enabled };
    if (enabled) await currentPosition(false, 15_000);
    const state = await devicesApi.setFind(enabled);
    writeSetup({ ...setup, findEnabled: enabled });
    this.apply(state);
    if (enabled) await this.report(null, true);
  }

  async unlock(password: string): Promise<void> {
    this.apply(await devicesApi.unlock(password));
  }

  stopRinging() {
    stopFindAlarm();
    this.set({ ringing: false });
  }

  // ------------------------------------------------------------ internals
  private async register(setup: Setup): Promise<void> {
    const info = isNative() ? await getFmdDeviceInfo().catch(() => null) : null;
    const body: SelfIn = {
      install_id: installId(),
      name: setup.name,
      platform: isNative() ? (platform() === 'ios' ? 'ios' : 'android') : 'web',
      model: info ? `${info.manufacturer} ${info.model}`.trim().slice(0, 80) : describeAgent(navigator.userAgent).name,
      app_version: info?.appVersion?.slice(0, 40) ?? '',
      fcm_token: nativePushToken(),
      find_enabled: setup.findEnabled,
    };
    this.apply(await devicesApi.registerSelf(body));
    void this.maybeReport();
  }

  private async tick(urgent = false): Promise<void> {
    if (this.disposed || this.state.status === 'not_setup' || this.state.status === 'off') return;
    if (!urgent && document.hidden) return;
    try {
      const b = await battery();
      this.apply(await devicesApi.heartbeat(b.pct, b.charging));
      void this.maybeReport();
    } catch (e) {
      if (e instanceof ApiError && e.code === 'device_not_registered') {
        const setup = readSetup();
        if (setup) await this.register(setup).catch(() => undefined); // signed in again: relink
      }
    }
  }

  private apply(s: SelfState) {
    this.set({
      status: 'active', deviceId: s.device_id, findEnabled: s.find_enabled, error: '',
      lost: s.lost_mode ? { message: s.lost_message, contact: s.lost_contact } : null,
    });
    for (const command of s.commands) void this.run(command);
  }

  private async maybeReport() {
    if (!this.state.findEnabled || document.hidden || Date.now() - this.lastReport < REPORT_MS) return;
    await this.report(null, false).catch(() => undefined);
  }

  private async report(commandId: string | null, highAccuracy: boolean): Promise<void> {
    if (this.busy && !commandId) return;
    this.busy = true;
    try {
      const pos = await currentPosition(highAccuracy);
      const b = await battery();
      await devicesApi.reportLocation({
        latitude: pos.coords.latitude, longitude: pos.coords.longitude,
        accuracy_m: Math.max(1, Math.min(100_000, pos.coords.accuracy || 1000)),
        altitude_m: pos.coords.altitude, speed_mps: pos.coords.speed, heading_deg: pos.coords.heading != null && pos.coords.heading < 360 ? pos.coords.heading : null,
        battery_pct: b.pct, charging: b.charging, source: 'browser',
        recorded_at: new Date(pos.timestamp || Date.now()).toISOString(), command_id: commandId,
      });
      this.lastReport = Date.now();
    } finally {
      this.busy = false;
    }
  }

  /** In the installed app with a push token, native code already handles locate/ring (also when closed). */
  private nativeHandles(kind: PendingCommand['kind']): boolean {
    return (kind === 'locate' || kind === 'ring' || kind === 'stop_ring') && findMyDeviceAvailable() && !!nativePushToken();
  }

  private async run(command: PendingCommand): Promise<void> {
    if (this.handled.has(command.id)) return;
    this.handled.add(command.id);
    if (this.nativeHandles(command.kind)) return;
    try {
      switch (command.kind) {
        case 'locate':
          await this.report(command.id, true);
          return; // the location upload completes the command
        case 'ring': {
          const seconds = Number(command.params.seconds) || 30;
          const audible = startFindAlarm(seconds, () => this.set({ ringing: false }));
          this.set({ ringing: true });
          await devicesApi.ack(command.id, 'completed', audible ? '' : 'Ringing on screen; the browser may have muted the sound');
          return;
        }
        case 'stop_ring':
          this.stopRinging();
          await devicesApi.ack(command.id, 'completed');
          return;
        case 'lost_mode':
          await devicesApi.ack(command.id, 'completed');
          return;
        default:
          await devicesApi.ack(command.id, 'failed', 'Not supported on this device');
      }
    } catch (e) {
      await devicesApi.ack(command.id, 'failed', e instanceof Error ? e.message : 'Failed').catch(() => undefined);
    }
  }

  private set(patch: Partial<AgentState>) {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((l) => l(this.state));
  }
}
