import { describe, expect, it } from 'vitest';
import { authParams, describeAuth, mcpServerUrl, outsideUrlProblem, safeRedirect } from './api';

describe('mcp api helpers', () => {
  it('keeps only OAuth parameters from the authorize URL', () => {
    const p = authParams('?client_id=abc&redirect_uri=https%3A%2F%2Fx.example%2Fcb&state=s&evil=1&scope=weather%3Aread');
    expect(p).toEqual({ client_id: 'abc', redirect_uri: 'https://x.example/cb', state: 's', scope: 'weather:read' });
  });

  it('follows only http(s) redirects', () => {
    expect(safeRedirect('https://claude.ai/api/mcp/auth_callback?code=1')).toBe('https://claude.ai/api/mcp/auth_callback?code=1');
    expect(safeRedirect('javascript:alert(1)')).toBeNull();
    expect(safeRedirect('not a url')).toBeNull();
  });

  it('builds the MCP server address from the site origin', () => {
    expect(mcpServerUrl('https://foryou.example')).toBe('https://foryou.example/mcp');
    expect(mcpServerUrl('https://foryou.example/')).toBe('https://foryou.example/mcp');
  });
});

describe('outside servers helpers', () => {
  it('describes authentication without the secret', () => {
    const base = { header_name: null, has_credential: true, credential_last4: '6789' };
    expect(describeAuth({ ...base, auth_type: 'none', has_credential: false, credential_last4: null })).toBe('No authentication');
    expect(describeAuth({ ...base, auth_type: 'bearer' })).toBe('Bearer token ending in 6789');
    expect(describeAuth({ ...base, auth_type: 'bearer', credential_last4: null })).toBe('Bearer token');
    expect(describeAuth({ ...base, auth_type: 'header', header_name: 'X-API-Key' })).toBe('Header X-API-Key, value ending in 6789');
  });

  it('checks the address shape before saving', () => {
    expect(outsideUrlProblem('https://mcp.example.com/mcp')).toBeNull();
    expect(outsideUrlProblem('http://mcp.example.com/mcp')).toMatch(/https/);
    expect(outsideUrlProblem('https://user:pw@mcp.example.com/')).toMatch(/password/);
    expect(outsideUrlProblem('mcp.example.com')).toMatch(/full address/);
  });
});
