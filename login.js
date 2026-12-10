// LinkedIn login with Playwright.
// - Reads credentials from .env (LINKEDIN_EMAIL, LINKEDIN_PASSWORD)
// - Types like a person (per-key delays, small pauses)
// - Saves the session to auth/state.json so later runs skip the login form
// - If LinkedIn shows a verification step (2FA, email code, captcha), it waits
//   for you to finish it by hand in the open browser window

import 'dotenv/config';
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';

const STATE_FILE = path.resolve('auth/state.json');
const HEADLESS = process.env.HEADLESS === 'true';
const MANUAL_STEP_TIMEOUT_MS = 5 * 60 * 1000; // 5 min to finish 2FA/captcha

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const rand = (min, max) => Math.floor(Math.random() * (max - min + 1)) + min;
const pause = (min = 400, max = 1200) => sleep(rand(min, max));

async function typeLikeHuman(locator, text) {
  await locator.click();
  await pause(200, 500);
  for (const ch of text) {
    await locator.pressSequentially(ch, { delay: rand(60, 180) });
  }
}

async function isLoggedIn(page) {
  const url = page.url();
  return url.includes('/feed') || url.includes('/mynetwork') || url.includes('/in/');
}

async function waitForFeed(page, timeout) {
  await page.waitForURL(/linkedin\.com\/(feed|mynetwork|in\/)/, { timeout });
}

export async function login() {
  const { LINKEDIN_EMAIL, LINKEDIN_PASSWORD } = process.env;

  const browser = await chromium.launch({ headless: HEADLESS, slowMo: 50 });
  const context = await browser.newContext({
    storageState: fs.existsSync(STATE_FILE) ? STATE_FILE : undefined,
    viewport: { width: 1366, height: 820 },
    locale: 'en-US',
  });
  const page = await context.newPage();

  // 1) Try the saved session first
  if (fs.existsSync(STATE_FILE)) {
    console.log('Found saved session, checking if it still works...');
    await page.goto('https://www.linkedin.com/feed/', { waitUntil: 'domcontentloaded' });
    await pause(1500, 2500);
    if (await isLoggedIn(page)) {
      console.log('Already logged in with the saved session.');
      return { browser, context, page };
    }
    console.log('Saved session expired, logging in again.');
  }

  if (!LINKEDIN_EMAIL || !LINKEDIN_PASSWORD) {
    await browser.close();
    throw new Error('Set LINKEDIN_EMAIL and LINKEDIN_PASSWORD in .env (see .env.example).');
  }

  // 2) Fill the login form
  await page.goto('https://www.linkedin.com/login', { waitUntil: 'domcontentloaded' });
  await pause(1000, 2000);

  // LinkedIn's login page uses generated IDs and renders a hidden duplicate
  // form, so match the visible field by type/autocomplete instead of by ID.
  const email = page
    .locator('#username, input[autocomplete^="username"], input[type="email"]')
    .locator('visible=true')
    .first();
  const password = page
    .locator('#password, input[type="password"]')
    .locator('visible=true')
    .first();
  await email.waitFor({ state: 'visible', timeout: 15000 });

  await typeLikeHuman(email, LINKEDIN_EMAIL);
  await pause(500, 1100);
  await typeLikeHuman(password, LINKEDIN_PASSWORD);
  await pause(600, 1400);

  await page
    .getByRole('button', { name: 'Sign in', exact: true })
    .locator('visible=true')
    .first()
    .click();
  console.log('Submitted login form.');

  // 3) Wait for the feed, or for a verification step
  try {
    await waitForFeed(page, 20000);
  } catch {
    const url = page.url();
    const errorText = await page
      .locator('#error-for-password, #error-for-username')
      .first()
      .textContent({ timeout: 1000 })
      .catch(() => null);

    if (errorText?.trim()) {
      await browser.close();
      throw new Error(`Login failed: ${errorText.trim()}`);
    }

    if (url.includes('checkpoint') || url.includes('challenge')) {
      if (HEADLESS) {
        await browser.close();
        throw new Error('LinkedIn asked for verification. Re-run with HEADLESS=false and complete it in the browser.');
      }
      console.log('LinkedIn wants verification (2FA / code / captcha).');
      console.log('Finish it in the browser window. Waiting up to 5 minutes...');
      await waitForFeed(page, MANUAL_STEP_TIMEOUT_MS);
    } else {
      await browser.close();
      throw new Error(`Did not reach the feed. Stopped at: ${url}`);
    }
  }

  console.log('Logged in.');

  // 4) Save the session for next time
  fs.mkdirSync(path.dirname(STATE_FILE), { recursive: true });
  await context.storageState({ path: STATE_FILE });
  console.log(`Session saved to ${STATE_FILE}`);

  return { browser, context, page };
}

// Run directly: `npm run login`
if (import.meta.url === `file:///${process.argv[1].replace(/\\/g, '/')}`) {
  const { browser, page } = await login();
  await page.screenshot({ path: 'auth/logged-in.png' });
  console.log('Screenshot: auth/logged-in.png. Closing in 10s...');
  await sleep(10000);
  await browser.close();
}
