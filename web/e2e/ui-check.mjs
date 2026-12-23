// Headless browser walkthrough of the CuraMind workspace (M4 acceptance aid).
// Requires: API (with fake or real auth), the web app served at BASE, and a signed-up test account.
// Usage: node e2e/ui-check.mjs [baseUrl] [outDir]
import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import puppeteer from 'puppeteer-core'

const require = createRequire(import.meta.url)
const BASE = process.argv[2] ?? 'http://localhost:5173'
const OUT = resolve(process.argv[3] ?? '../results/m4-ui')
const EMAIL = process.env.E2E_EMAIL ?? 'alice@example.org'
const PASSWORD = process.env.E2E_PASSWORD ?? 'correct-horse-1'
const BROWSER = process.env.E2E_BROWSER ?? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const AXE = require.resolve('axe-core/axe.min.js')
mkdirSync(OUT, { recursive: true })
rmSync(resolve(OUT, '.profile'), { recursive: true, force: true }) // always start signed out

const report = { steps: [], axe: {}, keyboard: {} }
const step = (name, ok, detail = '') => {
  report.steps.push({ name, ok, detail })
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${detail ? ' — ' + detail : ''}`)
}
const shot = (page, name) => page.screenshot({ path: `${OUT}/${name}.png`, fullPage: false })
const AXE_SOURCE = readFileSync(AXE, 'utf8')
const cspViolations = []
const watchCsp = (page) => page.on('console', (msg) => {
  if (/Content Security Policy/i.test(msg.text())) cspViolations.push(msg.text().slice(0, 200))
})
async function axe(page, name) {
  // Evaluated over DevTools (not a page script), so the app's strict CSP stays fully enforced.
  await page.evaluate(AXE_SOURCE)
  const result = await page.evaluate(async () =>
    // eslint-disable-next-line no-undef
    (await axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] })).violations
      .map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length, help: v.help, target: v.nodes[0]?.target })))
  report.axe[name] = result
  step(`axe ${name}`, result.length === 0, result.map((v) => `${v.id}(${v.nodes})`).join(', '))
}
const textOnPage = (page, text, timeout = 15000) =>
  page.waitForFunction((t) => document.body.innerText.includes(t), { timeout }, text)

const browser = await puppeteer.launch({
  executablePath: BROWSER, headless: true,
  args: ['--no-first-run', '--disable-gpu', '--disable-extensions', '--no-default-browser-check'],
  userDataDir: resolve(OUT, '.profile'),
  protocolTimeout: 120000,
})
try {
  const page = await browser.newPage()
  watchCsp(page)
  await page.setViewport({ width: 1280, height: 900 })

  // Login (protected route redirects; page must never be blank)
  await page.goto(`${BASE}/app`, { waitUntil: 'networkidle0' })
  step('protected route redirects to /login', page.url().includes('/login'), page.url())
  await shot(page, '01-login')
  await axe(page, 'login')
  await page.type('input[type=email]', EMAIL)
  await page.type('input[type=password]', PASSWORD)
  await Promise.all([page.waitForFunction(() => location.pathname === '/app', { timeout: 20000 }), page.click('button[type=submit]')])
  await page.waitForFunction(() => document.querySelector('h1')?.textContent?.trim() === 'Patients', { timeout: 15000 })
  step('signed in lands on patients', true)
  await shot(page, '02a-patients-empty')
  await axe(page, 'patients-empty')
  await page.goto(`${BASE}/app/search`, { waitUntil: 'networkidle0' })
  await page.waitForFunction(() => document.querySelector('h1')?.textContent?.trim() === 'Ask a clinical question', { timeout: 15000 })
  await shot(page, '02-workspace')
  await axe(page, 'workspace')

  // App shell v2: Ctrl K quick ask hands the question to the composer; sidebar collapses to icons and back.
  await page.keyboard.down('Control')
  await page.keyboard.press('k')
  await page.keyboard.up('Control')
  await page.waitForSelector('dialog[open] #quick-ask', { visible: true, timeout: 5000 })
  await page.type('#quick-ask', 'Statin intensity after acute coronary syndrome')
  await shot(page, '02b-quick-ask')
  await axe(page, 'quick-ask')
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => document.querySelector('#question')?.value === 'Statin intensity after acute coronary syndrome', { timeout: 5000 })
    .then(() => step('quick ask fills the composer', true), () => step('quick ask fills the composer', false))
  await page.evaluate(() => {
    const box = document.querySelector('#question')
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set
    setter.call(box, '')
    box.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await page.click('button[aria-label="Collapse sidebar"]')
  const collapsedWidth = await page.$eval('aside', (el) => Math.round(el.getBoundingClientRect().width))
  await shot(page, '02c-sidebar-collapsed')
  await axe(page, 'sidebar-collapsed')
  await page.click('button[aria-label="Expand sidebar"]')
  const expandedWidth = await page.$eval('aside', (el) => Math.round(el.getBoundingClientRect().width))
  step('sidebar collapses to icons and expands', collapsedWidth === 72 && expandedWidth === 248, `${collapsedWidth} → ${expandedWidth}`)
  // Fresh page so the keyboard checks below start from the top of the document.
  await page.goto(`${BASE}/app/search`, { waitUntil: 'networkidle0' })
  await page.waitForFunction(() => document.querySelector('h1')?.textContent?.trim() === 'Ask a clinical question', { timeout: 15000 })

  // Keyboard: skip link first, then reach the question box
  await page.keyboard.press('Tab')
  report.keyboard.first = await page.evaluate(() => document.activeElement?.textContent?.trim())
  step('first Tab reaches "Skip to content"', report.keyboard.first === 'Skip to content', report.keyboard.first)
  await page.keyboard.press('Enter')
  report.keyboard.afterSkip = await page.evaluate(() => location.hash)

  // Search with case context
  await page.type('#question', 'What is the evidence for dual antiplatelet therapy duration after PCI?')
  await page.click('button[aria-controls="context-panel"]')
  await page.type('::-p-aria(Age)', '62')
  await page.type('::-p-aria(Height)', '172')
  await page.type('::-p-aria(Weight)', '84')
  await textOnPage(page, 'BMI 28.4')
  step('BMI preview from /context/validate', true, 'BMI 28.4')
  await page.evaluate(() => [...document.querySelectorAll('button[aria-expanded]')].find((b) => b.textContent.includes('Medical history'))?.click())
  await page.type('::-p-aria([name="Medical history"][role="textbox"])', 'Type 2 diabetes; stable angina; PCI with drug-eluting stent 3 months ago')
  await page.type('::-p-aria(Weight)', '0') // 840 kg → inline error
  await textOnPage(page, 'Enter 2–400 kg')
  step('inline validation error shown', true)
  await shot(page, '03-context-panel')
  await axe(page, 'context-panel')
  await page.click('::-p-aria(Weight)', { clickCount: 3 })
  await page.type('::-p-aria(Weight)', '84')
  await page.click('::-p-aria(Synthetic case — no real patient data)')
  await Promise.all([page.waitForFunction(() => location.pathname.startsWith('/app/runs/'), { timeout: 20000 }),
    page.click('button[type=submit]')])
  const runUrl = page.url()
  step('submit navigates to run page', runUrl.includes('/app/runs/'), runUrl)

  // Watch the lanes from the first poll: they are driven by per-method server status.
  const laneStates = []
  for (let i = 0; i < 600; i++) {
    const state = await page.evaluate(() => ({
      lanes: [...document.querySelectorAll('[aria-label="Retrieval methods"] li')].map((li) => li.innerText.replace(/\s+/g, ' ')).join(' | '),
      done: document.body.innerText.includes('ranked passages'),
    }))
    if (state.lanes && laneStates.at(-1) !== state.lanes) laneStates.push(state.lanes)
    if (state.lanes && laneStates.length === 1 && i > 0 && !report.progressShot) {
      report.progressShot = true
      await shot(page, '04-progress')
      await axe(page, 'progress')
    }
    if (state.done) break
    await new Promise((r) => setTimeout(r, 150))
  }
  report.laneStates = laneStates
  step('lanes rendered while running', laneStates.length >= 1, laneStates.join('  →  ') || 'run finished before first poll')
  report.notes = laneStates.some((l) => /found|No match|Unavailable/.test(l))
    ? 'lanes showed per-method outcomes before completion'
    : 'run completed between polls; per-method lane updates are covered by tests/test_runs_live.py'
  // Refresh on a finished run resumes from the URL
  await page.reload({ waitUntil: 'domcontentloaded' })
  await textOnPage(page, 'ranked passages', 150000)
  step('results after refresh/resume', true)
  await shot(page, '05-results')
  const ranks = await page.evaluate(() => [...document.querySelectorAll('[aria-label="Ranked evidence"] li')].length)
  step('ranked cards listed', ranks > 0, `${ranks} cards`)

  // Reader via keyboard: focus first card, press Enter
  await page.focus('[aria-label="Ranked evidence"] li button')
  await page.keyboard.press('Enter')
  await textOnPage(page, 'Why was this ranked here?')
  // Focus moves once the passage detail has rendered; allow it a moment instead of sampling instantly.
  await page.waitForFunction(() => document.activeElement?.id === 'reader-title', { timeout: 3000 }).catch(() => {})
  report.keyboard.readerFocus = await page.evaluate(() => document.activeElement?.id)
  step('Enter on card opens reader and moves focus to it', report.keyboard.readerFocus === 'reader-title', report.keyboard.readerFocus)
  await page.click('::-p-text(Why was this ranked here?)')
  await textOnPage(page, 'Match to your question')
  const percent = await page.evaluate(() => /\d+(\.\d+)?\s?%/.test(document.querySelector('article [role=region]')?.innerText ?? 'missing'))
  step('ranking explanation shows no percentage scores', !percent)
  await shot(page, '06-reader-desktop')
  await axe(page, 'reader')

  // M5: bookmark from the reader, save the run, export matches the screen
  await page.click('::-p-aria([name="Bookmark"][role="button"])')
  await textOnPage(page, 'Bookmarked')
  step('bookmark from reader', true)
  await page.click('main ::-p-aria([name="Save"][role="button"])')
  await page.waitForFunction(() => [...document.querySelectorAll('main button[aria-pressed="true"]')].some((b) => b.textContent.trim() === 'Saved'), { timeout: 15000 })
  step('save run from header', true)
  const exportCheck = await page.evaluate(async () => {
    const shown = [...document.querySelectorAll('[aria-label="Ranked evidence"] li button')].map((b) => b.id.replace('card-', ''))
    const runId = location.pathname.split('/').pop()
    const json = await (await fetch(`/api/v1/runs/${runId}/export?format=json`)).json()
    const csv = await fetch(`/api/v1/runs/${runId}/export?format=csv`)
    return { shown, exported: json.results.map((r) => r.chunk_id), csvType: csv.headers.get('content-type'),
             csvDisposition: csv.headers.get('content-disposition') }
  })
  step('export order matches the screen', JSON.stringify(exportCheck.shown) === JSON.stringify(exportCheck.exported.slice(0, exportCheck.shown.length)),
    `${exportCheck.shown.length} shown / ${exportCheck.exported.length} exported`)
  step('CSV download headers', exportCheck.csvType.startsWith('text/csv') && exportCheck.csvDisposition.includes('attachment'), exportCheck.csvDisposition)

  // Mobile
  const mobile = await browser.newPage()
  watchCsp(mobile)
  await mobile.setViewport({ width: 390, height: 844, isMobile: true, hasTouch: true })
  await mobile.goto(runUrl, { waitUntil: 'networkidle0' })
  await textOnPage(mobile, 'ranked passages', 30000)
  await shot(mobile, '07-mobile-results')
  await mobile.click('[aria-label="Ranked evidence"] li button')
  await textOnPage(mobile, 'Back to results')
  const listHidden = await mobile.evaluate(() => getComputedStyle(document.querySelector('[aria-label="Ranked evidence"]')).display === 'none')
  step('mobile reader is a separate full-width view', listHidden)
  await shot(mobile, '08-mobile-reader')
  await axe(mobile, 'mobile-reader')
  await mobile.click('::-p-text(← Back to results)')
  await mobile.click('button[aria-label="Open navigation"]')
  await textOnPage(mobile, 'Saved searches')
  await shot(mobile, '09-mobile-drawer')
  await mobile.keyboard.press('Escape')

  // Design system preview (desktop tab back in front so it paints)
  await page.bringToFront()
  await page.goto(`${BASE}/app/design`, { waitUntil: 'networkidle0' })
  await textOnPage(page, 'All pairs pass')
  step('design page contrast check passes', true)
  await shot(page, '10-design')
  await axe(page, 'design')

  // M5: saved searches and bookmarks pages, destructive actions confirmed
  await page.goto(`${BASE}/app/saved`, { waitUntil: 'networkidle0' })
  await textOnPage(page, 'dual antiplatelet therapy')
  step('saved search listed with expiry', await page.evaluate(() => document.body.innerText.includes('expires in')))
  await shot(page, '11-saved')
  await axe(page, 'saved')
  await page.goto(`${BASE}/app/bookmarks`, { waitUntil: 'networkidle0' })
  await textOnPage(page, 'bookmarked')
  await shot(page, '12-bookmarks')
  await axe(page, 'bookmarks')
  await page.click('main ::-p-aria([name="Remove"][role="button"])')
  await page.waitForSelector('dialog[open]')
  await shot(page, '13-confirm-dialog')
  await page.click('dialog[open] ::-p-aria([name="Remove"][role="button"])')
  await textOnPage(page, 'No bookmarks yet')
  step('bookmark removed after confirmation', true)
  await page.goto(`${BASE}/app/saved`, { waitUntil: 'networkidle0' })
  await textOnPage(page, 'dual antiplatelet therapy')
  await page.click('main ::-p-aria([name="Delete"][role="button"])')
  await page.waitForSelector('dialog[open]')
  await page.click('dialog[open] ::-p-aria([name="Delete"][role="button"])')
  await textOnPage(page, 'No saved searches yet')
  step('search deleted after confirmation', true)
  await page.goto(runUrl, { waitUntil: 'networkidle0' })
  await textOnPage(page, 'Search not found')
  step('deleted search link shows not found', true)

  // Patient workspace: context entered once → session → several questions reuse it.
  await page.goto(`${BASE}/app/patients/new`, { waitUntil: 'networkidle0' })
  await page.type('::-p-aria(Case label)', 'E2E 62M, stable angina')
  await page.type('::-p-aria(Age)', '62')
  await page.evaluate(() => [...document.querySelectorAll('button[aria-expanded]')].find((b) => b.textContent.includes('Medical history'))?.click())
  await page.type('::-p-aria([name="Medical history"][role="textbox"])', 'Type 2 diabetes; PCI with drug-eluting stent 3 months ago')
  await page.click('::-p-aria(Synthetic case — no real patient data)')
  await shot(page, '14-new-patient')
  await axe(page, 'new-patient')
  await Promise.all([page.waitForFunction(() => /^\/app\/patients\/[0-9a-f-]{36}$/.test(location.pathname), { timeout: 20000 }),
    page.click('button[type=submit]')])
  await textOnPage(page, '62 y')
  step('patient created with its context', true, page.url())
  await axe(page, 'patient')
  await Promise.all([page.waitForFunction(() => location.pathname.includes('/sessions/'), { timeout: 20000 }),
    page.click('::-p-aria([name="New session"][role="button"])')])
  await page.waitForSelector('#session-question')
  await page.type('#session-question', 'How long should dual antiplatelet therapy continue for this patient?')
  await page.keyboard.press('Enter')
  await textOnPage(page, 'ranked passages', 150000)
  step('session question answered with the patient context', true)
  await shot(page, '15-session')
  await axe(page, 'session')
  await page.waitForFunction(() => !document.body.innerText.includes('Searching the evidence'), { timeout: 150000 })
  await page.type('#session-question', 'Is high-intensity statin therapy indicated?')
  await page.keyboard.press('Enter')
  await page.waitForFunction(() => document.querySelectorAll('[aria-label="Questions"] > li').length === 2, { timeout: 15000 })
  await page.waitForFunction(() => document.body.innerText.split('ranked passages').length - 1 >= 2 ||
    document.body.innerText.includes('No matching evidence'), { timeout: 150000 })
  step('second question in the same session', true)
  await page.evaluate(() => [...document.querySelectorAll('a')].find((a) => a.textContent.includes('Open results'))
    ?.scrollIntoView({ block: 'center' }))
  await Promise.all([page.waitForFunction(() => location.pathname.startsWith('/app/runs/'), { timeout: 15000 }),
    page.click('::-p-text(Open results)')])
  await page.waitForSelector('main a[href*="/sessions/"]', { timeout: 15000 })
  step('results link back to their session', true)
  await page.click('main a[href*="/sessions/"]')
  await page.waitForSelector('#session-question')
  await page.goto(`${BASE}/app`, { waitUntil: 'networkidle0' })
  await textOnPage(page, 'E2E 62M, stable angina')
  await shot(page, '16-patients')
  await axe(page, 'patients')
  step('patient listed with its session', true)

  // Sign out → back button shows nothing private
  await page.bringToFront()
  await page.goto(runUrl, { waitUntil: 'networkidle0' })
  await page.click('button[aria-haspopup="menu"]')
  await Promise.all([page.waitForFunction(() => location.pathname === '/login', { timeout: 15000 }), page.click('::-p-text(Sign out)')])
  await page.goBack({ waitUntil: 'networkidle0' })
  await page.waitForFunction(() => location.pathname === '/login', { timeout: 15000 })
  step('back after sign-out returns to /login', true)
  step('no Content-Security-Policy violations', cspViolations.length === 0, cspViolations.slice(0, 3).join(' | '))
} catch (error) {
  step('walkthrough', false, String(error?.message ?? error).slice(0, 300))
  // Evidence for diagnosing the failed step: where the browser was and what it showed.
  for (const open of await browser.pages()) {
    report.failure = { url: open.url() }
    await open.screenshot({ path: `${OUT}/zz-failure.png` }).catch(() => {})
  }
} finally {
  writeFileSync(`${OUT}/report.json`, JSON.stringify(report, null, 2))
  await browser.close()
}
const failed = report.steps.filter((s) => !s.ok).length
console.log(`${report.steps.length - failed}/${report.steps.length} checks passed`)
process.exit(failed ? 1 : 0)
