import { expect, test } from '@playwright/test';

test('SPA shell, Home and Generate authenticate against a key-enforcing API', async ({ page }) => {
  const missingKeys: string[] = [];
  const seen = new Set<string>();
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const pathname = new URL(request.url()).pathname;
    if (pathname !== '/api/health' && request.headers()['x-api-key'] !== 'e2e-api-key') {
      missingKeys.push(pathname);
      await route.fulfill({ status: 401, json: { detail: 'Unauthorized' } });
      return;
    }
    seen.add(pathname);
    const bodies: Record<string, unknown> = {
      '/api/projects': { projects: [{ name: 'smoke', path: '/projects/smoke', video_count: 0, caption_count: 0, burned_count: 0 }] },
      '/api/health': { status: 'ok' },
      '/api/pipeline/stages': { stages: [] },
      '/api/video/providers': [],
      '/api/video/provider-schemas': {},
    };
    await route.fulfill({ json: bodies[pathname] ?? {} });
  });
  await page.goto('/');
  await expect(page.getByRole('heading', { name: 'smoke', exact: true }).first()).toBeVisible();
  await page.evaluate(() => localStorage.setItem('activeProjectName', 'smoke'));
  await page.goto('/create');
  await expect.poll(() => seen.has('/api/video/providers') && seen.has('/api/video/provider-schemas')).toBe(true);
  expect(seen.has('/api/projects')).toBe(true);
  expect(seen.has('/api/pipeline/stages')).toBe(true);
  expect(missingKeys).toEqual([]);
});
