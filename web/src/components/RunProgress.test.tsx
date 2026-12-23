import { act, cleanup, render, renderHook, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { RunStatus } from '../api/client'
import { StageSummary, stageDurations, useDisplayedStage } from './RunProgress'

const base = (over: Partial<RunStatus>): RunStatus => ({
  run_id: 'r', snapshot_hash: 'a'.repeat(64), stage_log: [], state: 'running', stage: 'preparing', revision: 1,
  top_k: 10, created_at: '2026-12-23T04:00:00.000Z', expires_at: '2026-12-24T04:00:00.000Z', saved: false, ...over,
} as RunStatus)

const finished = base({
  state: 'completed', stage: 'done',
  stage_log: [
    { stage: 'preparing', at: '2026-12-23T04:00:00.400Z' },
    { stage: 'searching', at: '2026-12-23T04:00:06.400Z' },
    { stage: 'ranking', at: '2026-12-23T04:00:07.200Z' },
    { stage: 'done', at: '2026-12-23T04:00:07.500Z' },
  ],
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('stage timeline', () => {
  it('computes real per-stage durations from the server timeline', () => {
    const d = stageDurations(finished)
    expect(d.queued).toBeCloseTo(0.4)
    expect(d.preparing).toBeCloseTo(6.0)
    expect(d.searching).toBeCloseTo(0.8)
    expect(d.ranking).toBeCloseTo(0.3)
  })

  it('summarises each stage with its measured time', () => {
    render(<StageSummary run={finished} />)
    expect(screen.getByText(/Preparing search 6.0 s/)).toBeTruthy()
    expect(screen.getByText(/Searching evidence 0.8 s/)).toBeTruthy()
    expect(screen.getByText(/Ranking 0.3 s/)).toBeTruthy()
  })

  it('shows no invented timings while nothing has happened yet', () => {
    const { container } = render(<StageSummary run={base({ state: 'queued', stage: 'queued' })} />)
    expect(container.textContent).toBe('')
  })
})

describe('useDisplayedStage', () => {
  it('steps through stages that finished between two polls instead of jumping to the end', () => {
    vi.useFakeTimers()
    const { result, rerender } = renderHook(({ run }) => useDisplayedStage(run), { initialProps: { run: base({ stage: 'preparing' }) } })
    expect(result.current.stage).toBe('preparing')
    rerender({ run: finished }) // next poll: already done
    expect(result.current.stage).toBe('preparing')
    expect(result.current.catchingUp).toBe(true)
    act(() => { vi.advanceTimersByTime(450) })
    expect(result.current.stage).toBe('searching')
    act(() => { vi.advanceTimersByTime(450) })
    expect(result.current.stage).toBe('ranking')
    act(() => { vi.advanceTimersByTime(450) })
    expect(result.current.stage).toBe('done')
    expect(result.current.catchingUp).toBe(false)
  })
})
