<script setup lang="ts">
import { computed } from 'vue'
import { format, parseISO, startOfWeek } from 'date-fns'
import type { PersonLoad } from '@/stores/capacity'
import { STATUS_COLORS, weekStatus } from './utilisation'

// The calendar's figures as a list of weeks, from this one on: the view on
// phones, and the calendar's table view.
const { load, mondays, today } = defineProps<{
  load: PersonLoad | null
  mondays: string[]
  today: string
}>()

const weeks = computed(() => {
  const thisWeek = format(startOfWeek(parseISO(today), { weekStartsOn: 1 }), 'yyyy-MM-dd')
  return mondays
    .filter((monday) => monday >= thisWeek && load?.weeks.has(monday))
    .map((monday, index, all) => {
      const week = load?.weeks.get(monday)
      // The year on the first row, and when it changes.
      const newYear = index === 0 || all[index - 1]?.slice(0, 4) !== monday.slice(0, 4)
      return {
        monday,
        title: format(parseISO(monday), newYear ? 'd MMM yyyy' : 'd MMM'),
        confirmed: week?.confirmed ?? null,
        withTentative: week?.with_tentative ?? null,
        busiest: week?.busiest_day ? format(parseISO(week.busiest_day), 'EEE d') : '—',
        busiestFigure: week?.busiest_day_with_tentative ?? null,
        status: weekStatus(week)
      }
    })
})

const color = (level: string) =>
  level in STATUS_COLORS ? STATUS_COLORS[level as keyof typeof STATUS_COLORS] : undefined
</script>
<template>
  <v-table density="compact" class="weeks" hover>
    <thead>
      <tr>
        <th>Week of</th>
        <th class="text-end">Confirmed</th>
        <th class="text-end">With tentative</th>
        <th>Busiest day</th>
        <th>Notes</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="week in weeks" :key="week.monday">
        <td>{{ week.title }}</td>
        <td class="text-end">{{ week.confirmed ?? '—' }}<template v-if="week.confirmed !== null">%</template></td>
        <td class="text-end">
          {{ week.withTentative ?? '—' }}<template v-if="week.withTentative !== null">%</template>
        </td>
        <td>
          {{ week.busiest }}<template v-if="week.busiestFigure !== null">
            ({{ week.busiestFigure }}%)</template
          >
        </td>
        <td>
          <span v-if="week.status.icon" class="d-inline-flex align-center ga-1">
            <v-icon :icon="week.status.icon" :color="color(week.status.level)" size="small" />
            {{ week.status.label }}
          </span>
        </td>
      </tr>
      <tr v-if="!weeks.length">
        <td colspan="5" class="text-medium-emphasis">Loading…</td>
      </tr>
    </tbody>
  </v-table>
</template>
<style scoped>
.weeks {
  background: transparent;
}
.weeks :deep(td),
.weeks :deep(th) {
  white-space: nowrap;
}
</style>
