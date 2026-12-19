<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { components } from '@/services/domovoy/schema.d.ts'
import { useRegularJobStore } from '@/stores/regular-job'
import { useSessionStore } from '@/stores/session'
import { fetchUpkeep, type HomeUpkeep } from '@/services/domovoy/stats'
import UpkeepMeter from './UpkeepMeter.vue'
import { overdueJobs, upkeepFor, upkeepSegments, upkeepStatus } from '@/utils/upkeep'

type Home = components['schemas']['HomeSchema']

// One home at a glance, for the Homes list: this week's upkeep, split by
// who did it, and what's overdue. The whole card opens the home.
const { home, refreshKey = 0 } = defineProps<{ home: Home; refreshKey?: number }>()
const regularJobStore = useRegularJobStore()
const sessionStore = useSessionStore()

const upkeep = ref<HomeUpkeep | null>(null)
const failed = ref(false)

async function load() {
  failed.value = false
  try {
    upkeep.value = await fetchUpkeep(home.id as number, 7)
  } catch {
    failed.value = true
  }
}
onMounted(load)
// On refresh, keep showing the old numbers until the new ones arrive.
watch(() => refreshKey, load)

const week = computed(() => (upkeep.value ? upkeepFor(upkeep.value, 7) : null))
const status = computed(() => (week.value ? upkeepStatus(week.value.ratio) : null))
const overdue = computed(() => overdueJobs(regularJobStore.definitions, home.id as number))
const segments = computed(() =>
  upkeep.value
    ? upkeepSegments(
        upkeep.value,
        7,
        home.memberships.map((m) => m.user.id),
        sessionStore.session?.id ?? null
      )
    : []
)
</script>
<template>
  <v-card :to="`/homes/${home.id}`" class="pa-4" variant="tonal">
    <div class="d-flex align-start">
      <div class="flex-grow-1 min-w-0">
        <div class="text-title-large">{{ home.name }}</div>
        <div v-if="home.description" class="text-body-medium text-medium-emphasis text-truncate">
          {{ home.description }}
        </div>
      </div>
      <v-icon icon="mdi-chevron-right" class="text-medium-emphasis" aria-hidden="true" />
    </div>

    <div v-if="failed" class="text-body-medium text-medium-emphasis mt-3">
      <v-icon icon="mdi-alert" size="16" /> Couldn't load this week's numbers.
    </div>

    <template v-else-if="!week">
      <v-skeleton-loader type="text, text" color="transparent" class="mt-2" aria-hidden="true" />
    </template>

    <template v-else>
      <div class="d-flex align-center justify-space-between mt-3 mb-1">
        <span class="text-body-medium text-medium-emphasis">Upkeep this week</span>
        <v-chip
          v-if="status"
          :color="status.color"
          :prepend-icon="status.icon"
          size="small"
          variant="tonal"
        >
          {{ status.label }}
        </v-chip>
      </div>
      <template v-if="week.ratio !== null">
        <div class="d-flex align-baseline ga-2">
          <span class="text-headline-small font-weight-bold"
            >{{ Math.round(week.ratio * 100) }}%</span
          >
          <span class="text-body-medium text-medium-emphasis">
            {{ week.points }} of {{ Math.round(week.ideal) }} points
          </span>
        </div>
        <UpkeepMeter
          :ideal="week.ideal"
          :segments="segments"
          :label="`${home.name} upkeep this week`"
          class="mt-1"
        />
      </template>
      <div v-else class="text-body-medium text-medium-emphasis">No scheduled jobs yet.</div>

      <div class="d-flex flex-wrap align-center ga-3 mt-3 text-body-medium">
        <span v-if="regularJobStore.hasData" class="d-inline-flex align-center ga-1">
          <template v-if="overdue.length">
            <v-icon icon="mdi-alert" color="warning" size="16" />
            {{ overdue.length }} overdue
          </template>
          <template v-else>
            <v-icon icon="mdi-check-circle-outline" color="success" size="16" />
            Nothing overdue
          </template>
        </span>
      </div>
    </template>
  </v-card>
</template>
<style scoped>
.min-w-0 {
  min-width: 0;
}
</style>
