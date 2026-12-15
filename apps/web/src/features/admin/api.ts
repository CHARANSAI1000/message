import { request } from '../../shared/api/client';

export type FeatureKey = 'messenger' | 'weather' | 'devices' | 'support' | 'mcp';
export type Features = Record<FeatureKey, boolean>;
export type FeatureRow = { key: FeatureKey; label: string; description: string; enabled: boolean };

export type AdminUser = {
  id: string; username: string; email: string | null; role: 'user' | 'admin'; email_verified: boolean;
  created_at: string; last_active_at: string | null; suspended_at: string | null; suspend_reason: string;
  sessions: number; devices: number; messages_30d: number; two_step: boolean;
};
export type UsersPage = { total: number; page: number; size: number; users: AdminUser[] };
export type AuditEntry = {
  id: number; at: string; actor: string; action: string; target_type: string; target_id: string;
  details: Record<string, unknown>; ip: string;
};
export type AuditPage = { total: number; page: number; size: number; entries: AuditEntry[] };
export type AdminSecurityStatus = {
  enabled: boolean; verified: boolean; state: 'unlocked' | 'locked' | 'idle'; passkeys: number;
  recovery_codes_left: number; idle_minutes: number; two_step_required: boolean;
  password_unlock: boolean; can_setup: boolean;
};

export const platformApi = {
  features: () => request<Features>('GET', '/api/v1/platform/features'),
};

export type ConfigField = {
  key: string; label: string; help: string; secret: boolean; kind: 'text' | 'choice' | 'textarea';
  choices: string[]; source: 'portal' | 'env' | 'default'; has_value: boolean; value: string | null; preview: string;
};
export type ConfigSection = { section: string; title: string; intro: string; fields: ConfigField[] };

export const adminApi = {
  twoStepStatus: () => request<AdminSecurityStatus>('GET', '/api/v1/admin/two-step'),
  twoStepSetup: () => request<{ secret: string; uri: string; qr: string }>('POST', '/api/v1/admin/two-step/setup'),
  twoStepVerify: (code: string) => request<void>('POST', '/api/v1/admin/two-step/verify', { code }),
  twoStepDisable: (code: string) => request<void>('POST', '/api/v1/admin/two-step/disable', { code }),
  unlockPassword: (password: string) => request<void>('POST', '/api/v1/admin/unlock/password', { password }),
  features: () => request<FeatureRow[]>('GET', '/api/v1/admin/features'),
  setFeature: (key: FeatureKey, enabled: boolean) => request<FeatureRow[]>('PUT', `/api/v1/admin/features/${key}`, { enabled }),
  users: (q: string, page: number) =>
    request<UsersPage>('GET', `/api/v1/admin/users?${new URLSearchParams({ q, page: String(page) })}`),
  suspend: (id: string, reason: string) => request<void>('POST', `/api/v1/admin/users/${encodeURIComponent(id)}/suspend`, { reason }),
  unsuspend: (id: string) => request<void>('POST', `/api/v1/admin/users/${encodeURIComponent(id)}/unsuspend`),
  signOut: (id: string) => request<{ sessions_ended: number }>('POST', `/api/v1/admin/users/${encodeURIComponent(id)}/sign-out`),
  config: () => request<ConfigSection[]>('GET', '/api/v1/admin/config'),
  saveConfig: (values: Record<string, string>) => request<ConfigSection[]>('PUT', '/api/v1/admin/config', { values }),
  clearConfig: (key: string) => request<ConfigSection[]>('DELETE', `/api/v1/admin/config/${encodeURIComponent(key)}`),
  generateConfig: (what: 'vapid' | 'turn-secret') => request<ConfigSection[]>('POST', `/api/v1/admin/config/generate/${what}`),
  testEmail: () => request<{ ok: boolean; error: string; sent_to: string }>('POST', '/api/v1/admin/config/test-email'),
  audit: (page: number, action = '') =>
    request<AuditPage>('GET', `/api/v1/admin/audit?${new URLSearchParams({ page: String(page), action })}`),
};
