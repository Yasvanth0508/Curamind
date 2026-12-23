// Render a design mockup HTML file to a full-page PNG with the installed Edge (design review aid).
// Usage: node tools/render-mockup.mjs <input.html> <output.png> [width]
import { pathToFileURL } from 'node:url'
import { resolve } from 'node:path'
import puppeteer from 'puppeteer-core'

const [input, output, width = '1440'] = process.argv.slice(2)
const browser = await puppeteer.launch({
  executablePath: process.env.E2E_BROWSER ?? 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  headless: true, args: ['--no-first-run', '--disable-gpu'],
})
try {
  const page = await browser.newPage()
  await page.setViewport({ width: Number(width), height: 900, deviceScaleFactor: 1 })
  await page.goto(pathToFileURL(resolve(input)).href, { waitUntil: 'networkidle0' })
  await page.evaluate(() => document.fonts.ready)
  await page.screenshot({ path: resolve(output), fullPage: true })
  console.log('rendered', output)
} finally {
  await browser.close()
}
