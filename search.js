// People search on LinkedIn using the saved session from login.js.
// Usage: node search.js "AI Engineer" "Mangaluru" [minYears] [maxYears] [pages]
// - Applies the Locations filter through the UI
// - Collects results from the first N pages
// - Opens each profile's Experience page and estimates total experience
//   (union of all dated positions, so overlapping roles aren't double counted)
// - Writes all results + the filtered list to output/

import { login } from './login.js';
import fs from 'node:fs';
import path from 'node:path';

const [KEYWORDS = 'AI Engineer', LOCATION = 'Mangaluru', MIN = '2.5', MAX = '4', PAGES = '5'] =
  process.argv.slice(2);
const MIN_YEARS = Number(MIN);
const MAX_YEARS = Number(MAX);
const MAX_PAGES = Number(PAGES);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const rand = (min, max) => Math.floor(Math.random() * (max - min + 1)) + min;
const pause = (min = 1500, max = 3500) => sleep(rand(min, max));

const MONTHS = { jan: 0, feb: 1, mar: 2, apr: 3, may: 4, jun: 5, jul: 6, aug: 7, sep: 8, oct: 9, nov: 10, dec: 11 };

async function applyLocationFilter(page, location) {
  await page.getByText('Locations', { exact: true }).first().click();
  await pause(800, 1500);
  const input = page.locator(
    'input[placeholder*="location" i]:visible, input[aria-label*="location" i]:visible',
  ).first();
  await input.waitFor({ state: 'visible', timeout: 8000 });
  await input.pressSequentially(location, { delay: rand(80, 160) });
  await pause(1500, 2500);
  const option = page.getByRole('option').filter({ hasText: new RegExp(location.slice(0, 5), 'i') }).first();
  await option.waitFor({ state: 'visible', timeout: 8000 });
  await option.click();
  await pause(800, 1500);
  const show = page.getByText('Show results', { exact: true }).last();
  await show.waitFor({ state: 'visible', timeout: 8000 });
  await show.click();
  await page.waitForURL(/geoUrn=/, { timeout: 15000 });
  await pause(2000, 3500);
}

async function scrapeResults(page) {
  // Scroll so lazy-loaded cards render
  for (let i = 0; i < 6; i++) {
    await page.mouse.wheel(0, 900);
    await sleep(rand(400, 800));
  }
  return page.$$eval('[role="listitem"]', (items) =>
    items
      .map((li) => {
        const a = li.querySelector('a[href*="/in/"]');
        if (!a) return null;
        const url = a.href.split('?')[0];
        const lines = li.innerText.split('\n').map((s) => s.trim()).filter(Boolean)
          .filter((s) => !/^•|^(Connect|Follow|Message|Pending)$/.test(s));
        const current = lines.find((l) => /^(Current|Past):/.test(l)) || '';
        const rest = lines.filter((l) => l !== current && !/followers$/.test(l));
        return { name: rest[0] || '', headline: rest[1] || '', location: rest[2] || '', current, url };
      })
      .filter(Boolean),
  );
}

function parseMonthYear(s, isEnd) {
  s = s.trim().toLowerCase();
  if (s === 'present') return new Date();
  const m = s.match(/^([a-z]{3})[a-z]*\s+(\d{4})$/);
  if (m) return new Date(Number(m[2]), MONTHS[m[1]] ?? 0, 1);
  const y = s.match(/^(\d{4})$/);
  if (y) return new Date(Number(y[1]), isEnd ? 11 : 0, 1);
  return null;
}

function experienceFromText(text) {
  const re = /((?:[A-Z][a-z]{2,8}\s+)?\d{4})\s*[-–]\s*(Present|(?:[A-Z][a-z]{2,8}\s+)?\d{4})/g;
  const ranges = [];
  for (const m of text.matchAll(re)) {
    const start = parseMonthYear(m[1], false);
    const end = parseMonthYear(m[2], true);
    if (start && end && end >= start) ranges.push([start.getTime(), end.getTime()]);
  }
  if (!ranges.length) return { years: null, since: '' };
  ranges.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const r of ranges) {
    const last = merged[merged.length - 1];
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else merged.push([...r]);
  }
  const ms = merged.reduce((sum, [a, b]) => sum + (b - a), 0);
  const years = Math.round((ms / (365.25 * 24 * 3600 * 1000)) * 10) / 10;
  return { years, since: new Date(ranges[0][0]).toISOString().slice(0, 7) };
}

async function getExperience(page, profileUrl) {
  await page.goto(profileUrl.replace(/\/$/, '') + '/details/experience/', { waitUntil: 'domcontentloaded' });
  await pause(2500, 4500);
  const main = page.locator('main').first();
  const text = (await main.count()) ? await main.innerText() : await page.innerText('body');
  return experienceFromText(text);
}

const toCsv = (rows) => {
  const cols = ['name', 'headline', 'location', 'current', 'experienceYears', 'workingSince', 'url'];
  const esc = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
  return [cols.join(','), ...rows.map((r) => cols.map((c) => esc(r[c])).join(','))].join('\n');
};

const { browser, page } = await login();
try {
  const searchUrl = `https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(KEYWORDS)}&origin=GLOBAL_SEARCH_HEADER`;
  await page.goto(searchUrl, { waitUntil: 'domcontentloaded' });
  await pause(3000, 5000);

  console.log(`Applying location filter: ${LOCATION}`);
  await applyLocationFilter(page, LOCATION);
  const filteredUrl = new URL(page.url());
  console.log(`Filtered search: ${filteredUrl}`);

  const people = new Map();
  for (let p = 1; p <= MAX_PAGES; p++) {
    if (p > 1) {
      filteredUrl.searchParams.set('page', String(p));
      await page.goto(filteredUrl.toString(), { waitUntil: 'domcontentloaded' });
      await pause(3000, 5000);
    }
    const results = await scrapeResults(page);
    const before = people.size;
    for (const r of results) if (!people.has(r.url)) people.set(r.url, r);
    console.log(`Page ${p}: ${results.length} results (${people.size} unique total)`);
    if (!results.length || people.size === before) break;
  }

  const all = [...people.values()];
  for (const [i, person] of all.entries()) {
    try {
      const { years, since } = await getExperience(page, person.url);
      person.experienceYears = years;
      person.workingSince = since;
    } catch (e) {
      person.experienceYears = null;
      console.log(`  could not read experience for ${person.url}: ${e.message}`);
    }
    console.log(`[${i + 1}/${all.length}] ${person.name} — ${person.experienceYears ?? '?'} yrs`);
  }

  const matches = all.filter((p) => p.experienceYears != null && p.experienceYears >= MIN_YEARS && p.experienceYears <= MAX_YEARS);

  fs.mkdirSync('output', { recursive: true });
  const slug = `${KEYWORDS}-${LOCATION}`.toLowerCase().replace(/[^a-z0-9]+/g, '-');
  fs.writeFileSync(path.join('output', `${slug}-all.csv`), toCsv(all));
  fs.writeFileSync(path.join('output', `${slug}-${MIN_YEARS}-${MAX_YEARS}yrs.csv`), toCsv(matches));
  fs.writeFileSync(path.join('output', `${slug}.json`), JSON.stringify({ all, matches }, null, 2));

  console.log(`\n${matches.length} of ${all.length} have ${MIN_YEARS}-${MAX_YEARS} yrs experience:`);
  for (const m of matches) console.log(`- ${m.name} | ${m.experienceYears} yrs | ${m.headline} | ${m.url}`);
} catch (e) {
  console.error(e);
  await page.screenshot({ path: 'output/search-error.png' }).catch(() => {});
  process.exitCode = 1;
} finally {
  await browser.close();
}
