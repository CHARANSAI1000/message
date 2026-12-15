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

export const platformApi = {
  features: () => request<Features>('GET', '/api/v1/platform/features'),
};

export const adminApi = {
  twoStepStatus: () => request<{ enabled: boolean; verified: boolean }>('GET', '/api/v1/admin/two-step'),
  twoStepSetup: () => request<{ secret: string; uri: string }>('POST', '/api/v1/admin/two-step/setup'),
  twoStepVerify: (code: string) => request<void>('POST', '/api/v1/admin/two-step/verify', { code }),
  features: () => request<FeatureRow[]>('GET', '/api/v1/admin/features'),
  setFeature: (key: FeatureKey, enabled: boolean) => request<FeatureRow[]>('PUT', `/api/v1/admin/features/${key}`, { enabled }),
  users: (q: string, page: number) =>
    request<UsersPage>('GET', `/api/v1/admin/users?${new URLSearchParams({ q, page: String(page) })}`),
  suspend: (id: string, reason: string) => request<void>('POST', `/api/v1/admin/users/${encodeURIComponent(id)}/suspend`, { reason }),
  unsuspend: (id: string) => request<void>('POST', `/api/v1/admin/users/${encodeURIComponent(id)}/unsuspend`),
  signOut: (id: string) => request<{ sessions_ended: number }>('POST', `/api/v1/admin/users/${encodeURIComponent(id)}/sign-out`),
  audit: (page: number, action = '') =>
    request<AuditPage>('GET', `/api/v1/admin/audit?${new URLSearchParams({ page: String(page), action })}`),
};
