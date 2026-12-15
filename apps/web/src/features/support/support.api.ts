/** Stolen / lost phone support API (public form, owner's live-location link, admin console). */
import { request } from '../../shared/api/client';
import type { DeviceLocation } from '../devices/api';

export type CaseStatus = 'open' | 'verifying' | 'verified' | 'closed' | 'cancelled' | 'expired';
export const CASE_STATUSES: CaseStatus[] = ['open', 'verifying', 'verified', 'closed', 'cancelled', 'expired'];

export type CaseForm = { identifier: string; device_name: string; last_used: string; fir_number: string; contact_email: string };

export type OwnerLocation = {
  device_name: string;
  battery_pct: number | null;
  charging: boolean | null;
  last_seen_at: string | null;
  online: boolean;
  lost_mode: boolean;
  erased: boolean;
  location: DeviceLocation | null;
  trail: DeviceLocation[];
  link_expires_at: string;
};

export type CaseSummary = {
  id: string;
  ref: string;
  status: CaseStatus;
  created_at: string;
  closed_at: string | null;
  identifier: string;
  device_name: string;
  matched_account: boolean;
  username: string | null;
  checks: { email_code: boolean; details: boolean; fir: boolean };
  verified_until: string | null;
  window_open: boolean;
};

export type CasesPage = { total: number; page: number; page_size: number; items: CaseSummary[] };

export type AccountDevice = {
  id: string; name: string; platform: string; model: string; signed_in: boolean; find_enabled: boolean; online: boolean;
  last_seen_at: string | null; battery_pct: number | null; lost_mode: boolean; erase_pending: boolean; erased: boolean; added_at: string;
};

type Check = { ok: boolean; at: string | null; by?: string | null };

export type CaseDetail = CaseSummary & {
  submitted: CaseForm;
  account: null | {
    username: string; email_masked: string; has_email: boolean; signed_up: string; suspended: boolean; devices: AccountDevice[];
  };
  device_id: string | null;
  check_details: { email_code: Check; details: Check; fir: Check };
  verified_at: string | null;
  location_link: { active: boolean; expires_at: string | null };
  history: { at: string; action: string; actor: string; details: Record<string, unknown> }[];
};

const A = '/api/v1/support/admin/cases';

export const supportApi = {
  open: (body: CaseForm) => request<{ case_ref: string }>('POST', '/api/v1/support/cases', body),
  verifyCode: (case_ref: string, code: string) =>
    request<{ case_ref: string; email_code_ok: boolean }>('POST', '/api/v1/support/cases/verify-code', { case_ref, code }),
  resendCode: (case_ref: string) => request<{ status: string }>('POST', '/api/v1/support/cases/resend-code', { case_ref }),
  cancel: (token: string) => request<{ case_ref: string; status: CaseStatus }>('POST', '/api/v1/support/cases/cancel', { token }),
  location: (token: string) => request<OwnerLocation>('POST', '/api/v1/support/location', { token }),
};

export const supportAdminApi = {
  list: (status: CaseStatus | '', page = 0) =>
    request<CasesPage>('GET', `${A}?page=${page}${status ? `&status=${status}` : ''}`),
  detail: (id: string) => request<CaseDetail>('GET', `${A}/${id}`),
  setCheck: (id: string, check: 'details' | 'fir', ok: boolean) => request<CaseDetail>('PUT', `${A}/${id}/checks`, { check, ok }),
  chooseDevice: (id: string, device_id: string) => request<CaseDetail>('PUT', `${A}/${id}/device`, { device_id }),
  verify: (id: string) => request<CaseDetail>('POST', `${A}/${id}/verify`),
  lostMode: (id: string, enabled: boolean, message = '', contact = '') =>
    request<CaseDetail>('POST', `${A}/${id}/lost-mode`, { enabled, message, contact }),
  ring: (id: string, seconds = 30) => request<CaseDetail>('POST', `${A}/${id}/ring`, { seconds }),
  erase: (id: string) => request<CaseDetail>('POST', `${A}/${id}/erase`, { confirm: 'ERASE' }),
  sendLocationLink: (id: string) => request<CaseDetail>('POST', `${A}/${id}/location-link`),
  close: (id: string) => request<CaseDetail>('POST', `${A}/${id}/close`),
};

/** Read a value from the URL fragment (e.g. #cancel=… or #t=…) and remove the fragment from the address bar. */
export function takeFragment(name: string): string | null {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ''));
  const value = params.get(name);
  if (value !== null) window.history.replaceState(null, '', window.location.pathname + window.location.search);
  return value && /^[A-Za-z0-9_-]{20,100}$/.test(value) ? value : value === null ? null : '';
}
