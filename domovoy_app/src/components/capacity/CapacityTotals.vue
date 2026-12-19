<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { format, parseISO } from 'date-fns'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import type { components } from '@/services/domovoy/schema.d.ts'
import { readPreference, writePreference } from '@/utils/preferences'

type Totals = components['schemas']['TotalsSchema']
type Group = Totals['group']

// Hours by tag, and within a tag by phase, per week, month, quarter or year,
// over the weeks loaded. A commitment with several tags counts under each;
// "All work" counts it once.
const { personId, start, end, tag, me } = defineProps<{
  personId: number
  start: string
  end: string
  tag: string | null
  me: boolean
}>()

const group = ref(
  readPreference('capacity-group', ['week', 'month', 'quarter', 'year'] as const, 'month')
)
watch(group, (value) => writePreference('capacity-group', value))
const withTentative = ref(true)
const groups: { value: Group; title: string }[] = [
  { value: 'week', title: 'Weeks' },
  { value: 'month', title: 'Months' },
  { value: 'quarter', title: 'Quarters' },
  { value: 'year', title: 'Years' }
]

const totals = ref<Totals | null>(null)
const error = ref<string | null>(null)
let sequence = 0
watch(
  () => [personId, start, end, tag, group.value] as const,
  async () => {
    const mine = ++sequence
    const { data, error: failure } = await client.GET('/api/capacity/v1/totals', {
      params: {
        query: { person: personId, start, end, group: group.value, ...(tag ? { tag } : {}) }
      },
      headers: getHeaders()
    })
    if (mine !== sequence) return
    totals.value = data ?? null
    error.value = data ? null : apiErrorMessage(failure, 'Could not load the totals')
  },
  { immediate: true }
)

const PHASES = { preparation: 'Preparation', main: 'Main', wrap_up: 'Wrap-up' } as const

function label(period: string, index: number): string {
  const day = parseISO(period)
  switch (totals.value?.group) {
    case 'week':
      return format(day, 'd MMM')
    case 'month':
      return format(day, day.getMonth() === 0 || index === 0 ? 'MMM ’yy' : 'MMM')
    case 'quarter':
      return `Q${Math.floor(day.getMonth() / 3) + 1} ${day.getFullYear()}`
    default:
      return String(day.getFullYear())
  }
}

const sum = (values: number[]) => values.reduce((a, b) => a + b, 0)

const table = computed(() => {
  const t = totals.value
  if (!t) return null
  const hours = (confirmed: number[], tentative: number[]) =>
    confirmed.map((c, i) => c + (withTentative.value ? (tentative[i] ?? 0) : 0))
  const byTag = new Map<string | null, { phase: keyof typeof PHASES; hours: number[] }[]>()
  for (const row of t.rows) {
    const list = byTag.get(row.tag) ?? []
    list.push({ phase: row.phase, hours: hours(row.confirmed, row.tentative) })
    byTag.set(row.tag, list)
  }
  const tags = [...byTag].map(([name, phases]) => {
    const tagHours = t.periods.map((_, i) => sum(phases.map((p) => p.hours[i] ?? 0)))
    return {
      key: name ?? '',
      name: name ?? 'Untagged',
      hours: tagHours,
      total: sum(tagHours),
      // Phases only where there's more than the main work.
      phases:
        phases.length > 1 || phases[0]?.phase !== 'main'
          ? phases.map((p) => ({ ...p, name: PHASES[p.phase], total: sum(p.hours) }))
          : []
    }
  })
  const all = hours(t.confirmed, t.tentative)
  return {
    periods: t.periods.map((period, i) => ({ period, label: label(period, i) })),
    tags: tags.filter((row) => row.total > 0),
    all,
    total: sum(all)
  }
})

const shown = (hours: number) => (hours ? String(Math.round(hours)) : '–')
</script>
<template>
  <div class="totals">
    <div class="totals__controls">
      <v-btn-toggle v-model="group" mandatory density="compact" variant="outlined" divided>
        <v-btn v-for="g in groups" :key="g.value" :value="g.value" size="small">{{ g.title }}</v-btn>
      </v-btn-toggle>
      <v-switch
        v-model="withTentative"
        label="Include tentative work"
        color="primary"
        density="compact"
        hide-details
      />
    </div>
    <v-alert v-if="error" type="info" variant="tonal" class="ma-3">{{ error }}</v-alert>
    <div v-else-if="!table" class="pa-6 text-center"><v-progress-circular indeterminate /></div>
    <template v-else>
      <div class="totals__scroll">
        <table class="totals__table">
          <caption class="d-sr-only">
            Hours of work by tag and phase
            <template v-if="tag">, {{ tag }} only</template>
          </caption>
          <thead>
            <tr>
              <th scope="col" class="totals__name">Hours</th>
              <th v-for="p in table.periods" :key="p.period" scope="col">{{ p.label }}</th>
              <th scope="col">Total</th>
            </tr>
          </thead>
          <tbody v-for="row in table.tags" :key="row.key">
            <tr class="totals__tag">
              <th scope="row" class="totals__name">{{ row.name }}</th>
              <td v-for="(h, i) in row.hours" :key="i">{{ shown(h) }}</td>
              <td>{{ shown(row.total) }}</td>
            </tr>
            <tr v-for="phase in row.phases" :key="phase.phase" class="totals__phase">
              <th scope="row" class="totals__name">{{ phase.name }}</th>
              <td v-for="(h, i) in phase.hours" :key="i">{{ shown(h) }}</td>
              <td>{{ shown(phase.total) }}</td>
            </tr>
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" class="totals__name">All work</th>
              <td v-for="(h, i) in table.all" :key="i">{{ shown(h) }}</td>
              <td>{{ shown(table.total) }}</td>
            </tr>
          </tfoot>
        </table>
      </div>
      <p class="text-body-small text-medium-emphasis pa-3">
        Hours from {{ me ? 'your' : 'their' }} morning, afternoon and evening times, over the weeks
        loaded, in all {{ me ? 'your' : 'their' }} homes. Work with several tags counts under each;
        All work counts it once.
      </p>
    </template>
  </div>
</template>
<style scoped>
.totals {
  overflow-y: auto;
}
.totals__controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 16px;
  padding: 8px 12px;
}
.totals__scroll {
  overflow-x: auto;
}
.totals__table {
  border-collapse: collapse;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.totals__table th,
.totals__table td {
  padding: 6px 10px;
  text-align: right;
  font-size: 0.875rem;
}
.totals__table thead th {
  font-weight: 500;
  color: rgba(var(--v-theme-on-background), var(--v-medium-emphasis-opacity));
  border-bottom: 1px solid rgba(255, 255, 255, 0.24);
}
.totals__name {
  text-align: left !important;
  position: sticky;
  left: 0;
  background: rgb(var(--v-theme-background));
  min-width: 9rem;
}
.totals__tag th,
.totals__tag td {
  border-top: 1px solid rgba(255, 255, 255, 0.12);
  font-weight: 500;
}
.totals__phase th,
.totals__phase td {
  color: rgba(var(--v-theme-on-background), var(--v-medium-emphasis-opacity));
  font-weight: 400;
}
.totals__phase th {
  padding-left: 24px;
}
.totals__table tfoot th,
.totals__table tfoot td {
  border-top: 2px solid rgba(255, 255, 255, 0.36);
  font-weight: 600;
}
</style>
