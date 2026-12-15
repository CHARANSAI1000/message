import { describe, expect, it } from 'vitest';
import { authParams, safeRedirect } from './api';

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
});
