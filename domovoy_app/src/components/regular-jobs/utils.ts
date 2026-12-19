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
