// The main journeys, in order on one fresh Bindarr: the first run makes the
// admin account, then sign out and in, then every main page passes axe
// (WCAG 2.1 A and AA) in light, dark and on a phone. Made-up account only.
import { expect, test } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

const USER = 'e2e-admin';
// Made once in playwright.config.js, the same in every worker.
const PASS = process.env.E2E_PASS;
if (!PASS) throw new Error('E2E_PASS is not set: run the journeys with e2e/playwright.config.js');
const PAGES = ['/', '/ebooks', '/audiobooks', '/comics', '/manga', '/magazines', '/authors', '/series',
  '/wanted', '/calendar', '/activity', '/history', '/settings', '/settings/folders', '/settings/users',
  '/system/status', '/system/events', '/account'];

// Not serial: one worker still runs them in this order, but a journey that
// fails no longer skips every one after it. axe problems are soft, so a page
// with one still lets the journey go on to the next page (and the first run
// still makes the account the others sign in with); the test fails at its end.

async function noViolations(page, where) {
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  const lines = result.violations.map((v) => `${where}: ${v.id} (${v.impact}) ${v.nodes.length}× – ${v.help}`);
  expect.soft(lines, lines.join('\n')).toEqual([]);
}

async function signIn(page) {
  await page.goto('/');
  await page.getByLabel('Username').fill(USER);
  await page.getByLabel('Password', { exact: true }).fill(PASS);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByLabel('Username')).toHaveCount(0);
}

test('first run makes the admin account', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('Create your admin account to get started')).toBeVisible();
  await noViolations(page, 'first run');
  await page.getByLabel('Username').fill(USER);
  await page.getByLabel('Password', { exact: true }).fill(PASS);
  await page.getByLabel('Confirm password').fill(PASS);
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect(page.getByRole('navigation').first()).toBeVisible();
});

test('signing out and back in', async ({ page }) => {
  await signIn(page);
  await page.request.post('/api/auth/logout');
  await page.goto('/');
  await expect(page.getByText('Sign in to continue')).toBeVisible();
  await noViolations(page, 'sign in');
  // A wrong password is refused with a message, not a crash.
  await page.getByLabel('Username').fill(USER);
  await page.getByLabel('Password', { exact: true }).fill('not-the-password');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('alert')).toBeVisible();
  await signIn(page);
});

for (const scheme of ['light', 'dark']) {
  test(`main pages pass axe, ${scheme}`, async ({ page }) => {
    await signIn(page);
    await page.evaluate((m) => localStorage.setItem('bindarr.theme-mode', m), scheme);
    for (const path of PAGES) {
      await page.goto(path);
      await page.waitForLoadState('networkidle');
      await expect(page.locator('html')).toHaveClass(scheme === 'dark' ? /dark/ : /^(?!.*dark)/);
      await noViolations(page, `${path} (${scheme})`);
    }
  });
}

test('main pages pass axe on a phone, and nothing runs off the side', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true });
  const page = await context.newPage();
  await signIn(page);
  for (const path of PAGES) {
    await page.goto(path);
    await page.waitForLoadState('networkidle');
    const wide = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect.soft(wide, `${path} is ${wide}px wider than the phone`).toBeLessThanOrEqual(1);
    await noViolations(page, `${path} (phone)`);
  }
  await context.close();
});

test('the page runs no inline script (CSP) and logs no errors', async ({ page }) => {
  const errors = [];
  page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });
  page.on('pageerror', (e) => errors.push(String(e)));
  await signIn(page);
  for (const path of ['/', '/ebooks', '/settings']) {
    await page.goto(path);
    await page.waitForLoadState('networkidle');
  }
  const csp = (await page.request.get('/')).headers()['content-security-policy'] || '';
  expect(csp).toContain("script-src 'self'");
  expect(errors).toEqual([]);
});
