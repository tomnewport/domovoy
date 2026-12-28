import { differenceInCalendarDays, format } from 'date-fns'
import type { JobPace } from '@/services/domovoy/stats'

// How a job keeps to its schedule, for the home's job list: the share of its
// scheduled times it was done, with a status that's always an icon and a word.

export interface PaceSummary {
  // Done as a percentage of scheduled; null when none were scheduled.
  percent: number | null
  text: string // "25% of schedule"
  detail: string // "done 13 of 52 times in the past year"
  icon: string
  color: 'error' | 'warning' | 'success' | undefined
}

// Null for a job with nothing to compare (no rules, or never done).
export function summarisePace(pace: JobPace, today = new Date()): PaceSummary | null {
  if (pace.since == null || pace.intended == null || pace.done == null) return null
  const since = new Date(pace.since)
  const period =
    differenceInCalendarDays(today, since) >= 360
      ? 'in the past year'
      : // Non-breaking spaces: a date shouldn't wrap across lines.
        `since ${format(since, 'd MMM yyyy').replace(/ /g, '\u00a0')}`
  const detail = `done ${pace.done} of ${pace.intended} ${pace.intended === 1 ? 'time' : 'times'} ${period}`
  if (!pace.intended)
    return {
      percent: null,
      text: 'None scheduled',
      detail: `done ${pace.done} ${pace.done === 1 ? 'time' : 'times'} ${period}`,
      icon: 'mdi-calendar-blank-outline',
      color: undefined
    }
  const percent = Math.round((pace.done / pace.intended) * 100)
  if (percent < 50)
    return {
      percent,
      text: `${percent}% of schedule`,
      detail,
      icon: 'mdi-alert-octagon',
      color: 'error'
    }
  if (percent < 90)
    return { percent, text: `${percent}% of schedule`, detail, icon: 'mdi-alert', color: 'warning' }
  if (percent <= 125)
    return { percent, text: 'On schedule', detail, icon: 'mdi-check-circle', color: 'success' }
  return {
    percent,
    text: `${percent}% of schedule`,
    detail,
    icon: 'mdi-arrow-up-bold',
    color: undefined
  }
}
