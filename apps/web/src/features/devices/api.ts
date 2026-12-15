import { request } from '../../shared/api/client';

export type DevicePlatform = 'android' | 'ios' | 'web';

export type DeviceLocation = {
  latitude: number;
  longitude: number;
  accuracy_m: number;
  altitude_m: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  source: string;
  recorded_at: string;
};

export type DeviceCommand = {
  id: string;
  kind: 'locate' | 'ring' | 'stop_ring' | 'lost_mode' | 'wipe';
  status: 'pending' | 'delivered' | 'completed' | 'failed' | 'expired';
  detail: string;
  requested_from: string;
  created_at: string;
  completed_at: string | null;
};

export type Device = {
  id: string;
  name: string;
  platform: DevicePlatform;
  model: string;
  find_enabled: boolean;
  signed_in: boolean;
  online: boolean;
  current: boolean;
  can_wake: boolean;
  lost_mode: boolean;
  lost_message: string;
  lost_contact: string;
  lost_since: string | null;
  battery_pct: number | null;
  charging: boolean | null;
  last_seen_at: string | null;
  wipe_requested_at: string | null;
  wipe_completed_at: string | null;
  created_at: string;
  location: DeviceLocation | null;
};

export type DeviceDetail = Device & { history: DeviceLocation[]; commands: DeviceCommand[] };

export type PendingCommand = { id: string; kind: DeviceCommand['kind']; params: Record<string, unknown> };

export type SelfState = {
  device_id: string;
  find_enabled: boolean;
  lost_mode: boolean;
  lost_message: string;
  lost_contact: string;
  commands: PendingCommand[];
};

export type SelfIn = {
  install_id: string;
  name: string;
  platform: DevicePlatform;
  model?: string;
  app_version?: string;
  fcm_token?: string | null;
  find_enabled: boolean;
};

export type LocationIn = {
  latitude: number;
  longitude: number;
  accuracy_m: number;
  altitude_m?: number | null;
  speed_mps?: number | null;
  heading_deg?: number | null;
  battery_pct?: number | null;
  charging?: boolean | null;
  source: 'browser' | 'fused' | 'gps' | 'network';
  recorded_at: string;
  command_id?: string | null;
};

const base = '/api/v1/devices';
const id = (deviceId: string) => `${base}/${encodeURIComponent(deviceId)}`;

export const devicesApi = {
  // ---- this device
  registerSelf: (body: SelfIn) => request<SelfState>('PUT', `${base}/self`, body),
  getSelf: () => request<SelfState>('GET', `${base}/self`),
  setFind: (enabled: boolean) => request<SelfState>('POST', `${base}/self/find`, { enabled }),
  heartbeat: (battery_pct: number | null, charging: boolean | null) =>
    request<SelfState>('POST', `${base}/self/heartbeat`, { battery_pct, charging }),
  reportLocation: (body: LocationIn) => request<void>('POST', `${base}/self/location`, body),
  ack: (commandId: string, status: 'completed' | 'failed', detail = '') =>
    request<void>('POST', `${base}/self/commands/${encodeURIComponent(commandId)}/ack`, { status, detail: detail.slice(0, 200) }),
  unlock: (password: string) => request<SelfState>('POST', `${base}/self/unlock`, { password }),

  // ---- the owner's devices
  list: () => request<Device[]>('GET', base),
  detail: (deviceId: string) => request<DeviceDetail>('GET', id(deviceId)),
  rename: (deviceId: string, name: string) => request<Device>('PATCH', id(deviceId), { name }),
  remove: (deviceId: string) => request<void>('DELETE', id(deviceId)),
  locate: (deviceId: string) => request<DeviceCommand>('POST', `${id(deviceId)}/locate`),
  ring: (deviceId: string, seconds = 30) => request<DeviceCommand>('POST', `${id(deviceId)}/ring`, { seconds }),
  stopRing: (deviceId: string) => request<DeviceCommand>('POST', `${id(deviceId)}/stop-ring`),
  lostMode: (deviceId: string, enabled: boolean, message = '', contact = '') =>
    request<Device>('POST', `${id(deviceId)}/lost-mode`, { enabled, message, contact }),
  wipeCode: () => request<{ status: string }>('POST', `${base}/wipe-code`),
  wipe: (deviceId: string, proof: { password?: string; code?: string }) =>
    request<Device>('POST', `${id(deviceId)}/wipe`, { ...proof, confirm: 'ERASE' }),
};
