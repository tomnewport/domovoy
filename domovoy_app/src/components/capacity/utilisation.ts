import type { components } from '@/services/domovoy/schema.d.ts'

export type DayLoad = components['schemas']['DayLoadSchema']
export type WeekLoad = components['schemas']['WeekLoadSchema']
export type Bar = components['schemas']['BarSchema']
export type CommitmentSummary = components['schemas']['CommitmentSummarySchema']
export type DayCapacity = components['schemas']['DayCapacity']
export type Person = components['schemas']['PersonSchema']
export type Milestone = components['schemas']['MilestoneSchema']
export type MilestoneReview = components['schemas']['MilestoneReview']

/** A draft being edited, as the calendar shows it: the load of the person
 * shown with the draft in place, from `start` to `end`, and its bars. */
export interface Ghost {
  start: string
  end: string
  days: Map<string, DayLoad>
  weeks: Map<string, WeekLoad> // by Monday
  bars: Bar[]
  commitmentId: number | null // the commitment it replaces, if any
  name: string
  tentative: boolean
}

export const SLOTS = ['morning', 'afternoon', 'evening'] as const
export type SlotName = (typeof SLOTS)[number]
export const SLOT_TITLES: Record<SlotName, string> = {
  morning: 'Morning',
  afternoon: 'Afternoon',
  evening: 'Evening'
}

// Utilisation: load as a share of normal capacity. Up to 80% is fine, up
// to 100% is full, beyond is over (docs/CAPACITY.md). Load in a slot with no
// normal capacity is out of hours, and counts as over.
export const FULL_FROM = 80
export const OVER_FROM = 100

export type Level = 'free' | 'off' | 'good' | 'warning' | 'critical'

// Status colours, never used for anything else here. Checked for colour-blind
// separation on the app's dark background (#00273a); Vuetify's own success
// and warning greens and oranges are too close for protanopes. Colour is
// never alone: the week figures, the day card and the table say it in words.
export const STATUS_COLORS = {
  good: '#0aac23',
  warning: '#fbb315',
  critical: '#dc3c3d'
} as const

/** Load as % of normal capacity: Infinity for load outside normal hours,
 * null where there's neither. */
export function utilisation(load: number, normal: number): number | null {
  if (normal === 0) return load > 0 ? Infinity : null
  return (100 * load) / normal
}

export function levelOf(load: number, normal: number): Level {
  const u = utilisation(load, normal)
  if (u === null) return 'off'
  if (u === 0) return 'free'
  if (u > OVER_FROM) return 'critical'
  if (u > FULL_FROM) return 'warning'
  return 'good'
}

export interface SlotView {
  slot: SlotName
  normal: number
  confirmed: number
  tentative: number
  level: Level // confirmed work only
  withTentative: Level
}

export function slotViews(normal: DayCapacity, load: DayLoad | undefined): SlotView[] {
  return SLOTS.map((slot) => {
    const confirmed = load?.confirmed[slot] ?? 0
    const tentative = load?.tentative[slot] ?? 0
    return {
      slot,
      normal: normal[slot],
      confirmed,
      tentative,
      level: levelOf(confirmed, normal[slot]),
      withTentative: levelOf(confirmed + tentative, normal[slot])
    }
  })
}

function fill(level: Level, load: number, normal: number): string {
  if (level === 'off') return 'transparent'
  if (level === 'free') return 'rgba(255, 255, 255, 0.09)'
  if (level === 'good') {
    // Light load is fainter, so a quiet week reads as quiet.
    const share = Math.min(load / normal / (FULL_FROM / 100), 1)
    return `color-mix(in srgb, ${STATUS_COLORS.good} ${Math.round(35 + 65 * share)}%, transparent)`
  }
  return STATUS_COLORS[level]
}

/** A slot's fill: its confirmed level, with tentative load hatched over it
 * in the colour it would make. */
export function slotStyle(view: SlotView): Record<string, string> {
  const style: Record<string, string> = {
    backgroundColor: fill(view.level, view.confirmed, view.normal)
  }
  if (view.tentative > 0) {
    const over = fill(view.withTentative, view.confirmed + view.tentative, view.normal)
    style.backgroundImage = `repeating-linear-gradient(135deg, ${over} 0 2px, transparent 2px 5px)`
  }
  return style
}

export function percentText(load: number, normal: number): string {
  const u = utilisation(load, normal)
  if (u === null) return 'not normally available'
  if (u === Infinity) return `${load}% out of hours`
  return `${Math.round(u)}%`
}

export interface WeekStatus {
  level: Level
  icon: string | null
  label: string // the status in words, beside its icon
  text: string // the figure
  description: string // everything, for screen readers and the tooltip
}

/** A week in words, for its figure beside the row. */
export function weekStatus(week: WeekLoad | undefined): WeekStatus {
  if (!week || week.with_tentative === null) {
    return week?.out_of_hours
      ? {
          level: 'critical',
          icon: 'mdi-alert-octagon',
          label: 'Out of hours',
          text: '—',
          description: 'Work out of hours'
        }
      : { level: 'off', icon: null, label: '', text: '', description: 'No normal capacity' }
  }
  const confirmed = week.confirmed ?? 0
  const peak = week.busiest_day_confirmed ?? 0
  const level: Level =
    confirmed > OVER_FROM || peak > OVER_FROM || week.out_of_hours
      ? 'critical'
      : confirmed > FULL_FROM
        ? 'warning'
        : confirmed > 0
          ? 'good'
          : 'free'
  const notes = [`${confirmed}% confirmed`]
  if (week.with_tentative !== confirmed) notes.push(`${week.with_tentative}% with tentative`)
  if (peak > OVER_FROM) notes.push(`busiest day ${peak}%`)
  if (week.out_of_hours) notes.push('work out of hours')
  if (week.at_risk) notes.push('over capacity if tentative work goes ahead')
  const label = week.at_risk
    ? 'At risk'
    : confirmed > OVER_FROM || peak > OVER_FROM
      ? 'Over capacity'
      : week.out_of_hours
        ? 'Out of hours'
        : level === 'warning'
          ? 'Nearly full'
          : ''
  return {
    level,
    label,
    icon: week.at_risk
      ? 'mdi-help-circle-outline'
      : level === 'critical'
        ? 'mdi-alert-octagon'
        : level === 'warning'
          ? 'mdi-alert'
          : null,
    text: `${confirmed}%`,
    description: notes.join(', ')
  }
}

export interface MilestoneStatus {
  title: string
  icon: string
  color: string | undefined
}

/** How a milestone stands, in words, an icon and (as well) a colour. */
export function milestoneStatus(milestone: Milestone, today: string): MilestoneStatus {
  if (milestone.review === 'on_track') {
    return { title: 'On track', icon: 'mdi-check-circle', color: STATUS_COLORS.good }
  }
  if (milestone.review === 'needs_change') {
    return { title: 'Needs change', icon: 'mdi-alert', color: STATUS_COLORS.warning }
  }
  if (milestone.due_date < today) {
    return { title: 'Overdue for review', icon: 'mdi-flag', color: STATUS_COLORS.critical }
  }
  return { title: 'Not yet reviewed', icon: 'mdi-flag-outline', color: undefined }
}

// Shared free time (overlap or union of several people). A one-hue ramp,
// darker for a little free time, lighter for more: some, half or more, and
// all of what is normally available. Checked as an ordered ramp against the
// dark background; never on screen with the status colours.
export type FreeDay = components['schemas']['FreeDaySchema']
export type FreeWeek = components['schemas']['FreeWeekSchema']
export type FreeMode = components['schemas']['Mode']
export const FREE_COLORS = ['#1b64be', '#338ced', '#84b9f3'] as const
export const FREE_TITLES = ['Some free', 'Half or more free', 'All free'] as const

export interface FreeLoad {
  mode: FreeMode
  people: number[]
  days: Map<string, FreeDay>
  weeks: Map<string, FreeWeek>
}

export interface FreeSlotView {
  slot: SlotName
  normal: number
  free: number
  maybe: number // more, if tentative work doesn't happen
  count: number // people with some free capacity
  level: number // 0 for none, then an index into FREE_COLORS + 1
}

function freeLevel(free: number, normal: number): number {
  if (free <= 0 || normal <= 0) return 0
  const share = free / normal
  return share >= 1 ? 3 : share >= 0.5 ? 2 : 1
}

export function freeViews(day: FreeDay | undefined): FreeSlotView[] {
  return SLOTS.map((slot) => {
    const normal = day?.normal[slot] ?? 0
    const free = day?.free[slot] ?? 0
    const maybe = day?.maybe[slot] ?? 0
    return { slot, normal, free, maybe, count: day?.count[slot] ?? 0, level: freeLevel(free, normal) }
  })
}

const freeFill = (level: number) =>
  level ? FREE_COLORS[level - 1] : 'rgba(255, 255, 255, 0.09)'

/** A slot's fill by how much is free, with what tentative work holds back
 * hatched in the colour it would make. */
export function freeStyle(view: FreeSlotView): Record<string, string> {
  if (view.normal <= 0) return { backgroundColor: 'transparent' }
  const style: Record<string, string> = { backgroundColor: freeFill(view.level) }
  if (view.maybe > 0) {
    const over = freeFill(freeLevel(view.free + view.maybe, view.normal))
    style.backgroundImage = `repeating-linear-gradient(135deg, ${over} 0 2px, transparent 2px 5px)`
  }
  return style
}

export function freeText(view: FreeSlotView, mode: FreeMode, people: number): string {
  if (view.normal <= 0) return 'not normally available'
  const maybe = view.maybe ? `, ${view.free + view.maybe}% if tentative work falls through` : ''
  if (mode === 'overlap') {
    return view.free ? `${view.free}% free for all${maybe}` : `not free for all${maybe}`
  }
  return `${view.free}% free, ${view.count} of ${people} people${maybe}`
}
