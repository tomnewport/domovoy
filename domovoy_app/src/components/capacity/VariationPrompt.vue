<script setup lang="ts">
import { reactive, ref } from 'vue'
import { format, parseISO } from 'date-fns'
import { questionKey, type Decision, type Question } from './draft'

// Asked when saving a changed pattern: what to do with each occurrence that
// was moved, lengthened or cancelled on its own (docs/CAPACITY.md, "Editing
// patterns"). Occurrences that drop off the end are listed for removal.
const { questions } = defineProps<{ questions: Question[] }>()
const emit = defineEmits<{ decide: [decisions: Decision[]]; cancel: [] }>()

type Choice = 'keep_variation' | 'keep_date' | 'follow_pattern' | 'date'
const CHOICES: { value: Choice; title: string }[] = [
  { value: 'keep_variation', title: 'Keep the variation' },
  { value: 'keep_date', title: 'Keep the date' },
  { value: 'follow_pattern', title: 'Follow the pattern' },
  { value: 'date', title: 'Another date' }
]

const moving = questions.filter((q) => !q.removed)
const removing = questions.filter((q) => q.removed)
const choices = reactive(
  Object.fromEntries(
    moving.map((q) => [questionKey(q), { choice: 'keep_variation' as Choice, date: q.keep_date ?? '' }])
  )
)
const all = ref<Choice | null>(null)
function applyToAll(choice: Choice | null) {
  if (!choice) return
  for (const q of moving) {
    const c = choices[questionKey(q)]
    if (c) c.choice = choice
  }
}

const day = (value: string | null | undefined) => (value ? format(parseISO(value), 'EEE d MMM') : '')
function outcome(q: Question, choice: Choice): string {
  if (choice === 'date') return ''
  return day(q[choice])
}
function describe(q: Question): string {
  const how = []
  if (q.offset_days) how.push(`moved ${q.offset_days > 0 ? '+' : ''}${q.offset_days} ${Math.abs(q.offset_days) === 1 ? 'day' : 'days'}`)
  if (q.length_override) how.push(`${q.length_override} days long`)
  if (q.cancelled) how.push('cancelled')
  return `${q.part_name}, ${day(q.start)}: ${how.join(', ')}`
}

const valid = () => moving.every((q) => choices[questionKey(q)]?.choice !== 'date' || choices[questionKey(q)]?.date)
function decide() {
  emit('decide', [
    ...moving.map((q) => {
      const c = choices[questionKey(q)]!
      return {
        part_id: q.part_id,
        index: q.index,
        choice: c.choice,
        date: c.choice === 'date' ? c.date : null
      }
    }),
    ...removing.map((q) => ({ part_id: q.part_id, index: q.index, choice: 'remove' as const, date: null }))
  ])
}
</script>
<template>
  <v-dialog :model-value="true" max-width="560" scrollable @update:model-value="emit('cancel')">
    <v-card title="Occurrences you changed one by one">
      <v-card-text>
        <template v-if="moving.length">
          <p class="text-body-medium mb-3">
            The new pattern moves {{ moving.length === 1 ? 'an occurrence' : 'occurrences' }} you
            changed on {{ moving.length === 1 ? 'its' : 'their' }} own. Where should
            {{ moving.length === 1 ? 'it' : 'each' }} go?
          </p>
          <v-select
            v-if="moving.length > 1"
            v-model="all"
            :items="CHOICES.filter((c) => c.value !== 'date')"
            label="For all of them"
            density="compact"
            clearable
            class="mb-2"
            @update:model-value="applyToAll"
          />
          <fieldset v-for="q in moving" :key="questionKey(q)" class="prompt__question">
            <legend class="text-body-medium font-weight-medium">{{ describe(q) }}</legend>
            <v-radio-group v-model="choices[questionKey(q)]!.choice" density="compact" hide-details>
              <v-radio v-for="c in CHOICES" :key="c.value" :value="c.value">
                <template #label>
                  {{ c.title }}<span v-if="outcome(q, c.value)" class="text-medium-emphasis ml-1">· {{ outcome(q, c.value) }}</span>
                </template>
              </v-radio>
            </v-radio-group>
            <input
              v-if="choices[questionKey(q)]!.choice === 'date'"
              v-model="choices[questionKey(q)]!.date"
              type="date"
              class="plain-input ml-8"
              aria-label="Date"
            />
          </fieldset>
        </template>
        <template v-if="removing.length">
          <p class="text-body-medium mt-3">
            These drop off the end of the pattern and will be removed:
          </p>
          <ul class="ml-5 text-body-medium">
            <li v-for="q in removing" :key="questionKey(q)">{{ describe(q) }}</li>
          </ul>
        </template>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn @click="emit('cancel')">Back to editing</v-btn>
        <v-btn color="primary" variant="flat" :disabled="!valid()" @click="decide">Save</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
<style scoped>
.prompt__question {
  border: 0;
  padding: 0;
  margin: 0 0 12px;
}
</style>
