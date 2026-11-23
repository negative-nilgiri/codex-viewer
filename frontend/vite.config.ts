import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import babel from '@rolldown/plugin-babel'
import { defineConfig } from 'vite'

// No remote loads: transcripts are agent-written, so a remote <img> would tell the sender when
// the owner opens it. 'unsafe-inline' styles are for KaTeX and Mermaid; data: fonts for KaTeX.
const referrerPolicy = { 'Referrer-Policy': 'no-referrer' }
const headers = {
  'Content-Security-Policy':
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
  ...referrerPolicy,
}

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    babel({ presets: [reactCompilerPreset()] })
  ],
  // `vite preview` (what just serve/up runs) gets the CSP too. The justfile exports VIEWER_API_PORT.
  preview: { headers },
  server: {
    // No CSP in dev: Vite's inline React-refresh preamble would be blocked and the page stays blank.
    headers: referrerPolicy,
    // tailscale serve forwards the phone's *.ts.net Host header, which Vite blocks by default.
    allowedHosts: ['.ts.net'],
    // The app is same-origin; Vite's default CORS answers any loopback origin's preflight.
    cors: false,
    // changeOrigin false forwards the browser's Host, so the backend checks it too.
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${process.env.VIEWER_API_PORT ?? 41731}`,
        changeOrigin: false,
      },
    },
  },
})
