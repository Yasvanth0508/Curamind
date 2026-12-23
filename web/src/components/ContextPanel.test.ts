import { describe, expect, it } from 'vitest'
import { ApiError } from '../api/client'
import { contextChips, contextErrors, EMPTY_CONTEXT, filledGroups, fromPatientContext, serverFieldErrors, toPatientContext } from './ContextPanel'

describe('patient context form', () => {
  it('treats an empty form as a general search (null context)', () => {
    expect(toPatientContext(EMPTY_CONTEXT)).toBeNull()
    expect(filledGroups(EMPTY_CONTEXT)).toEqual([])
  })

  it('sends only what was entered; unknown is omitted, not "no"', () => {
    const payload = toPatientContext({ ...EMPTY_CONTEXT, age: '62', height_cm: '172', weight_kg: '84', medical_history: ' Type 2 diabetes ', smoking_status: 'former' })
    expect(payload).toEqual({
      demographics: { age: 62, height_cm: 172, weight_kg: 84 },
      medical_history: { text: 'Type 2 diabetes' },
      lifestyle_and_risk_factors: { attributes: { smoking_status: 'former' } },
    })
  })

  it('validates ranges and whole-year ages', () => {
    const errors = contextErrors({ ...EMPTY_CONTEXT, age: '62.5', weight_kg: '840', ldl_mg_dl: 'abc', height_cm: '172' })
    expect(errors).toEqual({ age: 'Enter whole years', weight_kg: 'Enter 2–400 kg', ldl_mg_dl: 'Enter a number' })
  })

  it('maps server field paths to form fields', () => {
    const error = new ApiError(422, { code: 'INVALID_REQUEST', message: 'x', fields: ['patient_context.demographics.age'], retryable: false, request_id: '' })
    expect(serverFieldErrors(error)).toEqual({ age: 'Check this value' })
  })
})

describe('stored patient context', () => {
  it('round-trips form → stored context → form (as the server stores it)', () => {
    const form = { ...EMPTY_CONTEXT, age: '62', gender: 'male', height_cm: '172', weight_kg: '84',
      medical_history: 'type 2 diabetes', ldl_mg_dl: '130', measurements_text: 'BP stable', smoking_status: 'former' }
    const sent = toPatientContext(form) as Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
    // The server adds empty defaults (e.g. additional_attributes, empty groups, missing_* lists).
    const stored = { ...sent, demographics: { ...sent.demographics, additional_attributes: {} }, symptoms: {},
      missing_categories: [], missing_fields: [] }
    expect(fromPatientContext(stored)).toEqual(form)
  })

  it('summarises a stored context as short chips', () => {
    const chips = contextChips({ demographics: { age: 62, gender: 'male', height_cm: 172, weight_kg: 84 },
      medical_history: { text: 'type 2 diabetes' }, lifestyle_and_risk_factors: { attributes: { smoking_status: 'former' } } })
    expect(chips).toEqual(['62 y', 'Male', 'BMI 28.4', 'History: type 2 diabetes', 'Former smoker'])
  })
})
