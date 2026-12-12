import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/e2e',
  timeout: 60000,
  use: {
    baseURL: 'http://localhost:8502',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  // Services (frontend + backend) are managed by open-notebook.sh.
  // Start them separately, then run: npx playwright test
});
