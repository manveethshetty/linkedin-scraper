// LinkedIn login with Playwright.
// - Reads credentials from .env (LINKEDIN_EMAIL, LINKEDIN_PASSWORD)
// - Types like a person (per-key delays, small pauses)
// - Saves the session to auth/state.json so later runs skip the login form
// - If LinkedIn shows a verification step (2FA, email code, captcha), it waits
//   for you to finish it by hand in the open browser window

// LinkedIn login with manual verification support.

import 'dotenv/config';
import { chromium } from 'playwright';
import fs from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const STATE_FILE = path.resolve('auth/state.json');
const HEADLESS = process.env.HEADLESS === 'true';

// Time allowed for CAPTCHA, phone verification, 2FA, etc.
const MANUAL_STEP_TIMEOUT_MS = 10 * 60 * 1000;

const sleep = (ms) =>
  new Promise((resolve) => setTimeout(resolve, ms));

const rand = (min, max) =>
  Math.floor(Math.random() * (max - min + 1)) + min;

const pause = (min = 400, max = 1200) =>
  sleep(rand(min, max));

async function typeLikeHuman(locator, text) {
  await locator.click();
  await pause(200, 500);

  await locator.pressSequentially(text, {
    delay: rand(60, 180)
  });
}

function isLoggedInUrl(url) {
  try {
    const parsed = new URL(url);

    if (!parsed.hostname.endsWith('linkedin.com')) {
      return false;
    }

    return (
      parsed.pathname.startsWith('/feed') ||
      parsed.pathname.startsWith('/mynetwork') ||
      parsed.pathname.startsWith('/in/')
    );
  } catch {
    return false;
  }
}

async function isLoggedIn(page) {
  return isLoggedInUrl(page.url());
}

async function getLoginError(page) {
  return await page
    .locator(
      '#error-for-password:visible, #error-for-username:visible'
    )
    .first()
    .textContent({ timeout: 500 })
    .catch(() => null);
}

async function detectVerification(page) {
  const url = page.url().toLowerCase();

  if (
    url.includes('checkpoint') ||
    url.includes('challenge') ||
    url.includes('verification') ||
    url.includes('captcha')
  ) {
    return 'LinkedIn verification page';
  }

  const captchaFrameCount = await page
    .locator(
      'iframe[src*="recaptcha"], ' +
      'iframe[title*="recaptcha" i], ' +
      'iframe[src*="captcha"], ' +
      'iframe[title*="captcha" i]'
    )
    .count()
    .catch(() => 0);

  if (captchaFrameCount > 0) {
    return 'CAPTCHA / I am not a robot';
  }

  const verificationText = page.getByText(
    /quick security check|i'?m not a robot|phone verification|verify your phone|enter.*verification code|security verification|confirm your identity|two-step verification|two-factor authentication/i
  );

  if (
    await verificationText
      .first()
      .isVisible({ timeout: 500 })
      .catch(() => false)
  ) {
    return 'CAPTCHA, phone, email, or 2FA verification';
  }

  return null;
}

/**
 * Waits for successful login across every open browser tab.
 *
 * This handles verification appearing:
 * - in the original LinkedIn tab
 * - inside a CAPTCHA iframe
 * - in a newly opened verification tab
 */
async function waitForLoginOrManualVerification(
  context,
  timeout = MANUAL_STEP_TIMEOUT_MS
) {
  const deadline = Date.now() + timeout;
  const announcedPages = new Set();

  while (Date.now() < deadline) {
    const pages = context.pages();

    for (const currentPage of pages) {
      if (currentPage.isClosed()) {
        continue;
      }

      if (await isLoggedIn(currentPage)) {
        await currentPage.bringToFront().catch(() => {});
        return currentPage;
      }

      const errorText = await getLoginError(currentPage);

      if (errorText?.trim()) {
        throw new Error(`Login failed: ${errorText.trim()}`);
      }

      const verificationType =
        await detectVerification(currentPage);

      if (
        verificationType &&
        !announcedPages.has(currentPage)
      ) {
        announcedPages.add(currentPage);

        console.log(`\n${verificationType} detected.`);

        if (HEADLESS) {
          throw new Error(
            'Manual verification requires HEADLESS=false in .env.'
          );
        }

        console.log(
          'Complete the verification manually in the open browser.'
        );
        console.log(
          'The script will continue automatically after verification.'
        );

        await currentPage.bringToFront().catch(() => {});
      }
    }

    await sleep(1000);
  }

  const openUrls = context
    .pages()
    .filter((currentPage) => !currentPage.isClosed())
    .map((currentPage) => currentPage.url());

  throw new Error(
    `Verification was not completed within ${
      MANUAL_STEP_TIMEOUT_MS / 60000
    } minutes. Open pages: ${openUrls.join(', ')}`
  );
}

export async function login() {
  const {
    LINKEDIN_EMAIL,
    LINKEDIN_PASSWORD
  } = process.env;

  const browser = await chromium.launch({
    headless: HEADLESS,
    slowMo: 50
  });

  try {
    const context = await browser.newContext({
      storageState: fs.existsSync(STATE_FILE)
        ? STATE_FILE
        : undefined,

      viewport: {
        width: 1366,
        height: 820
      },

      locale: 'en-US'
    });

    // Report newly opened verification tabs.
    context.on('page', async (newPage) => {
      console.log('\nA new browser tab was opened.');

      await newPage
        .waitForLoadState('domcontentloaded', {
          timeout: 15000
        })
        .catch(() => {});

      console.log(`New tab: ${newPage.url()}`);
    });

    let page = await context.newPage();

    // 1. Check the saved session.
    if (fs.existsSync(STATE_FILE)) {
      console.log(
        'Found saved session, checking if it still works...'
      );

      await page.goto(
        'https://www.linkedin.com/feed/',
        { waitUntil: 'domcontentloaded' }
      );

      await pause(1500, 2500);

      if (await isLoggedIn(page)) {
        console.log('Already logged in with saved session.');
        return { browser, context, page };
      }

      console.log(
        'Saved session expired. Starting login again.'
      );
    }

    if (!LINKEDIN_EMAIL || !LINKEDIN_PASSWORD) {
      throw new Error(
        'Set LINKEDIN_EMAIL and LINKEDIN_PASSWORD in .env.'
      );
    }

    // 2. Open the login form.
    await page.goto(
      'https://www.linkedin.com/login',
      { waitUntil: 'domcontentloaded' }
    );

    await pause(1000, 2000);

    const email = page
      .locator(
        '#username:visible, ' +
        'input[autocomplete^="username"]:visible, ' +
        'input[type="email"]:visible'
      )
      .first();

    const password = page
      .locator(
        '#password:visible, input[type="password"]:visible'
      )
      .first();

    await email.waitFor({
      state: 'visible',
      timeout: 15000
    });

    console.log('Entering email...');
    await typeLikeHuman(email, LINKEDIN_EMAIL);

    await pause(500, 1100);

    console.log('Entering password...');
    await typeLikeHuman(password, LINKEDIN_PASSWORD);

    await pause(600, 1400);

    await page
      .getByRole('button', {
        name: 'Sign in',
        exact: true
      })
      .filter({ visible: true })
      .first()
      .click();

    console.log('Submitted login form.');

    // 3. Wait for feed or manual verification.
    page = await waitForLoginOrManualVerification(
      context,
      MANUAL_STEP_TIMEOUT_MS
    );

    console.log('\nSuccessfully logged in.');

    // 4. Save authenticated session.
    fs.mkdirSync(path.dirname(STATE_FILE), {
      recursive: true
    });

    await context.storageState({
      path: STATE_FILE
    });

    console.log(`Session saved to ${STATE_FILE}`);

    return {
      browser,
      context,
      page
    };
  } catch (error) {
    await browser.close();
    throw error;
  }
}

// Run directly with: npm run login
if (
  process.argv[1] &&
  import.meta.url === pathToFileURL(
    path.resolve(process.argv[1])
  ).href
) {
  const { browser, page } = await login();

  await page.screenshot({
    path: 'auth/logged-in.png'
  });

  console.log('Screenshot saved: auth/logged-in.png');
  console.log('Closing browser in 10 seconds...');

  await sleep(10000);
  await browser.close();
}