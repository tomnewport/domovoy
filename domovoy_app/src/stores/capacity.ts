import { defineStore } from 'pinia'
import { ref, shallowRef } from 'vue'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import type {
  Bar,
  CommitmentSummary,
  DayCapacity,
  DayLoad,
  Person,
  WeekLoad
} from '@/components/capacity/utilisation'
import type { components } from '@/services/domovoy/schema.d.ts'

type HomeChoice = components['schemas']['HomeChoiceSchema']

export interface PersonLoad {
  userId: number
  detail: Person['detail']
  normal: DayCapacity[]
  days: Map<string, DayLoad>
  weeks: Map<string, WeekLoad>
  bars: Map<string, Bar>
  commitments: Map<number, CommitmentSummary>
}

function barKey(bar: Bar): string {
  return `${bar.commitment_id}:${bar.part_id}:${bar.occurrence_index}:${bar.phase}`
}

// The capacity planner's data: whose capacity you can see, and the load of
// one person at a time over the weeks loaded so far. More weeks are added as
// the calendar scrolls.
export const useCapacityStore = defineStore('capacity', () => {
  const people = ref<Person[] | null>(null)
  const peopleError = ref<string | null>(null)

  async function loadPeople(): Promise<void> {
    peopleError.value = null
    const { data, error } = await client.GET('/api/capacity/v1/people', {
      headers: getHeaders()
    })
    if (data) people.value = data
    else peopleError.value = apiErrorMessage(error, 'Could not load the planner')
  }

  // Replaced, not mutated, so views recompute when weeks arrive.
  const load = shallowRef<PersonLoad | null>(null)
  const loadError = ref<string | null>(null)
  const loading = ref(0)

  /** Starts over for another person. */
  function reset(userId: number) {
    load.value = {
      userId,
      detail: 'full',
      normal: [],
      days: new Map(),
      weeks: new Map(),
      bars: new Map(),
      commitments: new Map()
    }
  }

  /**
   * Adds `start` to `end` (whole weeks) to the loaded weeks. With `replace`,
   * after a change, bars already loaded in those weeks are dropped first.
   */
  async function fetchWeeks(
    userId: number,
    start: string,
    end: string,
    replace = false
  ): Promise<void> {
    if (load.value?.userId !== userId) reset(userId)
    loadError.value = null
    loading.value++
    try {
      const { data, error } = await client.GET('/api/capacity/v1/load', {
        params: { query: { start, end, people: [userId] } },
        headers: getHeaders()
      })
      const current = load.value
      if (!current || current.userId !== userId) return // switched meanwhile
      const person = data?.people[0]
      if (!data || !person) {
        loadError.value = apiErrorMessage(error, 'Could not load capacity')
        return
      }
      const days = new Map(current.days)
      for (const day of person.days) days.set(day.date, day)
      const weeks = new Map(current.weeks)
      for (const week of person.weeks) weeks.set(week.start, week)
      const bars = new Map(
        [...current.bars].filter(([, bar]) => !replace || bar.last < start || bar.first > end)
      )
      for (const bar of data.bars) bars.set(barKey(bar), bar)
      const commitments = new Map(current.commitments)
      for (const commitment of data.commitments) commitments.set(commitment.id, commitment)
      load.value = {
        userId,
        detail: person.detail,
        normal: person.normal_capacity,
        days,
        weeks,
        bars,
        commitments
      }
    } finally {
      loading.value--
    }
  }

  // Homes you can add commitments to.
  const homes = ref<HomeChoice[] | null>(null)
  async function loadHomes(): Promise<void> {
    const { data } = await client.GET('/api/capacity/v1/homes', { headers: getHeaders() })
    if (data) homes.value = data
  }

  return {
    people,
    peopleError,
    loadPeople,
    load,
    loadError,
    loading,
    fetchWeeks,
    homes,
    loadHomes
  }
})
