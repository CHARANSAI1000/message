/**
 * Standalone pages that live outside the signed-in app shell (they handle their own sign-in needs).
 * Each loads only when its URL is opened.
 */
import { lazy, type LazyExoticComponent, type ComponentType } from 'react';

type Route = { match: (path: string) => boolean; Page: LazyExoticComponent<ComponentType> };

export const STANDALONE_ROUTES: Route[] = [
  // 2B: public "my phone was lost or stolen" form (no sign-in)
  { match: (p) => p === '/support' || p === '/support/', Page: lazy(() => import('../features/support/SupportPage')) },
  // 2B: owner's private, time-limited live-location link (token in the URL fragment)
  { match: (p) => p.startsWith('/support/location'), Page: lazy(() => import('../features/support/OwnerLocationPage')) },
  // 2C: OAuth consent screen for an AI assistant connecting to our MCP server (needs sign-in)
  { match: (p) => p.startsWith('/oauth/authorize'), Page: lazy(() => import('../features/mcp/ConsentPage')) },
];

export function standaloneRoute(path: string): Route | undefined {
  return STANDALONE_ROUTES.find((r) => r.match(path));
}
