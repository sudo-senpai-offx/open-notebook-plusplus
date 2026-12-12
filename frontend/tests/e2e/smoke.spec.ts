import { test, expect } from '@playwright/test';

const PASSWORD = 'eeUf2oJkuQBT1ma9ngtNUfny1k6N';

test('app loads and shows notebooks', async ({ page }) => {
  // Login first (auth is required)
  await page.goto('/login');
  await page.fill('input[type=password]', PASSWORD);
  const loginBtn = page.getByRole('button', { name: /Login|Sign in/i });
  if (await loginBtn.count() > 0) {
    await loginBtn.first().click();
  } else {
    await page.press('input[type=password]', 'Enter');
  }
  await page.waitForURL('**/notebooks', { timeout: 10000 });

  // Verify GTB204 notebook card is visible
  await expect(page.locator('[data-slot="card-title"]:has-text("GTB204")')).toBeVisible({ timeout: 10000 });
});
