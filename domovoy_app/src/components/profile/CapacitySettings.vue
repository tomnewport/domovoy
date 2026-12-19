<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { useUserSettingsStore, type UserSettings } from '@/stores/user-settings'

// Your timezone, when your morning, afternoon and evening are, and how much of
// each you normally have available. The capacity planner measures how busy
// you are against these.
const store = useUserSettingsStore()

const SLOTS = ['morning', 'afternoon', 'evening'] as const
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
const LEVELS = [0, 25, 50, 75, 100]

type Draft = UserSettings
const draft = ref<Draft | null>(null)
const saving = ref(false)

const copy = (s: UserSettings): Draft => JSON.parse(JSON.stringify(s))
watch(
  () => store.settings,
  (s) => {
    if (s) draft.value = copy(s)
  },
  { immediate: true }
)
onMounted(() => store.load())

const changed = computed(
  () => !!draft.value && JSON.stringify(draft.value) !== JSON.stringify(store.settings)
)

const timezones = (() => {
  try {
    return Intl.supportedValuesOf('timeZone')
  } catch {
    return []
  }
})()
const deviceZone = Intl.DateTimeFormat().resolvedOptions().timeZone

// "08:00:00" from the API; time inputs use "08:00".
const hhmm = (t: string) => t.slice(0, 5)

const levelsFor = (value: number) =>
  (LEVELS.includes(value) ? LEVELS : [...LEVELS, value].sort((a, b) => a - b)).map((v) => ({
    value: v,
    title: `${v}%`
  }))

async function save() {
  if (!draft.value) return
  saving.value = true
  try {
    await store.save(draft.value)
    toast.success('Saved')
  } catch (err) {
    toast.error(err instanceof Error ? err.message : 'Could not save your settings')
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div v-if="draft">
    <div class="text-title-medium">Your timezone</div>
    <v-autocomplete
      v-model="draft.timezone"
      :items="timezones.length ? timezones : [draft.timezone]"
      variant="underlined"
      hide-details
      class="mb-2"
    />
    <v-alert
      v-if="deviceZone && deviceZone !== draft.timezone"
      type="info"
      variant="tonal"
      density="compact"
      class="mb-2"
    >
      This device is set to {{ deviceZone }}.
      <template #append>
        <v-btn variant="text" size="small" @click="draft.timezone = deviceZone">Use it</v-btn>
      </template>
    </v-alert>

    <div class="text-title-medium mt-6">Parts of your day</div>
    <div class="text-body-medium text-medium-emphasis mb-2">
      Commitments take mornings, afternoons and evenings. Say when yours are.
    </div>
    <div v-for="slot in SLOTS" :key="slot" class="slot-row">
      <span class="text-body-large text-capitalize">{{ slot }}</span>
      <input
        type="time"
        class="plain-input"
        :aria-label="`${slot} starts`"
        :value="hhmm(draft.slot_times[slot].start)"
        @change="draft.slot_times[slot].start = ($event.target as HTMLInputElement).value"
      />
      <span class="text-medium-emphasis">to</span>
      <input
        type="time"
        class="plain-input"
        :aria-label="`${slot} ends`"
        :value="hhmm(draft.slot_times[slot].end)"
        @change="draft.slot_times[slot].end = ($event.target as HTMLInputElement).value"
      />
    </div>

    <div class="text-title-medium mt-6">Your normal week</div>
    <div class="text-body-medium text-medium-emphasis mb-2">
      How much of each part of the day you normally have for commitments. Anything planned
      in a 0% part counts as out of hours.
    </div>
    <table class="week">
      <thead>
        <tr>
          <th></th>
          <th v-for="slot in SLOTS" :key="slot" class="text-capitalize text-body-small">
            {{ slot }}
          </th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(day, i) in DAYS" :key="day">
          <th class="text-body-medium text-left">{{ day }}</th>
          <td v-for="slot in SLOTS" :key="slot">
            <select
              v-model.number="draft.normal_capacity[i]![slot]"
              class="plain-input"
              :aria-label="`${day} ${slot}`"
            >
              <option
                v-for="level in levelsFor(draft.normal_capacity[i]![slot])"
                :key="level.value"
                :value="level.value"
              >
                {{ level.title }}
              </option>
            </select>
          </td>
        </tr>
      </tbody>
    </table>

    <div class="d-flex justify-end mt-4">
      <v-btn
        variant="text"
        :disabled="!changed || saving"
        @click="draft = store.settings ? copy(store.settings) : draft"
      >
        Undo
      </v-btn>
      <v-btn color="primary" variant="flat" :disabled="!changed" :loading="saving" @click="save">
        Save
      </v-btn>
    </div>
  </div>
  <v-skeleton-loader v-else type="heading, list-item, list-item, list-item" color="transparent" />
</template>

<style scoped>
.slot-row {
  display: grid;
  grid-template-columns: 5.5rem minmax(0, 9rem) auto minmax(0, 9rem);
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
.slot-row input {
  width: 100%;
  min-width: 0;
}
.plain-input {
  color: rgb(var(--v-theme-on-surface));
  background: transparent;
  border: 1px solid rgba(var(--v-border-color), 0.38);
  border-radius: 4px;
  padding: 6px 8px;
  font: inherit;
}
.plain-input option {
  color: initial;
}
/* The theme is dark: give the time picker matching controls. */
:global(.v-theme--dark) .plain-input {
  color-scheme: dark;
}
.week {
  width: 100%;
  border-spacing: 6px;
}
.week select {
  width: 100%;
}
.week th {
  font-weight: normal;
}
</style>
