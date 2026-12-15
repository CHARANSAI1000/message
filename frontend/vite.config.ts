import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// Dev backend address. Override with: API_URL=http://localhost:9000 npm run dev
const API_URL = process.env.API_URL ?? 'http://localhost:8010';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    strictPort: true,
    // Dev only: allow phone testing through an ngrok HTTPS tunnel (phones need HTTPS for
    // encryption keys, location and notifications). Only ngrok's domains, not every host.
    allowedHosts: ['.ngrok-free.dev', '.ngrok-free.app', '.ngrok.app'],
    // Proxying keeps the browser on one origin, exactly like production.
    proxy: { '/api': { target: API_URL, ws: true }, '/healthz': API_URL },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    modulePreload: { polyfill: false }, // no inline scripts: the CSP forbids them
  },
});
