import { defineConfig, devices } from '@playwright/test';

// Isolated from operator servers/credentials. API fixtures reject missing keys.
export default defineConfig({
  testDir: './src/__tests__/e2e',
  testMatch: 'api-key.spec.ts',
  use: { baseURL: 'http://127.0.0.1:5174', ...devices['Desktop Chrome'] },
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 5174 --strictPort',
    url: 'http://127.0.0.1:5174',
    reuseExistingServer: false,
    env: { VITE_APP_API_KEY: 'e2e-api-key', VITE_API_URL: '' },
  },
});
