<script setup lang="ts">
// The original task-list row (the "Classic" layout): an icon for how
// pressing the job is, whose it is and when it's due. Later jobs are dimmed.
import { computed } from 'vue'
import { useRegularJobStore, type RegularJobDefinition } from '@/stores/regular-job'
import { formatNaturalDateInline } from '@/utils/dates'
import { isOneOff, JobClassification, ONE_OFF_ICON } from './utils'

const {
  job,
  onClick,
  classification,
  showDate = 'due'
} = defineProps<{
  classification: JobClassification
  job: RegularJobDefinition
  onClick: () => void
  showDate?: 'due' | 'assigned'
}>()

const jobStore = useRegularJobStore()
const oneOff = computed(() => isOneOff(job))
// A one-off job wears its own icon, in the colours of how pressing it is.
const oneOffAvatar = computed(() => {
  switch (classification) {
    case JobClassification.URGENT:
      return { bg: 'red', fg: 'white' }
    case JobClassification.PRIORITY:
      return { bg: 'blue-darken-2', fg: 'white' }
    case JobClassification.OVERDUE:
      return { bg: 'orange', fg: 'white' }
    default:
      return { bg: 'white', fg: 'blue-lighten-1' }
  }
})
// Instead of a due date: what it's waiting for, when it starts, or that it
// has no deadline.
const oneOffWhen = computed(() => {
  if (!oneOff.value) return null
  if (job.waiting_for) {
    const prerequisite = jobStore.definitions.find((d) => d.id === job.waiting_for)
    return `Waiting for ${prerequisite?.name ?? 'another job'}`
  }
  const start = job.next_assigned_start_date
  if (start && new Date(start) > new Date())
    return `Starts ${formatNaturalDateInline(new Date(start))}`
  return job.next_assigned_due_date ? null : 'No deadline'
})
</script>
<template>
  <v-list-item
    v-on:click="onClick"
    :style="{ opacity: classification === JobClassification.FUTURE ? 0.5 : 1 }"
  >
    <v-list-item-title class="d-flex">
      <span
        :style="{ maxWidth: 'calc(100vw - 150px)', overflow: 'hidden', textOverflow: 'ellipsis' }"
        >{{ job.name }}</span
      >
      <v-spacer></v-spacer>
      <span v-if="job.next_assigned_to" class="text-body-medium"
        ><d-user-display variant="short">{{ job.next_assigned_to }}</d-user-display></span
      >
    </v-list-item-title>
    <v-list-item-subtitle class="d-flex">
      <span>
        <d-home-display>{{ job.home }}</d-home-display>
      </span>
      <v-spacer></v-spacer>
      <span v-if="oneOffWhen">{{ oneOffWhen }}</span>
      <span v-else-if="classification === JobClassification.UNSCHEDULED">Not scheduled</span>
      <span v-else-if="showDate === 'due'">
        <d-date-display variant="natural">{{ job.next_assigned_due_date }}</d-date-display>
      </span>
      <span v-else-if="showDate === 'assigned'">
        assigned <d-date-display variant="natural">{{ job.next_assigned_date }}</d-date-display>
      </span>
    </v-list-item-subtitle>
    <template v-slot:prepend>
      <v-avatar
        v-if="oneOff"
        :color="oneOffAvatar.bg"
        :class="{ pulse: classification === JobClassification.URGENT }"
      >
        <v-icon :color="oneOffAvatar.fg" :icon="ONE_OFF_ICON" aria-hidden="true" />
        <span class="d-sr-only">One-off job</span>
      </v-avatar>
      <v-avatar v-else-if="classification === JobClassification.URGENT" color="red" class="pulse">
        <v-icon color="white">mdi-alert-circle</v-icon>
      </v-avatar>
      <v-avatar v-else-if="classification === JobClassification.PRIORITY" color="blue-darken-2">
        <v-icon color="white">mdi-alert-decagram</v-icon>
      </v-avatar>
      <v-avatar v-else-if="classification === JobClassification.OVERDUE" color="orange">
        <v-icon color="white">mdi-bell</v-icon>
      </v-avatar>
      <v-avatar v-else-if="classification === JobClassification.ASSIGNED" color="blue">
        <v-icon color="white">mdi-calendar-check</v-icon>
      </v-avatar>
      <v-avatar v-else-if="classification === JobClassification.IN_HOME" color="white">
        <v-icon color="blue-lighten-1">mdi-calendar-check</v-icon>
      </v-avatar>
      <v-avatar v-else-if="classification === JobClassification.FUTURE" color="white">
        <v-icon color="blue-lighten-1">mdi-calendar</v-icon>
      </v-avatar>
      <v-avatar v-else-if="classification === JobClassification.UNSCHEDULED" color="white">
        <v-icon color="blue-lighten-1">mdi-calendar-blank-outline</v-icon>
      </v-avatar>
    </template>
  </v-list-item>
</template>
