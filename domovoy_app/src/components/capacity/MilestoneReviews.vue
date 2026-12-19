<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { differenceInCalendarDays, format, parseISO } from 'date-fns'
import { toast } from 'vue-sonner'
import { useCapacityStore } from '@/stores/capacity'
import { milestoneStatus, type Milestone, type MilestoneReview } from './utilisation'

// Milestones to review: overdue ones first, then those due in the next two
// weeks. "Needs change" takes a note and can open the commitment's editor at
// its part.
const { personId, today } = defineProps<{ personId: number; today: string }>()
const emit = defineEmits<{
  edit: [commitmentId: number, partId: number | null]
  show: [day: string]
}>()

const capacityStore = useCapacityStore()
watch(
  () => personId,
  (id) => capacityStore.loadReviews(id),
  { immediate: true }
)

const groups = computed(() => {
  const all = capacityStore.reviews ?? []
  return [
    { title: 'Overdue', items: all.filter((m) => m.due_date < today) },
    { title: 'Next two weeks', items: all.filter((m) => m.due_date >= today) }
  ].filter((group) => group.items.length)
})

function when(milestone: Milestone): string {
  const days = differenceInCalendarDays(parseISO(milestone.due_date), parseISO(today))
  const date = format(parseISO(milestone.due_date), 'EEE d MMM')
  if (days === 0) return `${date}, today`
  if (days === 1) return `${date}, tomorrow`
  if (days < 0) return `${date}, ${-days} ${days === -1 ? 'day' : 'days'} ago`
  return `${date}, in ${days} days`
}

const saving = ref<number | null>(null)
async function review(milestone: Milestone, value: MilestoneReview, notes = '') {
  saving.value = milestone.id
  const error = await capacityStore.review(milestone.id, value, notes)
  saving.value = null
  if (error) toast.error(error)
  return !error
}

// "Needs change": a note, then perhaps straight to the editor.
const changing = ref<Milestone | null>(null)
const notes = ref('')
function askChange(milestone: Milestone) {
  changing.value = milestone
  notes.value = milestone.review === 'needs_change' ? milestone.review_notes : ''
}
async function needsChange(edit: boolean) {
  const milestone = changing.value
  if (!milestone) return
  changing.value = null
  if ((await review(milestone, 'needs_change', notes.value.trim())) && edit) {
    emit('edit', milestone.commitment_id, milestone.part_id)
  }
}
</script>
<template>
  <section class="reviews" aria-labelledby="reviews-title">
    <h2 id="reviews-title" class="text-title-small reviews__title">Milestones to review</h2>
    <v-alert v-if="capacityStore.reviewsError" type="error" variant="tonal" density="compact">
      {{ capacityStore.reviewsError }}
    </v-alert>
    <div v-else-if="!capacityStore.reviews" class="pa-4 text-center">
      <v-progress-circular indeterminate size="24" />
    </div>
    <p v-else-if="!groups.length" class="text-body-small text-medium-emphasis">
      Nothing overdue or due in the next two weeks.
    </p>
    <template v-for="group in groups" :key="group.title">
      <h3 class="text-label-medium text-medium-emphasis reviews__group">{{ group.title }}</h3>
      <article v-for="m in group.items" :key="m.id" class="reviews__item">
        <button type="button" class="reviews__what" :title="`Show ${when(m)}`" @click="emit('show', m.due_date)">
          <v-icon
            :icon="milestoneStatus(m, today).icon"
            :color="milestoneStatus(m, today).color"
            size="small"
            class="mt-1"
          />
          <span>
            <span class="text-body-medium font-weight-medium d-block">{{ m.name }}</span>
            <span class="text-body-small text-medium-emphasis d-block">
              {{ m.commitment_name }}<template v-if="m.part_name"> · {{ m.part_name }}</template>
            </span>
            <span class="text-body-small d-block">{{ when(m) }} · {{ milestoneStatus(m, today).title }}</span>
            <span v-if="m.review_notes" class="text-body-small d-block reviews__notes">
              “{{ m.review_notes }}”<template v-if="m.reviewed_by_name"> — {{ m.reviewed_by_name }}</template>
            </span>
          </span>
        </button>
        <div v-if="m.can_review" class="reviews__actions">
          <v-btn
            size="small"
            :variant="m.review === 'on_track' ? 'flat' : 'tonal'"
            prepend-icon="mdi-check"
            :aria-pressed="m.review === 'on_track'"
            :loading="saving === m.id"
            @click="review(m, m.review === 'on_track' ? 'pending' : 'on_track')"
          >
            On track
          </v-btn>
          <v-btn
            size="small"
            :variant="m.review === 'needs_change' ? 'flat' : 'text'"
            prepend-icon="mdi-alert-outline"
            :aria-pressed="m.review === 'needs_change'"
            :disabled="saving === m.id"
            @click="askChange(m)"
          >
            Needs change
          </v-btn>
        </div>
      </article>
    </template>

    <v-dialog :model-value="changing !== null" max-width="420" @update:model-value="changing = null">
      <v-card v-if="changing" :title="`${changing.name}: needs change`">
        <v-card-text>
          <v-textarea
            v-model="notes"
            label="What needs to change"
            rows="3"
            auto-grow
            maxlength="4000"
            autofocus
          />
        </v-card-text>
        <v-card-actions>
          <v-btn @click="changing = null">Cancel</v-btn>
          <v-spacer />
          <v-btn @click="needsChange(false)">Save</v-btn>
          <v-btn color="primary" variant="flat" @click="needsChange(true)">Save and edit</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </section>
</template>
<style scoped>
.reviews {
  padding: 12px 16px;
}
.reviews__title {
  margin-bottom: 8px;
}
.reviews__group {
  margin: 12px 0 4px;
}
.reviews__item {
  padding: 8px 0;
  border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}
.reviews__what {
  display: flex;
  gap: 8px;
  width: 100%;
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.reviews__what:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 2px;
}
.reviews__notes {
  font-style: italic;
}
.reviews__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  margin: 6px 0 0 28px;
}
</style>
