<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import { toast } from 'vue-sonner'
import {
  AlreadyDoneError,
  useRegularJobStore,
  type RegularJobDefinition
} from '@/stores/regular-job'
import { formatNaturalDate, formatNaturalDateInline } from '@/utils/dates'
import { cyclesLate, describeCycle, isOneOff, ONE_OFF_ICON } from './utils'
const { jobDefinition, onClose } = defineProps<{
  jobDefinition: RegularJobDefinition
  onClose: () => void
}>()
const regularJobStore = useRegularJobStore()
const value = ref<number>(jobDefinition.value_default)

// Which action is running, so its button can spin and the others wait.
const busy = ref<null | 'claim' | 'snooze'>(null)
const snoozingTo = ref<string | null>(null)

// Until this visit's task list has arrived, the job shown may be from the
// cache; hold actions until it's confirmed (usually well under a second).
const syncing = computed(() => !regularJobStore.fresh && regularJobStore.loading)

onMounted(() => {
  // Most people read the card before choosing; fetch the snooze dates now so
  // the menu opens with them ready.
  if (jobDefinition.next_assigned_due_date && !isOneOff(jobDefinition))
    regularJobStore.prefetchSnoozeOptions(jobDefinition)
})

const snoozeState = computed(() => regularJobStore.snoozeOptionsFor(jobDefinition))

function onFailure(err: unknown, fallback: string) {
  if (err instanceof AlreadyDoneError) {
    toast.info(`${jobDefinition.name} was already done, so nothing changed.`)
    onClose()
  } else {
    toast.error(err instanceof Error ? err.message : fallback)
  }
}

async function claim() {
  // Ignore a second press while the first is on its way.
  if (busy.value || !jobDefinition.id) return
  busy.value = 'claim'
  try {
    await regularJobStore.claim({ definition: jobDefinition, value: value.value })
    onClose()
  } catch (err) {
    onFailure(err, 'Could not claim this job')
  } finally {
    busy.value = null
  }
}

async function snooze(date: string) {
  if (busy.value) return
  busy.value = 'snooze'
  snoozingTo.value = date
  try {
    await regularJobStore.snooze(jobDefinition, date)
    toast.success(`${jobDefinition.name} snoozed until ${formatNaturalDate(new Date(date))}`)
    onClose()
  } catch (err) {
    onFailure(err, 'Could not snooze this job')
  } finally {
    busy.value = null
    snoozingTo.value = null
  }
}

const scheduled = computed(() => !!jobDefinition.next_assigned_due_date)
// "Usually every week · 1.5 cycles late": what the list ranks overdue jobs by.
const cycle = computed(() => {
  if (!jobDefinition.cycle_days) return null
  const late = cyclesLate(jobDefinition)
  const often = `Usually ${describeCycle(jobDefinition.cycle_days)}`
  if (late === null) return often
  const cycles = late < 10 ? +late.toFixed(1) : Math.round(late)
  return `${often} · ${cycles} ${cycles === 1 ? 'cycle' : 'cycles'} late`
})
const oneOff = computed(() => isOneOff(jobDefinition))
const PRIORITY: Record<string, string> = { L: 'Low', M: 'Medium', H: 'High' }
// A one-off job waiting for another can't be done yet.
const waitingFor = computed(() =>
  jobDefinition.waiting_for
    ? (regularJobStore.definitions.find((d) => d.id === jobDefinition.waiting_for)?.name ??
      'another job')
    : null
)
const starts = computed(() => {
  const start = jobDefinition.next_assigned_start_date
  return oneOff.value && start && new Date(start) > new Date()
    ? `Starts ${formatNaturalDateInline(new Date(start))}`
    : null
})
// Worded as on the task list: "Due today", "Due this Friday".
const due = computed(() =>
  jobDefinition.next_assigned_due_date
    ? `Due ${formatNaturalDateInline(new Date(jobDefinition.next_assigned_due_date))}`
    : ''
)
</script>

<template>
  <v-card>
    <v-card-title class="d-flex align-center"
      ><v-icon
        v-if="oneOff"
        :icon="ONE_OFF_ICON"
        color="primary"
        size="20"
        class="mr-2"
        aria-hidden="true"
      /><span>{{ jobDefinition.name }}</span>
      <v-spacer></v-spacer>
      <v-btn
        size="small"
        variant="plain"
        icon
        :to="`/tasks/${jobDefinition.id}/edit`"
        aria-label="Edit job"
        ><v-icon>mdi-pencil</v-icon></v-btn
      ></v-card-title
    >
    <v-card-subtitle class="d-flex">
      <span v-if="oneOff">One-off job · anyone can do it</span>
      <template v-else-if="scheduled">
        <span
          ><d-user-display>{{ jobDefinition.next_assigned_to }}</d-user-display></span
        >
        <v-spacer></v-spacer>
        <span>{{ due }}</span>
      </template>
      <span v-else>Not scheduled: anyone can do it any time</span>
    </v-card-subtitle>

    <v-list>
      <v-list-item v-if="oneOff">
        <template v-slot:prepend><v-icon icon="mdi-calendar-end"></v-icon></template>
        {{ scheduled ? due : 'No deadline' }}
      </v-list-item>
      <v-list-item v-if="waitingFor" class="text-warning">
        <template v-slot:prepend><v-icon icon="mdi-lock-outline"></v-icon></template>
        Can't be done until {{ waitingFor }} is done
      </v-list-item>
      <v-list-item v-else-if="starts">
        <template v-slot:prepend><v-icon icon="mdi-calendar-start"></v-icon></template>
        {{ starts }}
      </v-list-item>
      <v-list-item v-if="cycle">
        <template v-slot:prepend><v-icon icon="mdi-sync"></v-icon></template>
        {{ cycle }}
      </v-list-item>
      <v-list-item v-if="jobDefinition.description">
        {{ jobDefinition.description }}
      </v-list-item>
      <v-list-item v-if="jobDefinition.value_min === jobDefinition.value_max"
        ><template v-slot:prepend> <v-icon icon="mdi-medal"></v-icon> </template
        >{{ jobDefinition.value_default }} points</v-list-item
      >
      <v-list-item v-if="oneOff">
        <template v-slot:prepend><v-icon icon="mdi-flag-outline"></v-icon></template>
        {{ PRIORITY[jobDefinition.criticality] ?? jobDefinition.criticality }} priority
      </v-list-item>
    </v-list>
    <!-- Vuetify 4 sliders have no side margin; px-4 lines the labels up with the list. -->
    <v-slider
      v-if="jobDefinition.value_min < jobDefinition.value_max"
      class="px-4"
      hoist
      step="1"
      thumb-label
      v-model="value"
      :min="jobDefinition.value_min"
      :max="jobDefinition.value_max"
    >
      <template v-slot:prepend>{{ jobDefinition.value_min }}</template>
      <template v-slot:append>{{ jobDefinition.value_max }}</template>
    </v-slider>
    <v-card-actions>
      <v-btn v-on:click="onClose" :disabled="busy !== null">Cancel</v-btn>
      <v-spacer></v-spacer>
      <!-- Snoozing moves a due date; a job without one has nothing to move,
           and a one-off job's deadline is changed by editing it. -->
      <v-menu v-if="scheduled && !oneOff" location="top end">
        <template v-slot:activator="{ props }">
          <v-btn
            v-bind="props"
            v-on:pointerenter="regularJobStore.prefetchSnoozeOptions(jobDefinition)"
            v-on:focus="regularJobStore.prefetchSnoozeOptions(jobDefinition)"
            color="secondary"
            prepend-icon="mdi-sleep"
            :loading="busy === 'snooze'"
            :disabled="syncing || busy === 'claim'"
            >Snooze</v-btn
          >
        </template>
        <v-list min-width="220" density="comfortable">
          <v-list-subheader>Snooze until</v-list-subheader>
          <template v-if="snoozeState?.options">
            <v-list-item
              v-for="option in snoozeState.options"
              :key="option.label"
              :value="option.date"
              :disabled="busy !== null"
              v-on:click="snooze(option.date)"
            >
              <v-list-item-title
                ><d-date-display variant="natural">{{
                  option.date
                }}</d-date-display></v-list-item-title
              >
              <template v-if="snoozingTo === option.date" v-slot:append>
                <v-progress-circular indeterminate size="18" width="2" />
              </template>
            </v-list-item>
            <v-list-item v-if="snoozeState.options.length === 0" disabled>
              <v-list-item-title>No later dates available</v-list-item-title>
            </v-list-item>
          </template>
          <v-list-item
            v-else-if="snoozeState?.error"
            prepend-icon="mdi-refresh"
            v-on:click.stop="regularJobStore.prefetchSnoozeOptions(jobDefinition)"
          >
            <v-list-item-title>Couldn't load dates</v-list-item-title>
            <v-list-item-subtitle>Tap to try again</v-list-item-subtitle>
          </v-list-item>
          <template v-else>
            <!-- Still on its way: same shape as the dates, so nothing jumps. -->
            <v-skeleton-loader
              v-for="n in 4"
              :key="n"
              type="list-item"
              color="transparent"
              aria-hidden="true"
            />
          </template>
        </v-list>
      </v-menu>
      <v-btn
        v-on:click="claim"
        prepend-icon="mdi-check"
        color="primary"
        :loading="busy === 'claim' || syncing"
        :disabled="busy === 'snooze' || !!waitingFor"
        >Claim</v-btn
      >
    </v-card-actions>
  </v-card>
</template>
