<script setup lang="ts">
import type { components } from '@/services/domovoy/schema.d.ts'
import type { JobPace } from '@/services/domovoy/stats'
import { summarisePace } from '@/utils/pace'
import DoneCounts from './DoneCounts.vue'

// The home's regular jobs, each with how well it keeps to its schedule and
// how many times it's been done (last month, 90 days, year, all time).
const props = defineProps<{
  jobs: components['schemas']['RegularJobDefinitionSchema'][]
  paces?: Map<number, JobPace> | null
  onChange: () => Promise<void>
}>()

function pace(job: components['schemas']['RegularJobDefinitionSchema']) {
  const found = props.paces?.get(job.id as number)
  return found ? summarisePace(found) : null
}
const counts = (job: components['schemas']['RegularJobDefinitionSchema']) =>
  props.paces?.get(job.id as number) ?? null
</script>
<template>
  <v-list lines="three" class="pa-0">
    <v-list-item
      :to="`/homes/${job.home}/jobs/${job.id}`"
      v-for="job of props.jobs"
      :key="job.id || -1"
    >
      <v-list-item-title>{{ job.name }}</v-list-item-title>
      <v-list-item-subtitle>
        <template v-if="pace(job)">
          <v-icon
            :icon="pace(job)!.icon"
            :color="pace(job)!.color"
            size="14"
            class="pace__icon"
            aria-hidden="true"
          />
          <span class="text-high-emphasis">{{ pace(job)!.text }}</span> ·
          {{ pace(job)!.detail }}
        </template>
        <template v-else-if="props.paces">
          {{
            !job.rules.rules.length ? 'No schedule' : counts(job)?.done_all ? '' : 'Not done yet'
          }}
        </template>
      </v-list-item-subtitle>
      <DoneCounts
        v-if="counts(job)"
        :month="counts(job)!.done_30"
        :quarter="counts(job)!.done_90"
        :year="counts(job)!.done_365"
        :all="counts(job)!.done_all"
        class="mt-2"
      />
    </v-list-item>
  </v-list>
</template>
<style scoped>
.pace__icon {
  vertical-align: -2px;
  margin-right: 2px;
}
</style>
