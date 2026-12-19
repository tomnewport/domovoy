<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useDisplay } from 'vuetify'
import { addDays, addWeeks, format, startOfWeek } from 'date-fns'
import AuthWall from '@/components/auth/AuthWall.vue'
import CapacityCalendar from '@/components/capacity/CapacityCalendar.vue'
import CapacityTotals from '@/components/capacity/CapacityTotals.vue'
import CapacityWeeks from '@/components/capacity/CapacityWeeks.vue'
import CommitmentEditor from '@/components/capacity/CommitmentEditor.vue'
import MilestoneReviews from '@/components/capacity/MilestoneReviews.vue'
import OccurrenceDialog from '@/components/capacity/OccurrenceDialog.vue'
import type { Preview } from '@/components/capacity/draft'
import {
  FREE_COLORS,
  FREE_TITLES,
  FULL_FROM,
  OVER_FROM,
  STATUS_COLORS,
  type Ghost
} from '@/components/capacity/utilisation'
import { useCapacityStore } from '@/stores/capacity'
import { useHomesStore } from '@/stores/homes'
import { useSessionStore } from '@/stores/session'
import { readPreference, writePreference } from '@/utils/preferences'

// The capacity planner: whose capacity, and their year as a calendar (or a
// list of weeks, the default on phones, or hours by tag). Weeks are fetched
// as you scroll. A tag narrows it all to one type of work. Or several
// people's shared free time: when all are free, or how much between them.
// Commitments are added and changed in an editor beside the calendar, which
// shows the draft on it as you go. Otherwise, milestones to review are beside
// it (above the weeks on phones).
const capacityStore = useCapacityStore()
const homesStore = useHomesStore()
const sessionStore = useSessionStore()
const { smAndDown, mdAndUp } = useDisplay()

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
const view = ref<'calendar' | 'weeks' | 'totals'>(smAndDown.value ? 'weeks' : 'calendar')
// One person's capacity, or several people's free time (on the calendar).
const mode = ref<'person' | 'overlap' | 'union'>('person')
const together = ref<number[]>([])
const shownView = computed(() => (mode.value === 'person' ? view.value : 'calendar'))

const plannerOn = computed(() => (homesStore.homes ?? []).some((h) => h.capacity_enabled))
const personId = ref<number | null>(null)
const person = computed(() => capacityStore.people?.find((p) => p.user.id === personId.value))
// Tags, to narrow the view to one type of work: only for people who share
// what their time goes on.
const tag = ref<string | null>(null)
const tags = ref<string[]>([])
const inFull = computed(() => person.value?.detail === 'full')
const people = computed(() =>
  (capacityStore.people ?? []).map((p) => ({
    value: p.user.id,
    title: p.me ? `${p.user.name_short} (you)` : p.user.name_short,
    subtitle: p.detail === 'load' ? 'Shares load only' : undefined
  }))
)

async function fetchWeeks(from: Date, weeks: number, replace = false) {
  const id = personId.value
  const free = mode.value === 'person' ? null : mode.value
  if (id === null || (free && !together.value.length)) return
  for (let done = 0; done < weeks; done += MAX_FETCH) {
    const start = addWeeks(from, done)
    const end = addDays(addWeeks(start, Math.min(MAX_FETCH, weeks - done)), -1)
    if (free) await capacityStore.fetchFree(together.value, free, iso(start), iso(end))
    else await capacityStore.fetchWeeks(id, iso(start), iso(end), replace, tag.value)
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

watch(personId, async (id) => {
  tags.value = []
  if (tag.value !== null) tag.value = null // fetches the weeks
  else if (id !== null) fetchWeeks(first.value, count.value)
  if (id !== null && inFull.value) tags.value = await capacityStore.fetchTags(id)
})
watch(tag, () => fetchWeeks(first.value, count.value))
watch(mode, (value) => {
  if (value !== 'person' && !together.value.length) {
    together.value = (capacityStore.people ?? []).map((p) => p.user.id) // fetches
    return
  }
  fetchWeeks(first.value, count.value, true)
})
watch(together, () => {
  if (mode.value !== 'person') fetchWeeks(first.value, count.value)
})
// Previews and totals cover the weeks loaded, up to the three years the API allows.
const loadedRange = computed(() => {
  const start = mondays.value[0] ?? today
  const last = iso(addDays(addWeeks(first.value, count.value), -1))
  const limit = iso(addDays(first.value, 3 * 365))
  return { start, end: last < limit ? last : limit }
})

onMounted(async () => {
  await homesStore.ensureLoaded()
  if (!plannerOn.value) return
  await Promise.all([capacityStore.loadPeople(), capacityStore.loadHomes()])
  personId.value = sessionStore.session?.id ?? null
})

/** Fetch the loaded weeks, and the milestones to review, again after a change. */
function refresh() {
  fetchWeeks(first.value, count.value, true)
  if (personId.value !== null) capacityStore.loadReviews(personId.value)
}

// Editing: the commitment open in the editor (id null for a new one), its
// preview, and the occurrence open on its own.
const editing = ref<{ id: number | null; partId?: number | null } | null>(null)
const preview = ref<Preview | null>(null)
const previewOf = ref({ name: '', tentative: false })
function showPreview(result: Preview | null, draft: { name: string; tentative: boolean }) {
  preview.value = result
  previewOf.value = draft
}
const occurrence = ref<{ commitmentId: number; partId: number; index: number } | null>(null)
const canAdd = computed(() => (capacityStore.homes ?? []).length > 0)

function openEditor(id: number | null, partId: number | null = null) {
  preview.value = null
  editing.value = { id, partId }
}

function showDay(day: string) {
  if (view.value === 'calendar') calendar.value?.scrollToDate(day)
}
function closeEditor() {
  editing.value = null
  preview.value = null
}
function saved() {
  closeEditor()
  refresh()
}


const ghost = computed<Ghost | null>(() => {
  const result = preview.value
  if (!editing.value || !result || mode.value !== 'person') return null
  // The draft involves only the members of its home.
  const person = result.people.find((p) => p.user_id === personId.value)
  if (!person) return null
  return {
    start: result.start,
    end: result.end,
    days: new Map(person.after.map((day) => [day.date, day])),
    weeks: new Map(person.weeks_after.map((week) => [week.start, week])),
    bars: result.bars,
    commitmentId: editing.value.id,
    ...previewOf.value
  }
})

const calendar = ref<InstanceType<typeof CapacityCalendar> | null>(null)

const freeLegend = [
  ...FREE_COLORS.map((color, i) => ({ label: FREE_TITLES[i], style: { background: color } })),
  {
    label: 'More if tentative work falls through',
    style: {
      background: `repeating-linear-gradient(135deg, ${FREE_COLORS[2]} 0 2px, transparent 2px 5px)`
    }
  },
  { label: 'Not free', style: { background: 'rgba(255, 255, 255, 0.09)' } },
  {
    label: 'Not normally available',
    style: { outline: '1px dashed rgba(255, 255, 255, 0.3)', outlineOffset: '-1px' }
  }
]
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
            <v-btn-toggle v-model="mode" mandatory density="compact" variant="outlined" divided>
              <v-btn value="person" icon="mdi-account" aria-label="One person's capacity" />
              <v-btn value="overlap" icon="mdi-set-center" aria-label="When everyone chosen is free" />
              <v-btn value="union" icon="mdi-set-all" aria-label="Free time between them" />
            </v-btn-toggle>
            <v-select
              v-if="mode !== 'person'"
              v-model="together"
              :items="people"
              :label="mode === 'overlap' ? 'When all are free' : 'Free time between'"
              multiple
              chips
              density="compact"
              variant="solo-filled"
              flat
              hide-details
              class="capacity__together"
              :item-props="true"
            />
            <v-select
              v-else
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
            <v-btn-toggle
              v-if="mode === 'person'"
              v-model="view"
              mandatory
              density="compact"
              variant="outlined"
              divided
            >
              <v-btn value="calendar" icon="mdi-calendar-month" aria-label="Calendar" />
              <v-btn value="weeks" icon="mdi-table" aria-label="Weeks as a table" />
              <v-btn value="totals" icon="mdi-sigma" aria-label="Hours by tag" />
            </v-btn-toggle>
            <v-select
              v-if="mode === 'person' && inFull && tags.length"
              v-model="tag"
              :items="tags"
              label="Work"
              placeholder="All work"
              persistent-placeholder
              clearable
              density="compact"
              variant="solo-filled"
              flat
              hide-details
              class="capacity__tag"
            />
            <v-btn-toggle
              v-if="shownView === 'calendar'"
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
              v-if="shownView === 'calendar'"
              variant="text"
              size="small"
              @click="calendar?.scrollToToday()"
            >
              Today
            </v-btn>
            <v-btn
              v-if="canAdd"
              color="primary"
              variant="flat"
              size="small"
              prepend-icon="mdi-plus"
              :disabled="editing !== null"
              @click="openEditor(null)"
            >
              Commitment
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
        <div v-if="shownView === 'calendar'" class="capacity__legend" aria-label="Key">
          <span v-for="item in mode === 'person' ? legend : freeLegend" :key="item.label" class="capacity__key">
            <span class="capacity__swatch" :style="item.style"></span>{{ item.label }}
          </span>
        </div>
        <div class="capacity__main">
          <CapacityCalendar
            v-if="shownView === 'calendar'"
            ref="calendar"
            class="capacity__calendar"
            :mondays="mondays"
            :load="capacityStore.load"
            :zoom="zoom"
            :today="today"
            :ghost="ghost"
            :free="mode === 'person' ? null : capacityStore.free"
            @extend="extend"
            @edit="(id) => openEditor(id)"
            @edit-occurrence="(target) => (occurrence = target)"
          />
          <CapacityTotals
            v-else-if="shownView === 'totals' && personId !== null && inFull"
            class="capacity__weeks"
            :person-id="personId"
            :start="loadedRange.start"
            :end="loadedRange.end"
            :tag="tag"
            :me="!!person?.me"
          />
          <div v-else-if="shownView === 'totals'" class="capacity__weeks pa-6 text-body-medium text-medium-emphasis">
            {{ person?.user.name_short }} shares how busy they are, not what with, so there are no
            totals by tag.
          </div>
          <div v-else class="capacity__weeks">
            <MilestoneReviews
              v-if="!mdAndUp && personId !== null"
              :person-id="personId"
              :today="today"
              @edit="openEditor"
            />
            <CapacityWeeks :load="capacityStore.load" :mondays="mondays" :today="today" />
            <div class="d-flex justify-center pa-2">
              <v-btn variant="text" @click="extend('after')">More weeks</v-btn>
            </div>
          </div>
          <aside v-if="editing && mdAndUp" class="capacity__editor" aria-label="Commitment">
            <CommitmentEditor
              :key="editing.id ?? 'new'"
              :commitment-id="editing.id"
              :start="loadedRange.start"
              :end="loadedRange.end"
              :default-date="today"
              :focus-part-id="editing.partId"
              @preview="showPreview"
              @saved="saved"
              @close="closeEditor"
            />
          </aside>
          <aside v-else-if="mdAndUp && personId !== null" class="capacity__side">
            <MilestoneReviews
              :person-id="personId"
              :today="today"
              @edit="openEditor"
              @show="showDay"
            />
          </aside>
        </div>
        <v-dialog
          v-if="editing && !mdAndUp"
          :model-value="true"
          fullscreen
          @update:model-value="closeEditor"
        >
          <v-card>
            <CommitmentEditor
              :key="editing.id ?? 'new'"
              :commitment-id="editing.id"
              :start="loadedRange.start"
              :end="loadedRange.end"
              :default-date="today"
              :focus-part-id="editing.partId"
              @preview="showPreview"
              @saved="saved"
              @close="closeEditor"
            />
          </v-card>
        </v-dialog>
        <OccurrenceDialog
          v-if="occurrence"
          :target="occurrence"
          @saved="occurrence = null; refresh()"
          @close="occurrence = null"
        />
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
.capacity__together {
  max-width: 420px;
  min-width: 220px;
}
.capacity__tag {
  max-width: 200px;
  min-width: 140px;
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
.capacity__main {
  flex: 1;
  min-height: 0;
  display: flex;
}
.capacity__calendar {
  flex: 1;
  min-width: 0;
  padding: 0 16px 16px 8px;
  max-width: 1200px;
  margin: 0 auto;
}
.capacity__weeks {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  max-width: 900px;
  margin: 0 auto;
}
.capacity__side {
  width: 320px;
  flex-shrink: 0;
  overflow-y: auto;
  border-left: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}
.capacity__editor {
  width: 400px;
  flex-shrink: 0;
  border-left: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background: rgb(var(--v-theme-surface));
}
</style>
