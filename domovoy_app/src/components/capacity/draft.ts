import { addDays, format, parseISO } from 'date-fns'
import type { components } from '@/services/domovoy/schema.d.ts'

type Schemas = components['schemas']
export type Commitment = Schemas['CommitmentSchema']
export type PartRequest = Schemas['PartRequest']
export type SlotLoad = Schemas['SlotLoad']
export type Question = Schemas['QuestionSchema']
export type PartPlan = Schemas['PartPlanSchema']
export type Decision = Schemas['DecisionRequest']
export type Preview = Schemas['PreviewSchema']

// A commitment as the editor holds it: plain fields, so the form can bind
// to them, turned into the API's shape only to preview or save.

export interface PhaseDraft {
  days: number
  weekdays: number[] // Monday is 0
  load: SlotLoad
}

export interface RepeatDraft {
  every: number
  unit: 'day' | 'week'
  ends: 'count' | 'until'
  count: number
  until: string
}

export interface PartDraft {
  key: number // for v-for; stable while editing
  id: number | null
  name: string
  start_date: string
  main: PhaseDraft
  preparation: PhaseDraft | null
  wrap_up: PhaseDraft | null
  repeat: RepeatDraft | null
}

export interface CommitmentDraft {
  id: number | null
  home_id: number | null
  name: string
  description: string
  status: 'confirmed' | 'tentative'
  tags: string[]
  parts: PartDraft[]
}

export const ALL_WEEKDAYS = [0, 1, 2, 3, 4, 5, 6]
export const WEEKDAY_LETTERS = ['M', 'T', 'W', 'T', 'F', 'S', 'S']
export const WEEKDAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

let nextKey = 1

export function newPhase(load = 100): PhaseDraft {
  return { days: 1, weekdays: [...ALL_WEEKDAYS], load: { morning: load, afternoon: load, evening: 0 } }
}

export function newRepeat(start: string): RepeatDraft {
  return {
    every: 1,
    unit: 'week',
    ends: 'count',
    count: 4,
    until: format(addDays(parseISO(start), 7 * 12), 'yyyy-MM-dd')
  }
}

export function newPart(start: string, name = 'Main'): PartDraft {
  return {
    key: nextKey++,
    id: null,
    name,
    start_date: start,
    main: newPhase(),
    preparation: null,
    wrap_up: null,
    repeat: null
  }
}

export function newDraft(homeId: number | null, start: string): CommitmentDraft {
  return {
    id: null,
    home_id: homeId,
    name: '',
    description: '',
    status: 'confirmed',
    tags: [],
    parts: [newPart(start)]
  }
}

function phaseDraft(phase: Schemas['Phase']): PhaseDraft {
  return { days: phase.days, weekdays: [...(phase.weekdays ?? ALL_WEEKDAYS)], load: { ...phase.load } }
}

export function fromCommitment(commitment: Commitment): CommitmentDraft {
  return {
    id: commitment.id,
    home_id: commitment.home_id,
    name: commitment.name,
    description: commitment.description,
    status: commitment.status,
    tags: [...commitment.tags],
    parts: commitment.parts.map((part) => ({
      key: nextKey++,
      id: part.id,
      name: part.name,
      start_date: part.start_date,
      main: phaseDraft(part.main),
      preparation: part.preparation ? phaseDraft(part.preparation) : null,
      wrap_up: part.wrap_up ? phaseDraft(part.wrap_up) : null,
      repeat: part.repeat
        ? {
            every: part.repeat.every,
            unit: part.repeat.unit,
            ends: part.repeat.count ? 'count' : 'until',
            count: part.repeat.count ?? 4,
            until: part.repeat.until ?? part.start_date
          }
        : null
    }))
  }
}

export function partRequests(draft: CommitmentDraft): PartRequest[] {
  return draft.parts.map((part) => ({
    id: part.id,
    name: part.name.trim() || 'Main',
    start_date: part.start_date,
    main: { ...part.main, weekdays: [...part.main.weekdays] },
    preparation: part.preparation,
    wrap_up: part.wrap_up,
    repeat: part.repeat
      ? {
          every: part.repeat.every,
          unit: part.repeat.unit,
          ...(part.repeat.ends === 'count'
            ? { count: part.repeat.count }
            : { until: part.repeat.until })
        }
      : null
  }))
}

/** What stops the draft being previewed or saved, in words; null if nothing. */
export function draftProblem(draft: CommitmentDraft): string | null {
  if (draft.home_id === null) return 'Choose a home'
  for (const part of draft.parts) {
    const label = draft.parts.length > 1 ? `${part.name || 'A part'}: ` : ''
    if (!part.start_date) return `${label}choose a start date`
    for (const phase of [part.main, part.preparation, part.wrap_up]) {
      if (!phase) continue
      if (!(phase.days >= 1 && phase.days <= 366)) return `${label}a length is 1 to 366 days`
      if (!phase.weekdays.length) return `${label}choose at least one day of the week`
    }
    if (part.repeat) {
      if (!(part.repeat.every >= 1)) return `${label}repeat at least every 1`
      if (part.repeat.ends === 'count' && !(part.repeat.count >= 1)) {
        return `${label}repeat at least once`
      }
      if (part.repeat.ends === 'until' && part.repeat.until < part.start_date) {
        return `${label}the pattern ends before it starts`
      }
    }
  }
  return null
}

/** The first reason in a 422 from Pydantic, or the server's message. */
export function validationMessage(error: unknown, fallback: string): string {
  const detail = (error as { detail?: unknown } | undefined)?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && typeof detail[0]?.msg === 'string') {
    return String(detail[0].msg).replace(/^Value error, /, '')
  }
  return fallback
}

export function questionKey(q: { part_id: number; index: number }): string {
  return `${q.part_id}:${q.index}`
}
