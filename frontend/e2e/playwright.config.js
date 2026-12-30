// Browser journeys against a running Bindarr (scripts/ci/local.sh), run by
// .github/workflows/quality.yml. Playwright and axe are installed in that
// job only (npm install --no-save), never in the app. Files end in .e2e.js
// so vitest leaves them alone.
import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: '.',
  testMatch: '*.e2e.js',
  workers: 1,
  fullyParallel: false,
  retries: 0,
  reporter: [['list'], ['html', { outputFolder: 'report', open: 'never' }]],
  use: {
    baseURL: process.env.BINDARR_URL || 'http://127.0.0.1:8000',
    // No traces or videos: they keep everything typed, passwords included,
    // and the report is uploaded when a journey fails.
    trace: 'off',
    video: 'off',
    screenshot: 'only-on-failure',
  },
});
