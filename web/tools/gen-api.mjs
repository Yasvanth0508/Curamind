// Regenerate TypeScript API types from the FastAPI OpenAPI schema.
// --check fails when the committed schema.ts is out of date.
import { execFileSync } from 'node:child_process'
import { existsSync, readFileSync, writeFileSync, mkdtempSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { tmpdir } from 'node:os'
import openapiTS, { astToString } from 'openapi-typescript'

const root = resolve(import.meta.dirname, '..', '..')
const winPython = join(root, '.venv', 'Scripts', 'python.exe')
const python = process.env.CURAMIND_PYTHON ?? (existsSync(winPython) ? winPython : join(root, '.venv', 'bin', 'python'))
const schemaJson = execFileSync(python, ['-B', join(root, 'scripts', 'export_openapi.py')], { cwd: root, encoding: 'utf8' })
const header = '// Generated from the FastAPI OpenAPI schema. Run `npm run gen:api`; do not edit.\n'
const output = header + astToString(await openapiTS(JSON.parse(schemaJson)))
const target = resolve(import.meta.dirname, '..', 'src', 'api', 'schema.ts')

if (process.argv.includes('--check')) {
  const current = existsSync(target) ? readFileSync(target, 'utf8') : ''
  if (current !== output) {
    const tmp = join(mkdtempSync(join(tmpdir(), 'curamind-api-')), 'schema.ts')
    writeFileSync(tmp, output)
    console.error(`API types are out of date. Run: npm run gen:api (fresh copy: ${tmp})`)
    process.exit(1)
  }
  console.log('API types match the FastAPI schema.')
} else {
  writeFileSync(target, output)
  console.log(`Wrote ${target}`)
}
