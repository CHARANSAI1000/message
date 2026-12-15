/** Our MCP server: consent screen, connected apps, ring approvals and the admin panel. */
import { request } from '../../shared/api/client';

export type ScopeInfo = { scope: string; label: string; sensitive: boolean; checked?: boolean };

export type AuthorizeInfo = {
  client_name: string;
  client_id: string;
  redirect_host: string;
  username: string;
  scopes: ScopeInfo[];
  already_connected: boolean;
};

export type Connection = { id: string; client_name: string; scopes: ScopeInfo[]; created_at: string; last_used_at: string | null };
export type RingRequest = {
  id: string; device_id: string; device_name: string; client_name: string; seconds: number; created_at: string; expires_at: string;
};
export type Connections = { enabled: boolean; connections: Connection[]; ring_requests: RingRequest[] };

export type McpTool = {
  name: string; title: string; description: string; scope: string; sensitive: boolean; default: boolean; enabled: boolean;
};
export type McpClient = {
  client_id: string; name: string; users: number; created_at: string; last_used_at: string | null; redirect_hosts: string[];
};
export type McpOverview = { enabled: boolean; resource: string; tools: McpTool[]; clients: McpClient[] };

/** Outside MCP servers. Every text that came from the outside server (tool names, descriptions) is untrusted:
 * render it only as plain text. The credential is write-only: responses never contain it. */
export type OutsideAuth = 'none' | 'bearer' | 'header';
export type OutsideTool = { name: string; description: string; allowed: boolean };
export type OutsideServer = {
  id: string; name: string; url: string; host: string; auth_type: OutsideAuth; header_name: string | null;
  has_credential: boolean; credential_last4: string | null; enabled: boolean;
  last_test_at: string | null; last_test_ok: boolean | null; last_test_error: string | null;
  tools: OutsideTool[]; created_at: string; created_by: string | null; test_server_name?: string;
};
export type OutsideList = { servers: OutsideServer[]; max_servers: number };
export type OutsideServerInput = {
  name: string; url: string; auth_type: OutsideAuth; header_name: string | null;
  /** Empty = keep the saved credential (when editing). */
  credential: string;
};

/** OAuth parameters the assistant put in the /oauth/authorize URL (passed through to the server unchanged). */
export const AUTH_PARAMS = [
  'client_id', 'redirect_uri', 'response_type', 'scope', 'state', 'code_challenge', 'code_challenge_method', 'resource',
] as const;

export function authParams(search: string): Record<string, string> {
  const q = new URLSearchParams(search);
  const out: Record<string, string> = {};
  for (const key of AUTH_PARAMS) {
    const value = q.get(key);
    if (value !== null) out[key] = value;
  }
  return out;
}

const OUTSIDE = '/api/v1/admin/mcp/outside';

export const mcpApi = {
  authorizeInfo: (params: Record<string, string>) =>
    request<AuthorizeInfo>('GET', `/api/v1/oauth/authorize-info?${new URLSearchParams(params).toString()}`),
  approve: (params: Record<string, string>, approvedScopes: string[]) =>
    request<{ redirect_to: string }>('POST', '/api/v1/oauth/approve', { ...params, approved_scopes: approvedScopes }),
  deny: (params: Record<string, string>) => request<{ redirect_to: string }>('POST', '/api/v1/oauth/deny', params),

  connections: () => request<Connections>('GET', '/api/v1/oauth/connections'),
  revoke: (id: string) => request<void>('DELETE', `/api/v1/oauth/connections/${encodeURIComponent(id)}`),
  approveRing: (id: string) => request<void>('POST', `/api/v1/oauth/ring-requests/${encodeURIComponent(id)}/approve`),
  denyRing: (id: string) => request<void>('POST', `/api/v1/oauth/ring-requests/${encodeURIComponent(id)}/deny`),

  adminOverview: () => request<McpOverview>('GET', '/api/v1/admin/mcp'),
  setTool: (name: string, enabled: boolean) =>
    request<McpTool[]>('PUT', `/api/v1/admin/mcp/tools/${encodeURIComponent(name)}`, { enabled }),
  revokeClient: (clientId: string) =>
    request<{ grants_revoked: number }>('POST', `/api/v1/admin/mcp/clients/${encodeURIComponent(clientId)}/revoke`),

  outsideList: () => request<OutsideList>('GET', OUTSIDE),
  outsideCreate: (input: OutsideServerInput) => request<OutsideServer>('POST', OUTSIDE, input),
  outsideUpdate: (id: string, input: OutsideServerInput) =>
    request<OutsideServer>('PATCH', `${OUTSIDE}/${encodeURIComponent(id)}`, input),
  outsideDelete: (id: string) => request<void>('DELETE', `${OUTSIDE}/${encodeURIComponent(id)}`),
  outsideTest: (id: string) => request<OutsideServer>('POST', `${OUTSIDE}/${encodeURIComponent(id)}/test`),
  outsideSetEnabled: (id: string, enabled: boolean) =>
    request<OutsideServer>('PUT', `${OUTSIDE}/${encodeURIComponent(id)}/enabled`, { enabled }),
  outsideSetTool: (id: string, name: string, allowed: boolean) =>
    request<OutsideServer>('PUT', `${OUTSIDE}/${encodeURIComponent(id)}/tools`, { name, allowed }),
};

/** The address people give an AI assistant to connect to our MCP server. */
export function mcpServerUrl(origin: string): string {
  return `${origin.replace(/\/+$/, '')}/mcp`;
}

/** How an outside server checks who we are, in plain words (never shows the secret). */
export function describeAuth(s: Pick<OutsideServer, 'auth_type' | 'header_name' | 'has_credential' | 'credential_last4'>): string {
  if (s.auth_type === 'none') return 'No authentication';
  const ending = s.credential_last4 ? ` ending in ${s.credential_last4}` : '';
  if (!s.has_credential) return s.auth_type === 'bearer' ? 'Bearer token (missing)' : `Header ${s.header_name ?? ''} (value missing)`;
  return s.auth_type === 'bearer' ? `Bearer token${ending}` : `Header ${s.header_name ?? ''}, value${ending}`;
}

/** Quick client-side check before saving (the server enforces the real rules, including the address check). */
export function outsideUrlProblem(url: string): string | null {
  let u: URL;
  try { u = new URL(url.trim()); } catch { return 'Enter a full address, like https://mcp.example.com/mcp'; }
  if (u.protocol !== 'https:') return 'Only https:// addresses are allowed.';
  if (u.username || u.password) return "Don't put a user name or password in the address. Use the credential field.";
  return null;
}

/** Only http(s) URLs may be followed after consent (the server already checked it is the registered one). */
export function safeRedirect(url: string): string | null {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' || u.protocol === 'http:' ? u.toString() : null;
  } catch {
    return null;
  }
}
