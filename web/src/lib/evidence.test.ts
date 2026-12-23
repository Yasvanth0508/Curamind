import { describe, expect, it } from 'vitest'
import { documentKind, excerpt, formatScore, stripLeadingRefs } from './evidence'

describe('excerpt', () => {
  it('returns short passages unchanged', () => {
    expect(excerpt('Aspirin reduces events.')).toEqual({ text: 'Aspirin reduces events.', truncated: false })
  })

  it('cuts only at sentence boundaries, so negations stay intact', () => {
    const passage = 'Statins reduce LDL cholesterol in most patients. ' +
      'However, routine use of the drug did not reduce mortality in patients over 80 years in this trial. ' +
      'Further studies are required before any recommendation can be made for this age group in clinical practice.'
    const short = excerpt(passage, 90)
    expect(short.truncated).toBe(true)
    expect(short.text).toBe('Statins reduce LDL cholesterol in most patients.')
    expect(short.text).not.toMatch(/did$|not$/)
    const longer = excerpt(passage, 160)
    expect(longer.text.endsWith('in this trial.')).toBe(true)
  })

  it('keeps at least one full sentence even when it is long', () => {
    const sentence = 'x'.repeat(400) + '.'
    expect(excerpt(sentence + ' Next.', 100).text).toBe(sentence)
  })
})

describe('documentKind', () => {
  it('labels consensus statements separately from guidelines', () => {
    expect(documentKind({ title: 'Expert Consensus for the Management of CCS', document_type: 'Clinical Guideline' }))
      .toEqual({ label: 'Expert consensus', consensus: true })
    expect(documentKind({ title: 'Guideline for Chronic Coronary Syndrome', document_type: 'Clinical Guideline' }))
      .toEqual({ label: 'Clinical Guideline', consensus: false })
  })
})

it('formats unknown scores as not available, never as zero or a percentage', () => {
  expect(formatScore(null)).toBe('Not available')
  expect(formatScore(0.8765)).toBe('0.88')
})

describe('stripLeadingRefs', () => {
  it('removes extraction reference markers before the first sentence', () => {
    expect(stripLeadingRefs('702,703 The ALPHEUS trial evaluated')).toBe('The ALPHEUS trial evaluated')
    expect(stripLeadingRefs('660 A year earlier, the trial')).toBe('A year earlier, the trial')
  })
  it('keeps real numbers and years', () => {
    expect(stripLeadingRefs('2025 ESC Guidelines recommend')).toBe('2025 ESC Guidelines recommend')
    expect(stripLeadingRefs('1,910 patients were randomized')).toBe('1,910 patients were randomized')
    expect(stripLeadingRefs('Dual antiplatelet therapy')).toBe('Dual antiplatelet therapy')
  })
})

describe('excerpt keeps the start of the passage', () => {
  it('does not drop text whose full stops are glued to reference numbers', () => {
    const text = 'The publication of ZEUS in 2016 demonstrated that drug-eluting stents were superior in patients at high bleeding risk.660 ' +
      'A year earlier, the LEADERS FREE trial had already introduced this new concept. ' + 'More detail follows here. '.repeat(20)
    const short = excerpt(text)
    expect(short.text.startsWith('The publication of ZEUS')).toBe(true)
    expect(short.truncated).toBe(true)
  })
})
