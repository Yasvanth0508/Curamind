// Capture README screenshots of the core pages from a running CuraMind (signed in as a temporary account).
// Usage: E2E_EMAIL=… E2E_PASSWORD=… node tools/readme-shots.mjs [outDir]   (env E2E_BASE, E2E_BROWSER)
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import puppeteer from 'puppeteer-core'

const BASE = process.env.E2E_BASE ?? 'http://localhost:5173'
const BROWSER = process.env.E2E_BROWSER ?? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const OUT = resolve(process.argv[2] ?? 'readme-shots')
mkdirSync(OUT, { recursive: true })

const wait = (ms) => new Promise((r) => setTimeout(r, ms))
const textOnPage = (page, text, timeout = 30000) =>
  page.waitForFunction((t) => document.body.innerText.includes(t), { timeout }, text)
async function settle(page) {
  await page.evaluate(() => document.fonts.ready)
  await page.evaluate(() => Promise.all([...document.images].map((img) => img.complete || img.decode().catch(() => {}))))
  await wait(700)
}
async function shot(page, name, fullPage = false) {
  await settle(page)
  await page.screenshot({ path: resolve(OUT, `${name}.png`), fullPage })
  console.log('captured', name)
}

const browser = await puppeteer.launch({ executablePath: BROWSER, headless: true, args: ['--no-first-run', '--disable-gpu'] })
try {
  const page = await browser.newPage()
  await page.setViewport({ width: 1440, height: 900, deviceScaleFactor: 1 })

  // Public pages
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle0' })
  await shot(page, 'landing')
  await shot(page, 'landing-full', true)
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle0' })
  await shot(page, 'sign-in')

  // Sign in
  await page.type('input[type=email]', process.env.E2E_EMAIL)
  await page.type('input[type=password]', process.env.E2E_PASSWORD)
  await Promise.all([page.waitForFunction(() => location.pathname === '/app', { timeout: 30000 }), page.click('button[type=submit]')])

  // New patient (context entered once)
  await page.goto(`${BASE}/app/patients/new`, { waitUntil: 'networkidle0' })
  await page.type('::-p-aria(Case label)', '62M, stable angina post-PCI')
  await page.type('::-p-aria(Age)', '62')
  await page.select('::-p-aria(Sex / gender)', 'male')
  await page.type('::-p-aria(Height)', '172')
  await page.type('::-p-aria(Weight)', '84')
  await page.evaluate(() => [...document.querySelectorAll('button[aria-expanded]')].find((b) => b.textContent.includes('Medical history'))?.click())
  await page.type('::-p-aria([name="Medical history"][role="textbox"])', 'Type 2 diabetes; stable angina; PCI with drug-eluting stent 3 months ago')
  await textOnPage(page, 'BMI 28.4')
  await page.click('::-p-aria(Synthetic case — no real patient data)')
  await page.evaluate(() => window.scrollTo(0, 0))
  await shot(page, 'new-patient')
  await Promise.all([page.waitForFunction(() => /^\/app\/patients\/[0-9a-f-]{36}$/.test(location.pathname), { timeout: 30000 }),
    page.click('button[type=submit]')])
  await textOnPage(page, '62 y')

  // Session with two questions
  await Promise.all([page.waitForFunction(() => location.pathname.includes('/sessions/'), { timeout: 30000 }),
    page.click('::-p-aria([name="New session"][role="button"])')])
  await page.waitForSelector('#session-question')
  await page.type('#session-question', 'How long should dual antiplatelet therapy continue for this patient?')
  await page.keyboard.press('Enter')
  await textOnPage(page, 'ranked passages', 180000)
  await page.waitForFunction(() => !document.body.innerText.includes('Searching the evidence'), { timeout: 180000 })
  await page.type('#session-question', 'Is high-intensity statin therapy indicated?')
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => document.querySelectorAll('[aria-label="Questions"] > li').length === 2, { timeout: 30000 })
  await page.waitForFunction(() => !document.body.innerText.includes('Searching the evidence'), { timeout: 180000 })
  await page.evaluate(() => window.scrollTo(0, 0))
  await shot(page, 'patient-session')
  const sessionUrl = page.url()

  // Patient overview and patients list
  await page.goto(sessionUrl.replace(/\/sessions\/.*$/, ''), { waitUntil: 'networkidle0' })
  await shot(page, 'patient-overview')
  await page.goto(`${BASE}/app`, { waitUntil: 'networkidle0' })
  await shot(page, 'patients')

  // Results + evidence reader of the session's first question
  await page.goto(sessionUrl, { waitUntil: 'networkidle0' })
  await page.evaluate(() => [...document.querySelectorAll('a')].find((a) => a.textContent.includes('Open results'))?.click())
  await page.waitForFunction(() => location.pathname.startsWith('/app/runs/'), { timeout: 30000 })
  await page.waitForSelector('[aria-label="Ranked evidence"] li button', { timeout: 60000 })
  await shot(page, 'results')
  await page.click('[aria-label="Ranked evidence"] li button')
  await textOnPage(page, 'Why was this ranked here?')
  await page.evaluate(() => {
    window.scrollTo(0, 0)
    document.querySelector('#reader-title')?.closest('.lg\\:overflow-y-auto')?.scrollTo(0, 0)
  })
  await shot(page, 'evidence-reader')
  await page.click('::-p-aria([name="Bookmark"][role="button"])')
  await textOnPage(page, 'Bookmarked')
  await page.click('main ::-p-aria([name="Save"][role="button"])')
  await wait(800)
  // Dismiss notifications so they do not appear in later screenshots.
  await page.evaluate(() => document.querySelectorAll('[role="status"] button, [aria-label="Dismiss"]').forEach((b) => b.click()))
  await wait(6000)

  // Quick search with case context panel
  await page.goto(`${BASE}/app/search`, { waitUntil: 'networkidle0' })
  await shot(page, 'quick-search')
  await page.type('#question', 'What is the evidence for dual antiplatelet therapy duration after PCI?')
  await page.click('button[aria-controls="context-panel"]')
  await page.type('::-p-aria(Age)', '58')
  await shot(page, 'quick-search-context')

  // Saved searches and bookmarks
  await page.goto(`${BASE}/app/saved`, { waitUntil: 'networkidle0' })
  await textOnPage(page, 'dual antiplatelet')
  await shot(page, 'saved-searches')
  await page.goto(`${BASE}/app/bookmarks`, { waitUntil: 'networkidle0' })
  await textOnPage(page, 'bookmarked')
  await shot(page, 'bookmarks')

  // Mobile views
  await page.setViewport({ width: 390, height: 844, deviceScaleFactor: 2 })
  await page.goto(sessionUrl, { waitUntil: 'networkidle0' })
  await shot(page, 'mobile-session')
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle0' })
  await shot(page, 'mobile-landing')
} finally {
  await browser.close()
}
