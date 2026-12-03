import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { join } from 'node:path'

// Render services configured in the dashboard also run the frontend build.
// Install into the deployed source tree; the build user's home cache is ephemeral.
if (process.env.RENDER === 'true') {
  const backend = fileURLToPath(new URL('../../backend/', import.meta.url))
  const pin = readFileSync(join(backend, 'requirements.txt'), 'utf8').match(/^playwright==[\d.]+/m)
  if (!pin) throw new Error('Missing Playwright version in backend/requirements.txt')
  const env = { ...process.env, PLAYWRIGHT_BROWSERS_PATH: join(backend, '.render-browsers') }
  for (const args of [
    ['-m', 'pip', 'install', pin[0]],
    ['-m', 'playwright', 'install', '--only-shell', 'chromium'],
  ]) {
    const result = spawnSync('python', args, { cwd: backend, env, stdio: 'inherit' })
    if (result.error) throw result.error
    if (result.status !== 0) process.exit(result.status ?? 1)
  }
}
