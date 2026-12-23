// Public pages check (no account needed): landing, privacy, terms, 404 at desktop and mobile widths.
// Runs axe (WCAG 2.2 AA), watches for CSP violations and console errors, and saves full-page screenshots.
// Usage: node e2e/public-check.mjs   (env: E2E_BASE=http://localhost:5173, E2E_BROWSER=<edge/chrome path>)
import { createRequire } from 'node:module'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { resolve } from 'node:path'
import puppeteer from 'puppeteer-core'

const require = createRequire(import.meta.url)
const BASE = process.env.E2E_BASE ?? 'http://localhost:5173'
const BROWSER = process.env.E2E_BROWSER ?? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const OUT = resolve('e2e-output', 'public')
mkdirSync(OUT, { recursive: true })
const AXE_SOURCE = readFileSync(require.resolve('axe-core/axe.min.js'), 'utf8')

const results = []
const step = (name, ok, detail = '') => {
  results.push({ name, ok, detail })
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name}${detail ? ' — ' + detail : ''}`)
}

async function axe(page, name) {
  await page.evaluate(AXE_SOURCE)
  const violations = await page.evaluate(async () =>
    // eslint-disable-next-line no-undef
    (await axe.run(document, { runOnly: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'] })).violations
      .map((v) => ({ id: v.id, nodes: v.nodes.length, target: v.nodes[0]?.target })))
  step(`axe ${name}`, violations.length === 0, violations.map((v) => `${v.id}(${v.nodes}) ${JSON.stringify(v.target)}`).join(', '))
}

async function settle(page) {
  await page.evaluate(() => document.fonts.ready)
  // Let lazy images and the rise animation finish before capturing.
  await page.evaluate(() => Promise.all([...document.images].map((img) => img.complete || img.decode().catch(() => {}))))
  await new Promise((r) => setTimeout(r, 700))
}

const browser = await puppeteer.launch({
  executablePath: BROWSER, headless: true,
  args: ['--no-first-run', '--disable-gpu', '--disable-extensions', '--no-default-browser-check'],
})
try {
  const page = await browser.newPage()
  const problems = []
  page.on('console', (msg) => {
    if (msg.type() === 'error' || /Content Security Policy/i.test(msg.text())) problems.push(msg.text().slice(0, 200))
  })
  page.on('pageerror', (err) => problems.push(String(err).slice(0, 200)))

  for (const [width, label] of [[1440, 'desktop'], [390, 'mobile']]) {
    await page.setViewport({ width, height: 900, deviceScaleFactor: 1 })
    for (const [path, name] of [['/', 'landing'], ['/privacy', 'privacy'], ['/terms', 'terms'], ['/no-such-page', 'not-found']]) {
      await page.goto(`${BASE}${path}`, { waitUntil: 'networkidle0' })
      await settle(page)
      const h1 = await page.$eval('h1', (el) => el.textContent?.trim() ?? '').catch(() => '')
      step(`${name} ${label} has h1`, h1.length > 0, h1)
      await axe(page, `${name} ${label}`)
      await page.screenshot({ path: resolve(OUT, `${name}-${label}.png`), fullPage: true })
    }
  }

  // Hero image: responsive source chosen and loaded.
  await page.setViewport({ width: 1440, height: 900 })
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle0' })
  const hero = await page.$eval('img[alt*="white coat" i]', (img) => ({ src: img.currentSrc, ok: img.complete && img.naturalWidth > 0 }))
  step('hero image loaded', hero.ok, hero.src.split('/').pop())

  // Header CTAs point to auth routes; anchors scroll to sections.
  const hrefs = await page.$$eval('header a', (as) => as.map((a) => a.getAttribute('href')))
  step('header links to sign in and sign up', hrefs.includes('/login') && hrefs.includes('/signup'), hrefs.join(' '))
  await page.click('header a[href="/#privacy"]')
  await new Promise((r) => setTimeout(r, 600))
  const privacyTop = await page.$eval('#privacy', (el) => Math.round(el.getBoundingClientRect().top))
  step('anchor scrolls to privacy section', privacyTop < 200, `top=${privacyTop}`)

  // Mobile menu opens with keyboard, traps focus, closes with Escape.
  await page.setViewport({ width: 390, height: 844 })
  await page.goto(`${BASE}/`, { waitUntil: 'networkidle0' })
  await page.focus('button[aria-label="Open menu"]')
  await page.keyboard.press('Enter')
  await page.waitForSelector('dialog[open]', { visible: true, timeout: 5000 })
  const inDialog = await page.evaluate(() => !!document.activeElement?.closest('dialog[open]'))
  step('mobile menu opens and takes focus', inDialog)
  await page.keyboard.press('Escape')
  await page.waitForFunction(() => !document.querySelector('dialog[open]'), { timeout: 5000 }).then(
    () => step('mobile menu closes on Escape', true),
    () => step('mobile menu closes on Escape', false),
  )

  // Auth pages show the new logo linking home.
  await page.goto(`${BASE}/login`, { waitUntil: 'networkidle0' })
  const logoHref = await page.$eval('a[aria-label="CuraMind home"]', (a) => a.getAttribute('href')).catch(() => null)
  step('login logo links to landing', logoHref === '/', String(logoHref))

  // Hero fills the first screen (viewport minus the 72 px header) at desktop and mobile heights.
  // Desktop: exactly one screen (never taller) with all hero content visible; phones: at least one screen.
  for (const [width, height] of [[1920, 1080], [1536, 815], [1440, 900], [1366, 768], [1280, 720], [390, 844]]) {
    await page.setViewport({ width, height })
    await page.goto(`${BASE}/`, { waitUntil: 'networkidle0' })
    await settle(page)
    const hero = await page.$eval('section[aria-labelledby="hero-title"]', (el) => {
      const box = el.getBoundingClientRect()
      const bottoms = [...el.querySelectorAll('h1, p, a, dl, img')].map((n) => n.getBoundingClientRect().bottom)
      return { height: Math.round(box.height), contentBottom: Math.round(Math.max(...bottoms)), sectionBottom: Math.round(box.bottom) }
    })
    const target = height - 72
    const ok = width >= 1024
      ? Math.abs(hero.height - target) <= 1 && hero.contentBottom <= hero.sectionBottom + 1
      : hero.height >= target - 1
    step(`hero = one screen at ${width}x${height}`, ok, `hero=${hero.height}px target=${target}px content ends ${hero.contentBottom}/${hero.sectionBottom}`)
    if (width === 1536) await page.screenshot({ path: resolve(OUT, 'hero-1536x815.png') })
  }

  // Split-screen sign-in: accessible at both widths, brand panel only on desktop, password toggle works.
  for (const [width, label] of [[1440, 'desktop'], [390, 'mobile']]) {
    await page.setViewport({ width, height: 900 })
    await page.goto(`${BASE}/login`, { waitUntil: 'networkidle0' })
    await settle(page)
    await axe(page, `login ${label}`)
    const panelShown = await page.$eval('aside[aria-label="About CuraMind"]', (el) => getComputedStyle(el).display !== 'none')
    step(`brand panel ${label === 'desktop' ? 'shown' : 'hidden'} on ${label}`, panelShown === (label === 'desktop'))
    await page.screenshot({ path: resolve(OUT, `login-${label}.png`) })
  }
  await page.type('#password', 'secret-123')
  await page.click('button[aria-label="Show password"]')
  const shownType = await page.$eval('#password', (el) => el.type)
  await page.click('button[aria-label="Hide password"]')
  const hiddenType = await page.$eval('#password', (el) => el.type)
  step('password show/hide toggle', shownType === 'text' && hiddenType === 'password', `${shownType} → ${hiddenType}`)
  await page.goto(`${BASE}/signup`, { waitUntil: 'networkidle0' })
  await settle(page)
  await axe(page, 'signup mobile')

  step('no console errors or CSP violations', problems.length === 0, problems.join(' | '))
} finally {
  await browser.close()
}
writeFileSync(resolve(OUT, 'report.json'), JSON.stringify(results, null, 2))
const failed = results.filter((r) => !r.ok).length
console.log(`\n${results.length - failed}/${results.length} passed`)
process.exit(failed ? 1 : 0)
