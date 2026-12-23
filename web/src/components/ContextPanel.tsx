import { X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api, ApiError, type ContextPreview, type PatientContext } from '../api/client'
import { Badge } from './ui/Badge'
import { Button } from './ui/Button'
import { Disclosure } from './ui/Disclosure'
import { Select, TextArea, TextInput } from './ui/Fields'

/** Flat form state. Empty string = unknown (never sent, never treated as "no"). */
export interface ContextForm {
  age: string
  gender: string
  height_cm: string
  weight_kg: string
  symptoms: string
  medical_history: string
  medication_history: string
  systolic_bp_mmhg: string
  diastolic_bp_mmhg: string
  heart_rate_bpm: string
  ldl_mg_dl: string
  hba1c_percent: string
  measurements_text: string
  diagnostic_findings: string
  smoking_status: string
  lifestyle_text: string
}

export const EMPTY_CONTEXT: ContextForm = {
  age: '', gender: '', height_cm: '', weight_kg: '', symptoms: '', medical_history: '', medication_history: '',
  systolic_bp_mmhg: '', diastolic_bp_mmhg: '', heart_rate_bpm: '', ldl_mg_dl: '', hba1c_percent: '',
  measurements_text: '', diagnostic_findings: '', smoking_status: '', lifestyle_text: '',
}

type NumericKey = 'age' | 'height_cm' | 'weight_kg' | 'systolic_bp_mmhg' | 'diastolic_bp_mmhg' | 'heart_rate_bpm' | 'ldl_mg_dl' | 'hba1c_percent'
const RANGES: Record<NumericKey, [number, number, string]> = {
  age: [0, 120, 'years'], height_cm: [50, 250, 'cm'], weight_kg: [2, 400, 'kg'],
  systolic_bp_mmhg: [60, 260, 'mmHg'], diastolic_bp_mmhg: [30, 160, 'mmHg'], heart_rate_bpm: [20, 250, 'bpm'],
  ldl_mg_dl: [10, 500, 'mg/dL'], hba1c_percent: [3, 20, '%'],
}

export const GROUPS = [
  { key: 'demographics', label: 'Demographics', fields: ['age', 'gender', 'height_cm', 'weight_kg'] },
  { key: 'symptoms', label: 'Symptoms', fields: ['symptoms'] },
  { key: 'medical_history', label: 'Medical history', fields: ['medical_history'] },
  { key: 'medication_history', label: 'Medication history', fields: ['medication_history'] },
  { key: 'clinical_measurements', label: 'Clinical measurements',
    fields: ['systolic_bp_mmhg', 'diastolic_bp_mmhg', 'heart_rate_bpm', 'ldl_mg_dl', 'hba1c_percent', 'measurements_text'] },
  { key: 'diagnostic_findings', label: 'Diagnostic findings', fields: ['diagnostic_findings'] },
  { key: 'lifestyle_and_risk_factors', label: 'Lifestyle and risk factors', fields: ['smoking_status', 'lifestyle_text'] },
] as const

export function filledGroups(form: ContextForm): string[] {
  return GROUPS.filter((g) => g.fields.some((f) => form[f as keyof ContextForm].trim() !== '')).map((g) => g.label)
}

/** Client-side range checks; the server re-validates everything. */
export function contextErrors(form: ContextForm): Record<string, string> {
  const errors: Record<string, string> = {}
  for (const [key, [min, max, unit]] of Object.entries(RANGES) as [NumericKey, [number, number, string]][]) {
    const raw = form[key].trim()
    if (!raw) continue
    const value = Number(raw)
    if (!Number.isFinite(value)) errors[key] = 'Enter a number'
    else if (value < min || value > max) errors[key] = `Enter ${min}–${max} ${unit}`
    else if (key === 'age' && !Number.isInteger(value)) errors[key] = 'Enter whole years'
  }
  return errors
}

const num = (v: string) => (v.trim() === '' ? undefined : Number(v))
const text = (v: string) => (v.trim() === '' ? undefined : v.trim())

function category(textValue?: string, attributes?: Record<string, unknown>) {
  const attrs = Object.fromEntries(Object.entries(attributes ?? {}).filter(([, v]) => v !== undefined))
  if (!textValue && Object.keys(attrs).length === 0) return undefined
  return { ...(textValue ? { text: textValue } : {}), ...(Object.keys(attrs).length ? { attributes: attrs } : {}) }
}

/** Build the API payload, or null when every group is unknown (general search). */
export function toPatientContext(form: ContextForm): PatientContext | null {
  const demographics = Object.fromEntries(Object.entries({
    age: num(form.age), gender: text(form.gender), height_cm: num(form.height_cm), weight_kg: num(form.weight_kg),
  }).filter(([, v]) => v !== undefined))
  const context: Record<string, unknown> = {
    ...(Object.keys(demographics).length ? { demographics } : {}),
    symptoms: category(text(form.symptoms)),
    medical_history: category(text(form.medical_history)),
    medication_history: category(text(form.medication_history)),
    clinical_measurements: category(text(form.measurements_text), {
      systolic_bp_mmhg: num(form.systolic_bp_mmhg), diastolic_bp_mmhg: num(form.diastolic_bp_mmhg),
      heart_rate_bpm: num(form.heart_rate_bpm), ldl_mg_dl: num(form.ldl_mg_dl), hba1c_percent: num(form.hba1c_percent),
    }),
    diagnostic_findings: category(text(form.diagnostic_findings)),
    lifestyle_and_risk_factors: category(text(form.lifestyle_text), { smoking_status: text(form.smoking_status) }),
  }
  const cleaned = Object.fromEntries(Object.entries(context).filter(([, v]) => v !== undefined))
  return Object.keys(cleaned).length ? (cleaned as PatientContext) : null
}

type Stored = Record<string, any> // eslint-disable-line @typescript-eslint/no-explicit-any
const str = (value: unknown) => (value === undefined || value === null ? '' : String(value))

/** Inverse of toPatientContext: fills the form from a stored patient context (for editing). */
export function fromPatientContext(context: Stored | null | undefined): ContextForm {
  const c = context ?? {}
  const d = c.demographics ?? {}
  const m = c.clinical_measurements ?? {}
  const l = c.lifestyle_and_risk_factors ?? {}
  return {
    ...EMPTY_CONTEXT,
    age: str(d.age), gender: str(d.gender), height_cm: str(d.height_cm), weight_kg: str(d.weight_kg),
    symptoms: str(c.symptoms?.text), medical_history: str(c.medical_history?.text),
    medication_history: str(c.medication_history?.text),
    systolic_bp_mmhg: str(m.attributes?.systolic_bp_mmhg), diastolic_bp_mmhg: str(m.attributes?.diastolic_bp_mmhg),
    heart_rate_bpm: str(m.attributes?.heart_rate_bpm), ldl_mg_dl: str(m.attributes?.ldl_mg_dl),
    hba1c_percent: str(m.attributes?.hba1c_percent), measurements_text: str(m.text),
    diagnostic_findings: str(c.diagnostic_findings?.text),
    smoking_status: str(l.attributes?.smoking_status), lifestyle_text: str(l.text),
  }
}

/** Short chips describing a stored context, e.g. ["62 y", "Male", "Hx: type 2 diabetes…"]. */
export function contextChips(context: Stored | null | undefined): string[] {
  const form = fromPatientContext(context)
  const chips: string[] = []
  if (form.age) chips.push(`${form.age} y`)
  if (form.gender) chips.push(form.gender.charAt(0).toUpperCase() + form.gender.slice(1))
  if (form.height_cm && form.weight_kg) {
    const bmi = Number(form.weight_kg) / (Number(form.height_cm) / 100) ** 2
    if (Number.isFinite(bmi)) chips.push(`BMI ${bmi.toFixed(1)}`)
  }
  const clip = (label: string, value: string) => (value ? chips.push(`${label}: ${value.length > 40 ? value.slice(0, 40) + '…' : value}`) : 0)
  clip('Symptoms', form.symptoms)
  clip('History', form.medical_history)
  clip('Meds', form.medication_history)
  if (form.ldl_mg_dl) chips.push(`LDL ${form.ldl_mg_dl} mg/dL`)
  const smoking: Record<string, string> = { never: 'Never smoked', former: 'Former smoker', current: 'Current smoker' }
  if (form.smoking_status) chips.push(smoking[form.smoking_status] ?? form.smoking_status)
  return chips
}

/** Maps server field paths (e.g. "patient_context.demographics.age") onto form fields. */
export function serverFieldErrors(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError)) return {}
  const out: Record<string, string> = {}
  for (const path of error.body.fields) {
    const leaf = path.replace(/^patient_context\./, '').split('.').pop() ?? ''
    if (leaf in EMPTY_CONTEXT) out[leaf] = 'Check this value'
  }
  return out
}

interface Props {
  form: ContextForm
  onChange: (form: ContextForm) => void
  errors: Record<string, string>
  onClose?: () => void
}

export function ContextPanel({ form, onChange, errors, onClose }: Props) {
  const set = (key: keyof ContextForm) => (e: { target: { value: string } }) => onChange({ ...form, [key]: e.target.value })
  const [preview, setPreview] = useState<ContextPreview | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)

  // BMI preview from the server (only when both measures are valid).
  useEffect(() => {
    setPreview(null)
    setPreviewError(null)
    const local = contextErrors(form)
    if (!form.height_cm || !form.weight_kg || local.height_cm || local.weight_kg) return
    const timer = window.setTimeout(() => {
      api.validateContext({ demographics: { height_cm: Number(form.height_cm), weight_kg: Number(form.weight_kg) } })
        .then(setPreview)
        .catch((e) => setPreviewError(e instanceof ApiError ? e.message : 'Preview unavailable'))
    }, 400)
    return () => window.clearTimeout(timer)
  }, [form.height_cm, form.weight_kg]) // eslint-disable-line react-hooks/exhaustive-deps

  const groupSummary = (fields: readonly string[]) => {
    const n = fields.filter((f) => form[f as keyof ContextForm].trim() !== '').length
    return n ? <Badge tone="brand">{n} added</Badge> : null
  }
  const numberField = (key: NumericKey, label: string) => (
    <TextInput label={label} inputMode="decimal" value={form[key]} onChange={set(key)} placeholder="Unknown"
      suffix={RANGES[key][2]} error={errors[key]} />
  )

  return (
    <div className="overflow-hidden rounded-2xl border border-border bg-white shadow-card">
      <div className="flex items-center gap-2 border-b border-border px-4 py-3">
        <h2 className="text-[15px] font-semibold text-navy-950">Case context</h2>
        <span className="text-xs text-muted">Optional</span>
        <Button variant="ghost" size="sm" className="ml-auto" onClick={() => onChange(EMPTY_CONTEXT)}>Clear</Button>
        {onClose && (
          <button type="button" onClick={onClose} aria-label="Close case context"
            className="grid h-9 w-9 place-items-center rounded-lg text-muted hover:bg-subtle hover:text-navy-950">
            <X size={18} aria-hidden="true" />
          </button>
        )}
      </div>
      <Disclosure title="Demographics" summary={groupSummary(GROUPS[0].fields)} defaultOpen>
        <div className="grid gap-4 sm:grid-cols-2">
          {numberField('age', 'Age')}
          <Select label="Sex / gender" value={form.gender} onChange={set('gender')}>
            <option value="">Unknown</option>
            <option value="female">Female</option>
            <option value="male">Male</option>
            <option value="other">Other</option>
          </Select>
          {numberField('height_cm', 'Height')}
          {numberField('weight_kg', 'Weight')}
        </div>
        <p className="mt-3 text-sm text-muted" role="status">
          {preview?.bmi != null ? <>BMI <strong className="text-navy-950">{preview.bmi.toFixed(1)}</strong> kg/m²</>
            : previewError ?? null}
        </p>
      </Disclosure>
      <Disclosure title="Symptoms" summary={groupSummary(GROUPS[1].fields)}>
        <TextArea label="Symptoms" hideLabel rows={2} value={form.symptoms} onChange={set('symptoms')} maxLength={1000}
          placeholder="e.g. exertional chest pain for 3 months, relieved by rest" />
      </Disclosure>
      <Disclosure title="Medical history" summary={groupSummary(GROUPS[2].fields)}>
        <TextArea label="Medical history" hideLabel rows={2} value={form.medical_history} onChange={set('medical_history')} maxLength={1000}
          placeholder="e.g. type 2 diabetes, hypertension, prior MI" />
      </Disclosure>
      <Disclosure title="Medication history" summary={groupSummary(GROUPS[3].fields)}>
        <TextArea label="Current or past medication" rows={2} value={form.medication_history} onChange={set('medication_history')} maxLength={1000}
          placeholder="e.g. aspirin 75 mg, atorvastatin 40 mg" />
      </Disclosure>
      <Disclosure title="Clinical measurements" summary={groupSummary(GROUPS[4].fields)}>
        <div className="grid gap-4 sm:grid-cols-2">
          {numberField('systolic_bp_mmhg', 'Systolic blood pressure')}
          {numberField('diastolic_bp_mmhg', 'Diastolic blood pressure')}
          {numberField('heart_rate_bpm', 'Heart rate')}
          {numberField('ldl_mg_dl', 'LDL cholesterol')}
          {numberField('hba1c_percent', 'HbA1c')}
        </div>
        <div className="mt-4">
          <TextArea label="Other measurements" rows={2} value={form.measurements_text} onChange={set('measurements_text')} maxLength={1000} placeholder="Unknown" />
        </div>
      </Disclosure>
      <Disclosure title="Diagnostic findings" summary={groupSummary(GROUPS[5].fields)}>
        <TextArea label="Diagnostic findings" hideLabel rows={2} value={form.diagnostic_findings} onChange={set('diagnostic_findings')} maxLength={1000}
          placeholder="e.g. ECG ST depression on exercise; LVEF 45%" />
      </Disclosure>
      <Disclosure title="Lifestyle and risk factors" summary={groupSummary(GROUPS[6].fields)}>
        <div className="grid gap-4 sm:grid-cols-2">
          <Select label="Smoking" value={form.smoking_status} onChange={set('smoking_status')}>
            <option value="">Unknown</option>
            <option value="never">Never smoked</option>
            <option value="former">Former smoker</option>
            <option value="current">Current smoker</option>
          </Select>
        </div>
        <div className="mt-4">
          <TextArea label="Other lifestyle or risk factors" rows={2} value={form.lifestyle_text} onChange={set('lifestyle_text')} maxLength={1000}
            placeholder="e.g. sedentary, family history of premature CAD" />
        </div>
      </Disclosure>
      <p className="border-t border-border px-4 py-3 text-xs text-muted">No names, IDs or birth dates. Blank means unknown.</p>
    </div>
  )
}
