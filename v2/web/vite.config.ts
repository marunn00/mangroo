import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { unplugin as stylex } from '@stylexjs/unplugin'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [stylex.vite(), react(), tailwindcss(), {
    name: 'offline-reader',
    generateBundle(_, bundle) {
      const paths = Object.keys(bundle).filter(path => path.startsWith('assets/')).sort()
      this.emitFile({ type:'asset', fileName:'offline-assets.js', source:`self.readerAssets=${JSON.stringify(paths)};` })
    },
  }],
  server: { proxy: { '/api': 'http://127.0.0.1:8766' } },
  resolve: {
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
})
