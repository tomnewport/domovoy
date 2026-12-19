<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
import { addDays, format, parseISO } from 'date-fns'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import { validationMessage, type Commitment } from './draft'

// Changes one occurrence of a part: moves it, changes its length or cancels
// it. The pattern stays as it is; editing the pattern later asks about it.
const { target } = defineProps<{
  target: { commitmentId: number; partId: number; index: number }
}>()
const emit = defineEmits<{ saved: []; close: [] }>()

const commitment = ref<Commitment | null>(null)
const error = ref<string | null>(null)
const start = ref('')
const length = ref<number | null>(null)
const cancelled = ref(false)

const part = computed(() => commitment.value?.parts.find((p) => p.id === target.partId))
const occurrence = computed(() => part.value?.occurrences.find((o) => o.index === target.index))

onMounted(async () => {
  const { data, error: e } = await client.GET('/api/capacity/v1/commitments/{commitment_id}', {
    params: { path: { commitment_id: target.commitmentId } },
    headers: getHeaders()
  })
  if (!data) {
    error.value = apiErrorMessage(e, 'Could not load the commitment')
    return
  }
  commitment.value = data
  const o = occurrence.value
  if (o) {
    start.value = o.start
    length.value = o.length_override
    cancelled.value = o.cancelled
  }
})

const day = (value: string) => format(parseISO(value), 'EEE d MMM yyyy')
const ends = computed(() => {
  const days = length.value || part.value?.main.days || 1
  return start.value ? day(format(addDays(parseISO(start.value), days - 1), 'yyyy-MM-dd')) : ''
})

const saving = ref(false)
async function save(body: { start?: string; length_override?: number | null; cancelled?: boolean }) {
  saving.value = true
  const { data, error: e } = await client.PATCH('/api/capacity/v1/parts/{part_id}/occurrences/{index}', {
    params: { path: { part_id: target.partId, index: target.index } },
    body,
    headers: getHeaders()
  })
  saving.value = false
  if (!data) {
    toast.error(validationMessage(e, 'Could not save'))
    return
  }
  toast.success('Saved')
  emit('saved')
}
const saveChanges = () =>
  save({ start: start.value, length_override: length.value || null, cancelled: cancelled.value })
const reset = () => {
  const o = occurrence.value
  if (o) save({ start: o.nominal_date, length_override: null, cancelled: false })
}
</script>
<template>
  <v-dialog :model-value="true" max-width="420" @update:model-value="emit('close')">
    <v-card :title="commitment ? `${commitment.name}: ${part?.name ?? ''}` : 'Occurrence'">
      <v-card-text>
        <v-alert v-if="error" type="error" variant="tonal">{{ error }}</v-alert>
        <v-progress-circular v-else-if="!commitment" indeterminate />
        <div v-else-if="!occurrence">This occurrence no longer exists.</div>
        <template v-else>
          <p class="text-body-medium mb-3">
            The pattern puts this one on {{ day(occurrence.nominal_date) }}. Changes here are to
            this occurrence only.
          </p>
          <div class="occurrence__row">
            <label>
              <span class="text-body-small">Starts</span>
              <input v-model="start" type="date" class="plain-input" />
            </label>
            <label>
              <span class="text-body-small">Days</span>
              <input
                v-model.number="length"
                type="number"
                min="1"
                max="366"
                :placeholder="String(part?.main.days ?? '')"
                class="plain-input"
              />
            </label>
          </div>
          <div class="text-body-small text-medium-emphasis mt-1">Ends {{ ends }}</div>
          <v-switch v-model="cancelled" label="Cancelled" color="primary" hide-details density="compact" />
        </template>
      </v-card-text>
      <v-card-actions>
        <v-btn v-if="occurrence" variant="text" :disabled="saving" @click="reset">As the pattern</v-btn>
        <v-spacer />
        <v-btn @click="emit('close')">Cancel</v-btn>
        <v-btn color="primary" variant="flat" :loading="saving" :disabled="!occurrence || !start" @click="saveChanges">
          Save
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
<style scoped>
.occurrence__row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.occurrence__row label {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
</style>
