<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { toast } from 'vue-sonner'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import { useCapacityStore } from '@/stores/capacity'
import SlotLoadInput from './SlotLoadInput.vue'
import VariationPrompt from './VariationPrompt.vue'
import {
  ANCHOR_TITLES,
  WEEKDAY_LETTERS,
  WEEKDAY_NAMES,
  draftProblem,
  fromCommitment,
  milestoneProblem,
  milestoneRequests,
  newDraft,
  newMilestone,
  newPart,
  newPhase,
  newRepeat,
  partRequests,
  validationMessage,
  type CommitmentDraft,
  type Decision,
  type MilestoneAnchor,
  type PartPlan,
  type Preview,
  type Question
} from './draft'

// Adds or changes a commitment. As it changes, the draft is previewed (after
// a short pause) and the result emitted, so the calendar can show it; nothing
// is saved until Save. Saving a changed pattern may ask about occurrences
// that were moved one by one. Milestones are saved with it.
const { commitmentId, start, end, defaultDate, focusPartId = null } = defineProps<{
  commitmentId: number | null
  start: string // the range to preview
  end: string
  defaultDate: string
  focusPartId?: number | null // scrolled to on opening
}>()
const emit = defineEmits<{
  preview: [result: Preview | null, draft: { name: string; tentative: boolean }]
  saved: []
  close: []
}>()

const capacityStore = useCapacityStore()
const draft = ref<CommitmentDraft | null>(null)
const loadError = ref<string | null>(null)
const tagSuggestions = ref<string[]>([])

onMounted(async () => {
  capacityStore.fetchTags().then((tags) => (tagSuggestions.value = tags))
  if (commitmentId === null) {
    await capacityStore.loadHomes()
    const homes = capacityStore.homes ?? []
    draft.value = newDraft(homes.length === 1 ? (homes[0]?.id ?? null) : null, defaultDate)
    return
  }
  const { data, error } = await client.GET('/api/capacity/v1/commitments/{commitment_id}', {
    params: { path: { commitment_id: commitmentId } },
    headers: getHeaders()
  })
  if (!data) {
    loadError.value = apiErrorMessage(error, 'Could not load the commitment')
    return
  }
  draft.value = fromCommitment(data)
  const focus = draft.value.parts.find((part) => part.id === focusPartId)
  if (focus) {
    await nextTick()
    document.getElementById(`editor-part-${focus.key}`)?.scrollIntoView({ block: 'start' })
  }
})

const problem = computed(() => (draft.value ? draftProblem(draft.value) : null))
const saveProblem = computed(() =>
  draft.value ? problem.value || milestoneProblem(draft.value) : null
)

let shown: Preview | null = null
function emitPreview(result: Preview | null) {
  shown = result
  const d = draft.value
  emit('preview', result, { name: d?.name.trim() ?? '', tentative: d?.status === 'tentative' })
}
// The name only labels the draft, so it needs no new preview.
watch(
  () => draft.value?.name,
  () => emitPreview(shown)
)

// Preview after a pause in typing; only the latest answer counts.
const plans = ref<PartPlan[]>([])
const previewError = ref<string | null>(null)
const previewing = ref(false)
let timer: ReturnType<typeof setTimeout> | undefined
let sequence = 0
async function preview() {
  const d = draft.value
  if (!d || problem.value) {
    emitPreview(null)
    return
  }
  const mine = ++sequence
  previewing.value = true
  const { data, error } = await client.POST('/api/capacity/v1/preview', {
    body: {
      ...(d.id !== null ? { commitment_id: d.id } : { home_id: d.home_id }),
      status: d.status,
      parts: partRequests(d),
      start,
      end
    },
    headers: getHeaders()
  })
  if (mine !== sequence) return
  previewing.value = false
  if (data) {
    previewError.value = null
    plans.value = data.plans
    emitPreview(data)
  } else {
    previewError.value = validationMessage(error, 'Could not preview this')
    emitPreview(null)
  }
}
watch(
  () => JSON.stringify([draft.value?.home_id, draft.value?.status, draft.value && partRequests(draft.value), start, end]),
  () => {
    clearTimeout(timer)
    timer = setTimeout(preview, 400)
  }
)
onBeforeUnmount(() => {
  clearTimeout(timer)
  sequence++
  emitPreview(null)
})

const planNotes = computed(() =>
  plans.value
    .map((plan) => {
      const notes = []
      if (plan.split) notes.push(`${plan.kept} past ${plan.kept === 1 ? 'occurrence stays' : 'occurrences stay'} as they were; the change applies from the next`)
      if (plan.moved) notes.push(`${plan.moved} move with the pattern`)
      if (plan.added && plan.part_id !== null) notes.push(`${plan.added} added`)
      if (plan.removed) notes.push(`${plan.removed} removed`)
      const asks = plan.questions.length
      if (asks) notes.push(`${asks} moved one by one: you'll be asked about ${asks === 1 ? 'it' : 'them'}`)
      return notes.length ? `${plan.name}: ${notes.join('; ')}.` : ''
    })
    .filter(Boolean)
)

// Saving.
const saving = ref(false)
const questions = ref<Question[] | null>(null)
async function save(decisions: Decision[] = []) {
  const d = draft.value
  if (!d || saveProblem.value || !d.name.trim()) return
  saving.value = true
  try {
    if (d.id === null) {
      const { data, error } = await client.POST('/api/capacity/v1/commitments', {
        body: {
          home_id: d.home_id as number,
          name: d.name.trim(),
          description: d.description,
          status: d.status,
          tags: d.tags,
          parts: partRequests(d),
          milestones: milestoneRequests(d)
        },
        headers: getHeaders()
      })
      if (!data) throw new Error(validationMessage(error, 'Could not save'))
    } else {
      const { data, error, response } = await client.PATCH(
        '/api/capacity/v1/commitments/{commitment_id}',
        {
          params: { path: { commitment_id: d.id } },
          body: {
            name: d.name.trim(),
            description: d.description,
            status: d.status,
            tags: d.tags,
            parts: partRequests(d),
            milestones: milestoneRequests(d),
            decisions
          },
          headers: getHeaders()
        }
      )
      if (response.status === 409 && error && 'plans' in error) {
        questions.value = error.plans.flatMap((plan) => plan.questions)
        return
      }
      if (!data) throw new Error(validationMessage(error, 'Could not save'))
    }
    toast.success('Saved')
    emit('saved')
  } catch (e) {
    toast.error((e as Error).message)
  } finally {
    saving.value = false
  }
}
function decide(decisions: Decision[]) {
  questions.value = null
  save(decisions)
}

const deleting = ref(false)
async function remove() {
  const d = draft.value
  if (!d || d.id === null) return
  deleting.value = true
  const { response, error } = await client.DELETE('/api/capacity/v1/commitments/{commitment_id}', {
    params: { path: { commitment_id: d.id } },
    headers: getHeaders()
  })
  deleting.value = false
  if (!response.ok) {
    toast.error(apiErrorMessage(error, 'Could not delete'))
    return
  }
  toast.success('Deleted')
  emit('saved')
}
const confirmDelete = ref(false)

function removePart(index: number) {
  const d = draft.value
  const [part] = d?.parts.splice(index, 1) ?? []
  // Its milestones go with it.
  if (d && part) d.milestones = d.milestones.filter((m) => m.partKey !== part.key)
}
const anchorItems = Object.entries(ANCHOR_TITLES).map(([value, title]) => ({
  value: value as MilestoneAnchor,
  title
}))
function partName(key: number | null): string {
  return draft.value?.parts.find((part) => part.key === key)?.name || 'Main'
}
function repeats(key: number | null): boolean {
  return !!draft.value?.parts.find((part) => part.key === key)?.repeat
}

function addPart() {
  draft.value?.parts.push(newPart(defaultDate, `Part ${(draft.value?.parts.length ?? 0) + 1}`))
}
function toggleWeekday(days: number[], day: number) {
  const at = days.indexOf(day)
  if (at >= 0) days.splice(at, 1)
  else days.push(day)
  days.sort()
}
const repeatItems = [
  { value: null, title: 'Once' },
  { value: 'day', title: 'Every few days' },
  { value: 'week', title: 'Every few weeks' }
]
function setRepeat(part: CommitmentDraft['parts'][number], unit: 'day' | 'week' | null) {
  if (unit === null) part.repeat = null
  else if (part.repeat) part.repeat.unit = unit
  else part.repeat = { ...newRepeat(part.start_date), unit }
}
</script>
<template>
  <div class="editor">
    <div class="editor__head">
      <div class="text-title-medium">{{ commitmentId === null ? 'New commitment' : 'Edit commitment' }}</div>
      <v-spacer />
      <v-btn icon="mdi-close" variant="text" size="small" aria-label="Close" @click="emit('close')" />
    </div>

    <v-alert v-if="loadError" type="error" variant="tonal" class="ma-3">{{ loadError }}</v-alert>
    <div v-else-if="!draft" class="pa-6 text-center"><v-progress-circular indeterminate /></div>

    <template v-else>
      <div class="editor__body">
        <v-select
          v-if="draft.id === null"
          v-model="draft.home_id"
          :items="capacityStore.homes ?? []"
          item-title="name"
          item-value="id"
          label="Home"
          hint="Everyone in the home takes on the commitment."
          persistent-hint
          density="comfortable"
        />
        <v-text-field v-model="draft.name" label="Name" density="comfortable" maxlength="128" />
        <v-textarea v-model="draft.description" label="Description" rows="2" auto-grow density="comfortable" />
        <v-switch
          :model-value="draft.status === 'tentative'"
          label="Tentative (pencilled in)"
          color="primary"
          density="compact"
          hide-details
          @update:model-value="(on) => draft && (draft.status = on ? 'tentative' : 'confirmed')"
        />
        <v-combobox
          v-model="draft.tags"
          :items="tagSuggestions"
          label="Tags"
          multiple
          chips
          closable-chips
          density="comfortable"
          hint="Types of work, for totals: legal, theatre…"
          persistent-hint
          class="mt-2"
        />

        <v-card
          v-for="(part, p) in draft.parts"
          :id="`editor-part-${part.key}`"
          :key="part.key"
          variant="outlined"
          class="mt-4 pa-3"
        >
          <div class="d-flex align-center ga-2">
            <v-text-field
              v-model="part.name"
              label="Part"
              density="compact"
              hide-details
              maxlength="128"
            />
            <v-btn
              v-if="draft.parts.length > 1"
              icon="mdi-delete-outline"
              variant="text"
              size="small"
              :aria-label="`Remove ${part.name}`"
              @click="removePart(p)"
            />
          </div>
          <div class="editor__row mt-3">
            <label>
              <span class="text-body-small">Starts</span>
              <input v-model="part.start_date" type="date" class="plain-input" />
            </label>
            <label>
              <span class="text-body-small">Days</span>
              <input v-model.number="part.main.days" type="number" min="1" max="366" class="plain-input" />
            </label>
          </div>
          <div class="text-body-small text-medium-emphasis mt-3">On</div>
          <div class="editor__weekdays" role="group" aria-label="Days of the week that count">
            <button
              v-for="(letter, day) in WEEKDAY_LETTERS"
              :key="day"
              type="button"
              class="editor__weekday"
              :class="{ 'editor__weekday--on': part.main.weekdays.includes(day) }"
              :aria-pressed="part.main.weekdays.includes(day)"
              :aria-label="WEEKDAY_NAMES[day]"
              @click="toggleWeekday(part.main.weekdays, day)"
            >
              {{ letter }}
            </button>
          </div>
          <SlotLoadInput v-model="part.main.load" label="Load" class="mt-4" />

          <div class="editor__row mt-3">
            <label>
              <span class="text-body-small">Repeats</span>
              <select
                class="plain-input"
                :value="part.repeat?.unit ?? ''"
                @change="(e) => setRepeat(part, ((e.target as HTMLSelectElement).value || null) as 'day' | 'week' | null)"
              >
                <option v-for="item in repeatItems" :key="String(item.value)" :value="item.value ?? ''">
                  {{ item.title }}
                </option>
              </select>
            </label>
            <label v-if="part.repeat">
              <span class="text-body-small">Every</span>
              <span class="d-flex align-center ga-1">
                <input v-model.number="part.repeat.every" type="number" min="1" max="365" class="plain-input" />
                {{ part.repeat.unit === 'week' ? 'weeks' : 'days' }}
              </span>
            </label>
          </div>
          <div v-if="part.repeat" class="editor__row mt-2">
            <label>
              <span class="text-body-small">Ends</span>
              <select v-model="part.repeat.ends" class="plain-input">
                <option value="count">After a number of times</option>
                <option value="until">On a date</option>
              </select>
            </label>
            <label v-if="part.repeat.ends === 'count'">
              <span class="text-body-small">Times</span>
              <input v-model.number="part.repeat.count" type="number" min="1" max="500" class="plain-input" />
            </label>
            <label v-else>
              <span class="text-body-small">Last on or before</span>
              <input v-model="part.repeat.until" type="date" class="plain-input" />
            </label>
          </div>

          <template v-for="phase in (['preparation', 'wrap_up'] as const)" :key="phase">
            <v-switch
              :model-value="part[phase] !== null"
              :label="phase === 'preparation' ? 'Preparation before' : 'Wrap-up after'"
              color="primary"
              density="compact"
              hide-details
              class="mt-2"
              @update:model-value="(on) => (part[phase] = on ? newPhase(50) : null)"
            />
            <div v-if="part[phase]" class="editor__phase">
              <label class="editor__days">
                <span class="text-body-small">Days</span>
                <input v-model.number="part[phase]!.days" type="number" min="1" max="366" class="plain-input" />
              </label>
              <SlotLoadInput v-model="part[phase]!.load" label="Load" />
            </div>
          </template>
        </v-card>
        <v-btn variant="text" prepend-icon="mdi-plus" class="mt-2" @click="addPart">Add a part</v-btn>

        <div class="text-title-small mt-4">Milestones</div>
        <div class="text-body-small text-medium-emphasis">
          Points to check that preparation is on track. They follow their part when it moves.
        </div>
        <div v-for="(milestone, m) in draft.milestones" :key="milestone.key" class="editor__milestone">
          <div class="d-flex align-center ga-2">
            <v-text-field
              v-model="milestone.name"
              label="Milestone"
              density="compact"
              hide-details
              maxlength="128"
            />
            <v-btn
              icon="mdi-delete-outline"
              variant="text"
              size="small"
              :aria-label="`Remove ${milestone.name || 'milestone'}`"
              @click="draft.milestones.splice(m, 1)"
            />
          </div>
          <div class="editor__when mt-2">
            <template v-if="milestone.anchor !== 'date'">
              <input
                v-model.number="milestone.days"
                type="number"
                min="0"
                max="366"
                class="plain-input"
                aria-label="Days"
              />
              <select
                class="plain-input"
                aria-label="Before or after"
                :value="milestone.after ? 'after' : 'before'"
                @change="(e) => (milestone.after = (e.target as HTMLSelectElement).value === 'after')"
              >
                <option value="before">days before</option>
                <option value="after">days after</option>
              </select>
            </template>
            <span v-else class="text-body-medium">On</span>
            <select v-model="milestone.anchor" class="plain-input" aria-label="From">
              <option v-for="item in anchorItems" :key="item.value" :value="item.value">
                {{ item.title }}
              </option>
            </select>
            <input
              v-if="milestone.anchor === 'date'"
              v-model="milestone.date"
              type="date"
              class="plain-input"
              aria-label="Date"
            />
          </div>
          <div v-if="milestone.anchor !== 'date'" class="editor__row mt-2">
            <label v-if="draft.parts.length > 1">
              <span class="text-body-small">Of</span>
              <select v-model="milestone.partKey" class="plain-input">
                <option v-for="part in draft.parts" :key="part.key" :value="part.key">
                  {{ partName(part.key) }}
                </option>
              </select>
            </label>
            <v-checkbox
              v-if="repeats(milestone.partKey)"
              v-model="milestone.per_occurrence"
              label="Every time"
              density="compact"
              hide-details
            />
          </div>
        </div>
        <v-btn
          variant="text"
          prepend-icon="mdi-flag-plus-outline"
          class="mt-1"
          @click="draft.milestones.push(newMilestone(draft))"
        >
          Add a milestone
        </v-btn>

        <div class="text-body-small mt-3" aria-live="polite">
          <div v-if="saveProblem" class="text-medium-emphasis">{{ saveProblem }}.</div>
          <div v-else-if="previewError" class="text-error">{{ previewError }}</div>
          <div v-else-if="previewing" class="text-medium-emphasis">Showing it on the calendar…</div>
          <div v-else class="text-medium-emphasis">
            Shown on the calendar, outlined where it takes someone over capacity.
          </div>
          <div v-for="note in planNotes" :key="note" class="mt-1">{{ note }}</div>
        </div>
      </div>

      <div class="editor__actions">
        <v-btn
          v-if="draft.id !== null"
          color="error"
          variant="text"
          :loading="deleting"
          @click="confirmDelete = true"
        >
          Delete
        </v-btn>
        <v-spacer />
        <v-btn variant="text" @click="emit('close')">Cancel</v-btn>
        <v-btn
          color="primary"
          variant="flat"
          :loading="saving"
          :disabled="!!saveProblem || !draft.name.trim() || !!previewError"
          @click="save()"
        >
          Save
        </v-btn>
      </div>
    </template>

    <VariationPrompt
      v-if="questions"
      :questions="questions"
      @decide="decide"
      @cancel="questions = null"
    />
    <v-dialog v-model="confirmDelete" max-width="360">
      <v-card title="Delete this commitment?" text="Its load comes off everyone in the home.">
        <template #actions>
          <v-btn @click="confirmDelete = false">Keep it</v-btn>
          <v-btn color="error" @click="confirmDelete = false; remove()">Delete</v-btn>
        </template>
      </v-card>
    </v-dialog>
  </div>
</template>
<style scoped>
.editor {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}
.editor__head {
  display: flex;
  align-items: center;
  padding: 8px 8px 8px 16px;
}
.editor__body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 4px 16px 16px;
}
.editor__actions {
  display: flex;
  gap: 8px;
  padding: 8px 16px;
  border-top: 1px solid rgba(255, 255, 255, 0.12);
}
.editor__row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.editor__row label,
.editor__days {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.editor__phase {
  display: grid;
  grid-template-columns: 5rem 1fr;
  gap: 8px;
  align-items: end;
  margin-left: 8px;
}
.editor__milestone {
  margin-top: 12px;
  padding-left: 8px;
  border-left: 2px solid rgba(255, 255, 255, 0.24);
}
.editor__when {
  display: flex;
  gap: 8px;
  align-items: center;
}
.editor__when input[type='number'] {
  width: 4.5rem;
  flex: none;
}
.editor__weekdays {
  display: flex;
  gap: 4px;
  margin-top: 2px;
}
.editor__weekday {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, 0.24);
  color: inherit;
  font: inherit;
  cursor: pointer;
}
.editor__weekday--on {
  background: rgb(var(--v-theme-primary));
  color: rgb(var(--v-theme-on-primary));
  border-color: transparent;
}
.editor__weekday:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 2px;
}
.plain-input {
  width: 100%;
}
</style>
