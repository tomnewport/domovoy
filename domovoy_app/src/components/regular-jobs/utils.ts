import type { GetSessionResponse } from '@/services/domovoy/usersV1'
import type { RegularJobDefinition } from '@/stores/regular-job'

export enum JobClassification {
  UNSCHEDULED = 'Unscheduled',
  FUTURE = 'Future',
  IN_HOME = 'In home',
  ASSIGNED = 'Assigned',
  OVERDUE = 'Overdue',
  PRIORITY = 'Priority',
  URGENT = 'Urgent'
}

// One-off jobs wear this icon wherever they're listed, so they stand out
// from the regular ones.
export const ONE_OFF_ICON = 'mdi-star-four-points'

export const isOneOff = (job: RegularJobDefinition) => job.kind === 'one_off'

// A one-off job is anyone's. It's coming up while it waits for another job
// or for its start date; after that it's ready, by priority and deadline.
function classifyOneOff(job: RegularJobDefinition) {
  const now = new Date()
  if (job.waiting_for) return JobClassification.FUTURE
  if (job.next_assigned_start_date && new Date(job.next_assigned_start_date) > now)
    return JobClassification.FUTURE
  const due = job.next_assigned_due_date ? new Date(job.next_assigned_due_date) : null
  if (due && due < now) return JobClassification.OVERDUE
  if (job.criticality === 'H') {
    const aDay = 24 * 60 * 60 * 1000
    return due && due.valueOf() - now.valueOf() < aDay
      ? JobClassification.URGENT
      : JobClassification.PRIORITY
  }
  return JobClassification.IN_HOME
}

export function getJobClassification(job: RegularJobDefinition, you: null | GetSessionResponse) {
  if (isOneOff(job)) return classifyOneOff(job)
  if (!job.next_assigned_due_date) return JobClassification.UNSCHEDULED
  const now = new Date()
  const due = new Date(job.next_assigned_due_date)
  const assigned = new Date(job.next_assigned_date || 0)
  const yours = you?.id === job.next_assigned_to

  const hoursSinceAssigned = (now.valueOf() - assigned.valueOf()) / (1000 * 60 * 60)
  const daysToDue = (due.valueOf() - now.valueOf()) / (1000 * 24 * 60 * 60)
  const remainingTime = daysToDue / job.open_for_days

  if (remainingTime > 1) return JobClassification.FUTURE
  if (hoursSinceAssigned < 12 && daysToDue > 1) return JobClassification.FUTURE
  if (hoursSinceAssigned < 1) return JobClassification.FUTURE

  if (job.criticality === 'H') {
    if (remainingTime < 0.2) return JobClassification.URGENT
    if (yours) return JobClassification.PRIORITY
  }

  if (daysToDue < 0) return JobClassification.OVERDUE

  if (yours) return JobClassification.ASSIGNED

  return JobClassification.IN_HOME
}

const DAY = 24 * 60 * 60 * 1000

// A job's cycle in days: the usual gap between its scheduled dates (from its
// rules, worked out by the server). A one-off job's is the time it was
// given, from its start (or when it was set up) to its deadline. Otherwise a
// week.
export function cycleDays(job: RegularJobDefinition): number {
  if (job.cycle_days) return job.cycle_days
  if (isOneOff(job) && job.next_assigned_due_date) {
    const from = job.next_assigned_start_date ?? job.next_assigned_date
    if (from) {
      const given =
        (new Date(job.next_assigned_due_date).valueOf() - new Date(from).valueOf()) / DAY
      if (given >= 1) return given
    }
  }
  return 7
}

// How many cycles past its due date a job is, or null if it isn't overdue.
// A weekly job a week late and a yearly job a year late are both 1.
export function cyclesLate(job: RegularJobDefinition, now = new Date()): number | null {
  if (!job.next_assigned_due_date) return null
  const late = (now.valueOf() - new Date(job.next_assigned_due_date).valueOf()) / DAY
  return late > 0 ? late / cycleDays(job) : null
}

// What to do first: overdue jobs, most cycles late first; then the rest by
// due date (soonest first, those with none last).
export function byPriority(a: RegularJobDefinition, b: RegularJobDefinition, now = new Date()) {
  const lateA = cyclesLate(a, now)
  const lateB = cyclesLate(b, now)
  if (lateA !== null || lateB !== null) return (lateB ?? -1) - (lateA ?? -1)
  const x = a.next_assigned_due_date
  const y = b.next_assigned_due_date
  if (!x || !y) return x ? -1 : y ? 1 : a.name.localeCompare(b.name)
  return x.localeCompare(y)
}

// "every day", "2× a week", "every week", "every 3 months", "every year".
export function describeCycle(days: number): string {
  if (days < 6) {
    const perWeek = Math.round(7 / days)
    return perWeek >= 7 ? 'every day' : `${perWeek}× a week`
  }
  if (days < 25) {
    const weeks = Math.round(days / 7)
    return weeks === 1 ? 'every week' : `every ${weeks} weeks`
  }
  if (days < 330) {
    const months = Math.round(days / 30.4)
    return months === 1 ? 'every month' : `every ${months} months`
  }
  const years = Math.round(days / 365)
  return years === 1 ? 'every year' : `every ${years} years`
}
