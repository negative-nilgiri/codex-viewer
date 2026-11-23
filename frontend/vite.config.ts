import react, { reactCompilerPreset } from '@vitejs/plugin-react'
import babel from '@rolldown/plugin-babel'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    babel({ presets: [reactCompilerPreset()] })
  ],
  // `vite preview` inherits both settings. The justfile exports VIEWER_API_PORT.
  server: {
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
