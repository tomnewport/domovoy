<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useDisplay } from 'vuetify'
import { addDays, addWeeks, format, startOfWeek } from 'date-fns'
import AuthWall from '@/components/auth/AuthWall.vue'
import CapacityCalendar from '@/components/capacity/CapacityCalendar.vue'
import CapacityWeeks from '@/components/capacity/CapacityWeeks.vue'
import { FULL_FROM, OVER_FROM, STATUS_COLORS } from '@/components/capacity/utilisation'
import { useCapacityStore } from '@/stores/capacity'
import { useHomesStore } from '@/stores/homes'
import { useSessionStore } from '@/stores/session'
import { readPreference, writePreference } from '@/utils/preferences'

// The capacity planner: whose capacity, and their year as a calendar (or a
// list of weeks, the default on phones). Weeks are fetched as you scroll.
const capacityStore = useCapacityStore()
const homesStore = useHomesStore()
const sessionStore = useSessionStore()
const { smAndDown } = useDisplay()

const WEEKS_BEFORE = 12
const WEEKS_AFTER = 56
const CHUNK = 26 // weeks added at a time as you scroll
const MAX_FETCH = 104 // weeks per request; the API takes up to three years

const iso = (d: Date) => format(d, 'yyyy-MM-dd')
const today = iso(new Date())
const thisMonday = startOfWeek(new Date(), { weekStartsOn: 1 })
const first = ref(addWeeks(thisMonday, -WEEKS_BEFORE))
const count = ref(WEEKS_BEFORE + WEEKS_AFTER)
const mondays = computed(() =>
  [...Array(count.value)].map((_, i) => iso(addWeeks(first.value, i)))
)

const zoom = ref(readPreference('capacity-zoom', ['out', 'in'] as const, 'out'))
watch(zoom, (value) => writePreference('capacity-zoom', value))
const view = ref<'calendar' | 'weeks'>(smAndDown.value ? 'weeks' : 'calendar')

const plannerOn = computed(() => (homesStore.homes ?? []).some((h) => h.capacity_enabled))
const personId = ref<number | null>(null)
const people = computed(() =>
  (capacityStore.people ?? []).map((p) => ({
    value: p.user.id,
    title: p.me ? `${p.user.name_short} (you)` : p.user.name_short,
    subtitle: p.detail === 'load' ? 'Shares load only' : undefined
  }))
)

async function fetchWeeks(from: Date, weeks: number) {
  const id = personId.value
  if (id === null) return
  for (let done = 0; done < weeks; done += MAX_FETCH) {
    const start = addWeeks(from, done)
    const end = addDays(addWeeks(start, Math.min(MAX_FETCH, weeks - done)), -1)
    await capacityStore.fetchWeeks(id, iso(start), iso(end))
  }
}

let extending = false
async function extend(where: 'before' | 'after') {
  if (extending || personId.value === null) return
  extending = true
  try {
    if (where === 'before') {
      first.value = addWeeks(first.value, -CHUNK)
      count.value += CHUNK
      await fetchWeeks(first.value, CHUNK)
    } else {
      const from = addWeeks(first.value, count.value)
      count.value += CHUNK
      await fetchWeeks(from, CHUNK)
    }
  } finally {
    extending = false
  }
}

watch(personId, (id) => {
  if (id !== null) fetchWeeks(first.value, count.value)
})

onMounted(async () => {
  await homesStore.ensureLoaded()
  if (!plannerOn.value) return
  await capacityStore.loadPeople()
  personId.value = sessionStore.session?.id ?? null
})

const calendar = ref<InstanceType<typeof CapacityCalendar> | null>(null)

const legend = [
  { label: `Up to ${FULL_FROM}%`, style: { background: STATUS_COLORS.good } },
  { label: `${FULL_FROM}–${OVER_FROM}%`, style: { background: STATUS_COLORS.warning } },
  { label: `Over ${OVER_FROM}%, or out of hours`, style: { background: STATUS_COLORS.critical } },
  {
    label: 'Tentative',
    style: {
      background: `repeating-linear-gradient(135deg, ${STATUS_COLORS.good} 0 2px, transparent 2px 5px)`
    }
  },
  { label: 'Free', style: { background: 'rgba(255, 255, 255, 0.09)' } },
  {
    label: 'Not normally available',
    style: { outline: '1px dashed rgba(255, 255, 255, 0.3)', outlineOffset: '-1px' }
  }
]
</script>
<template>
  <AuthWall>
    <div class="capacity">
      <v-toolbar color="secondary" title="Capacity" density="comfortable">
        <template v-if="plannerOn" #extension>
          <div class="d-flex align-center ga-2 px-3 w-100 flex-wrap">
            <v-select
              v-model="personId"
              :items="people"
              label="Whose capacity"
              density="compact"
              variant="solo-filled"
              flat
              hide-details
              class="capacity__person"
              :item-props="true"
            />
            <v-spacer />
            <v-btn-toggle v-model="view" mandatory density="compact" variant="outlined" divided>
              <v-btn value="calendar" icon="mdi-calendar-month" aria-label="Calendar" />
              <v-btn value="weeks" icon="mdi-table" aria-label="Weeks as a table" />
            </v-btn-toggle>
            <v-btn-toggle
              v-if="view === 'calendar'"
              v-model="zoom"
              mandatory
              density="compact"
              variant="outlined"
              divided
            >
              <v-btn value="out" icon="mdi-magnify-minus-outline" aria-label="The year" />
              <v-btn value="in" icon="mdi-magnify-plus-outline" aria-label="Weeks in detail" />
            </v-btn-toggle>
            <v-btn
              v-if="view === 'calendar'"
              variant="text"
              size="small"
              @click="calendar?.scrollToToday()"
            >
              Today
            </v-btn>
          </div>
        </template>
      </v-toolbar>

      <div v-if="!plannerOn" class="capacity__empty pa-6 text-center">
        <template v-if="homesStore.initialized">
          <v-icon icon="mdi-calendar-range" size="48" class="mb-3" />
          <div class="text-title-medium mb-2">Plan your capacity</div>
          <div class="text-body-medium text-medium-emphasis">
            See how busy you are over the year, and the weeks where too much is planned. Switch
            the planner on in one of your homes' settings to start.
          </div>
          <v-btn to="/homes" variant="tonal" class="mt-4">Your homes</v-btn>
        </template>
        <v-progress-circular v-else indeterminate />
      </div>

      <template v-else>
        <v-alert
          v-if="capacityStore.peopleError || capacityStore.loadError"
          type="error"
          variant="tonal"
          class="ma-3"
        >
          {{ capacityStore.peopleError || capacityStore.loadError }}
        </v-alert>
        <div v-if="view === 'calendar'" class="capacity__legend" aria-label="Key">
          <span v-for="item in legend" :key="item.label" class="capacity__key">
            <span class="capacity__swatch" :style="item.style"></span>{{ item.label }}
          </span>
        </div>
        <CapacityCalendar
          v-if="view === 'calendar'"
          ref="calendar"
          class="capacity__calendar"
          :mondays="mondays"
          :load="capacityStore.load"
          :zoom="zoom"
          :today="today"
          @extend="extend"
        />
        <div v-else class="capacity__weeks">
          <CapacityWeeks :load="capacityStore.load" :mondays="mondays" :today="today" />
          <div class="d-flex justify-center pa-2">
            <v-btn variant="text" @click="extend('after')">More weeks</v-btn>
          </div>
        </div>
      </template>
    </div>
  </AuthWall>
</template>
<style scoped>
.capacity {
  display: flex;
  flex-direction: column;
  height: calc(100dvh - var(--v-layout-top, 0px) - var(--v-layout-bottom, 0px));
}
.capacity__person {
  max-width: 260px;
  min-width: 180px;
}
.capacity__legend {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
  padding: 8px 16px 0;
  font-size: 0.75rem;
  color: rgba(var(--v-theme-on-background), var(--v-medium-emphasis-opacity));
}
.capacity__key {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.capacity__swatch {
  display: inline-block;
  width: 14px;
  height: 10px;
  border-radius: 2px;
}
.capacity__calendar {
  flex: 1;
  min-height: 0;
  padding: 0 16px 16px 8px;
  max-width: 1200px;
  width: 100%;
  margin: 0 auto;
}
.capacity__weeks {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  max-width: 900px;
  width: 100%;
  margin: 0 auto;
}
</style>
