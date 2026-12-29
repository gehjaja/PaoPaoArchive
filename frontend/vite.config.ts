import { defineConfig } from 'vite'
import { readFileSync } from 'node:fs'
import { version } from './package.json'

const title = readFileSync(new URL('../desktop/usage.txt', import.meta.url), 'utf8').split(/\r?\n/, 1)[0]
const candidate = title.match(/ (RC[1-9]\d*)$/)?.[1] || ''

export default defineConfig({
  plugins: [{
    name: 'archive-version',
    transformIndexHtml: () => [{
      tag: 'meta',
      attrs: { name: 'archive-version', content: process.env.PAOPAO_ARCHIVE_VERSION || version },
      injectTo: 'head',
    }, {
      tag: 'meta',
      attrs: { name: 'archive-candidate', content: candidate },
      injectTo: 'head',
    }],
  }],
  server: {
    proxy: { '/api': 'http://127.0.0.1:8765' },
  },
})
