<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { format } from 'date-fns'
import { toast } from 'vue-sonner'
import type { SubmitEventPromise } from 'vuetify'
import { useHomesStore } from '@/stores/homes'
import { useRegularJobStore, type RegularJobDefinition } from '@/stores/regular-job'
import { isOneOff, ONE_OFF_ICON } from './utils'
import DeactivateJob from './DeactivateJob.vue'

// Set up a job that's done once, by anyone in the home, in one short form:
// a title and everything else optional, with points (60) and priority
// (medium) filled in. Passing `job` edits that one-off job instead.
const open = defineModel<boolean>({ required: true })
const { job = null } = defineProps<{ job?: RegularJobDefinition | null }>()

const homesStore = useHomesStore()
const jobStore = useRegularJobStore()

const homeId = ref<number | null>(null)
const name = ref('')
const description = ref('')
const points = ref('60')
const priority = ref<'L' | 'M' | 'H'>('M')
const startDate = ref('')
const dueDate = ref('')
const blockedBy = ref<number | null>(null)
const saving = ref(false)
const error = ref<string | null>(null)

// A date input's value ("2027-03-05") for a stored date-time, in local time.
const asDateInput = (iso?: string | null) => (iso ? format(new Date(iso), 'yyyy-MM-dd') : '')

// Fresh each time it opens: blank for a new job, or the job's values.
watch(
  open,
  (isOpen) => {
    if (!isOpen) return
    error.value = null
    homeId.value = job?.home ?? homesStore.homes?.[0]?.id ?? null
    name.value = job?.name ?? ''
    description.value = job?.description ?? ''
    points.value = String(job?.value_default ?? 60)
    priority.value = (job?.criticality as 'L' | 'M' | 'H' | undefined) ?? 'M'
    startDate.value = asDateInput(job?.next_assigned_start_date)
    dueDate.value = asDateInput(job?.next_assigned_due_date)
    // Only a prerequisite that's still to be done: once it is, there's
    // nothing left to wait for.
    blockedBy.value = job?.waiting_for ?? null
  },
  { immediate: true }
)
// A job can only wait for another in its own home.
watch(homeId, () => {
  if (!job) blockedBy.value = null
})

const homes = computed(() => homesStore.homes ?? [])
// Whether `candidate` already waits, directly or along a chain, for the job
// being edited: it couldn't then also be this job's prerequisite.
function waitsForThis(candidate: RegularJobDefinition) {
  const seen = new Set<number>()
  let link: RegularJobDefinition | undefined = candidate
  while (link?.blocked_by && !seen.has(link.id as number)) {
    if (link.blocked_by === job?.id) return true
    seen.add(link.id as number)
    link = jobStore.definitions.find((d) => d.id === link?.blocked_by)
  }
  return false
}
// Open one-off jobs in the same home that this one could wait for.
const waitable = computed(() =>
  jobStore.definitions
    .filter(
      (d) => isOneOff(d) && d.home === homeId.value && d.id !== job?.id && !(job && waitsForThis(d))
    )
    .sort((a, b) => a.name.localeCompare(b.name))
)

const rules = {
  required: (v: string) => !!v.trim() || 'Give it a title',
  points: (v: string) =>
    (/^\d+$/.test(v) && Number(v) <= 1000) || 'A whole number of points, up to 1000',
  afterStart: (v: string) =>
    !v || !startDate.value || v >= startDate.value || "The deadline can't be before the start"
}

async function save(event: SubmitEventPromise) {
  if (saving.value || !(await event).valid || homeId.value === null) return
  saving.value = true
  error.value = null
  try {
    const saved = await jobStore.saveOneOff({
      homeId: homeId.value,
      id: job?.id ?? undefined,
      job: {
        name: name.value.trim(),
        description: description.value.trim(),
        value: Number(points.value),
        priority: priority.value,
        start_date: startDate.value || null,
        due_date: dueDate.value || null,
        blocked_by: blockedBy.value
      }
    })
    toast.success(job ? `${saved.name} saved` : `${saved.name} added`)
    open.value = false
  } catch (err) {
    error.value = err instanceof Error ? err.message : 'Could not save the job.'
  } finally {
    saving.value = false
  }
}
</script>
<template>
  <v-dialog v-model="open" max-width="520" scrollable>
    <v-form validate-on="submit lazy" @submit.prevent="save">
      <v-card>
        <v-card-title class="d-flex align-center ga-2">
          <v-icon :icon="ONE_OFF_ICON" color="primary" size="20" />
          {{ job ? 'Edit one-off job' : 'New one-off job' }}
        </v-card-title>
        <v-card-text class="d-flex flex-column ga-3">
          <v-select
            v-if="!job && homes.length > 1"
            v-model="homeId"
            :items="homes"
            item-title="name"
            item-value="id"
            label="Home"
            variant="outlined"
            density="comfortable"
            hide-details
          />
          <v-text-field
            v-model="name"
            label="Title"
            variant="outlined"
            density="comfortable"
            :rules="[rules.required]"
            autofocus
          />
          <v-textarea
            v-model="description"
            label="Description (optional)"
            variant="outlined"
            density="comfortable"
            rows="2"
            auto-grow
            hide-details
          />
          <v-text-field
            v-model="points"
            label="Points"
            type="number"
            inputmode="numeric"
            min="0"
            max="1000"
            variant="outlined"
            density="comfortable"
            :rules="[rules.points]"
          />
          <div role="group" aria-labelledby="one-off-priority">
            <div id="one-off-priority" class="text-body-small text-medium-emphasis mb-1">
              Priority
            </div>
            <v-btn-toggle
              v-model="priority"
              mandatory
              divided
              variant="outlined"
              density="comfortable"
              class="w-100"
            >
              <v-btn value="L" class="flex-grow-1">Low</v-btn>
              <v-btn value="M" class="flex-grow-1">Medium</v-btn>
              <v-btn value="H" class="flex-grow-1">High</v-btn>
            </v-btn-toggle>
          </div>
          <div class="d-flex ga-3">
            <v-text-field
              v-model="startDate"
              label="Start (optional)"
              type="date"
              variant="outlined"
              density="comfortable"
              clearable
              hide-details="auto"
            />
            <v-text-field
              v-model="dueDate"
              label="Deadline (optional)"
              type="date"
              :min="startDate || undefined"
              variant="outlined"
              density="comfortable"
              clearable
              :rules="[rules.afterStart]"
              hide-details="auto"
            />
          </div>
          <v-select
            v-model="blockedBy"
            :items="waitable"
            item-title="name"
            item-value="id"
            label="Waits for another job (optional)"
            :no-data-text="'No other one-off jobs in this home'"
            variant="outlined"
            density="comfortable"
            clearable
            hide-details
          />
          <v-alert v-if="error" type="error" variant="tonal" density="compact" :text="error" />
          <div v-if="job" class="d-flex justify-end">
            <DeactivateJob :job="job" @deactivated="open = false" />
          </div>
        </v-card-text>
        <v-card-actions>
          <v-btn :disabled="saving" @click="open = false">Cancel</v-btn>
          <v-spacer />
          <v-btn type="submit" color="primary" variant="flat" :loading="saving">
            {{ job ? 'Save' : 'Add job' }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-form>
  </v-dialog>
</template>
