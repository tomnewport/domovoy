<script setup lang="ts">
import { computed, nextTick, onBeforeUpdate, onMounted, onUpdated, ref } from 'vue'
import { addDays, format, parseISO, startOfWeek } from 'date-fns'
import type { PersonLoad } from '@/stores/capacity'
import {
  SLOT_TITLES,
  STATUS_COLORS,
  freeStyle,
  freeText,
  freeViews,
  milestoneStatus,
  percentText,
  slotStyle,
  slotViews,
  weekStatus,
  type Bar,
  type FreeLoad,
  type Ghost,
  type Milestone,
  type SlotView,
  type WeekStatus
} from './utilisation'

// The year as week rows, Monday first. Each day shows its three slots,
// coloured by utilisation; zoomed in, rows are taller and show the
// commitments as bars. Emits `extend` as the scroll nears either end, so
// the parent can add weeks; the view stays put when they arrive.
//
// With a `ghost` (a draft being edited), days show the load with the draft
// in place, its bars are drawn dashed, and days it takes over capacity are
// outlined.
//
// With `free` (several people's shared free time), days show how much is
// free instead, without commitments.
const props = defineProps<{
  mondays: string[]
  load: PersonLoad | null
  zoom: 'in' | 'out'
  today: string
  ghost?: Ghost | null
  free?: FreeLoad | null
}>()
const emit = defineEmits<{
  extend: [where: 'before' | 'after']
  edit: [commitmentId: number]
  editOccurrence: [target: { commitmentId: number; partId: number; index: number }]
}>()

const MAX_LANES = 4
const PHASE_TITLES = { preparation: 'Preparation', main: '', wrap_up: 'Wrap-up' } as const
const WEEK = { weekStartsOn: 1 as const }
const iso = (d: Date) => format(d, 'yyyy-MM-dd')
const weekday = (day: string) => (parseISO(day).getDay() + 6) % 7 // Monday is 0

const showBars = computed(
  () => props.zoom === 'in' && props.load?.detail === 'full' && !props.free
)

interface Item {
  key: string
  name: string
  tentative: boolean
  ghost: boolean
  start: number // first column, 0 = Monday
  end: number // last column
  segments: { phase: Bar['phase']; start: number; end: number }[]
  lane: number
}

// Bars cut into weeks, one item per occurrence per week.
const itemsByWeek = computed(() => {
  const byWeek = new Map<string, Map<string, Item>>()
  const load = props.load
  if (!showBars.value || !load) return byWeek
  const first = props.mondays[0]
  const last = props.mondays[props.mondays.length - 1]
  if (!first || !last) return byWeek
  const ghost = props.ghost
  const bars = [...load.bars.values()]
    .filter((bar) => !ghost || bar.commitment_id !== ghost.commitmentId)
    .map((bar) => ({ bar, ghost: false }))
    .concat((ghost?.bars ?? []).map((bar) => ({ bar, ghost: true })))
  for (const { bar, ghost: isGhost } of bars) {
    const commitment = isGhost ? undefined : load.commitments.get(bar.commitment_id)
    const lastMonday = iso(startOfWeek(parseISO(bar.last), WEEK))
    for (
      let monday = startOfWeek(parseISO(bar.first), WEEK), m = iso(monday);
      m <= lastMonday;
      monday = addDays(monday, 7), m = iso(monday)
    ) {
      if (m < first || m > last) continue
      const sunday = iso(addDays(monday, 6))
      const start = bar.first <= m ? 0 : weekday(bar.first)
      const end = bar.last >= sunday ? 6 : weekday(bar.last)
      const items = byWeek.get(m) ?? new Map<string, Item>()
      byWeek.set(m, items)
      const key = `${isGhost ? 'ghost' : bar.commitment_id}:${bar.part_id}:${bar.occurrence_index}`
      const item = items.get(key) ?? {
        key,
        name: isGhost ? ghost?.name || 'New commitment' : (commitment?.name ?? ''),
        tentative: isGhost ? !!ghost?.tentative : commitment?.status === 'tentative',
        ghost: isGhost,
        start,
        end,
        segments: [],
        lane: 0
      }
      item.start = Math.min(item.start, start)
      item.end = Math.max(item.end, end)
      item.segments.push({ phase: bar.phase, start, end })
      items.set(key, item)
    }
  }
  return byWeek
})

function inLanes(items: Item[]): Item[] {
  items.sort((a, b) => a.start - b.start || b.end - b.start - (a.end - a.start))
  const laneEnds: number[] = []
  for (const item of items) {
    item.segments.sort((a, b) => a.start - b.start)
    let lane = laneEnds.findIndex((end) => end < item.start)
    if (lane === -1) lane = laneEnds.push(item.end) - 1
    else laneEnds[lane] = item.end
    item.lane = lane
  }
  return items
}

// Milestones by due date, where the commitments can be seen.
const milestonesByDay = computed(() => {
  const byDay = new Map<string, Milestone[]>()
  const load = props.load
  if (load?.detail !== 'full' || props.free) return byDay
  for (const milestone of load.milestones.values()) {
    const list = byDay.get(milestone.due_date) ?? []
    list.push(milestone)
    byDay.set(milestone.due_date, list)
  }
  return byDay
})

/** The draft takes a slot over capacity that wasn't. */
function pushedOver(before: SlotView[], after: SlotView[]): boolean {
  return after.some(
    (slot, i) => slot.withTentative === 'critical' && before[i]?.withTentative !== 'critical'
  )
}

const rows = computed(() => {
  const load = props.load
  const ghost = props.ghost
  return props.mondays.map((monday, index) => {
    const start = parseISO(monday)
    const cells = [...Array(7)].map((_, i) => {
      const date = addDays(start, i)
      const day = iso(date)
      const normal = load?.normal[i]
      const stored = normal ? slotViews(normal, load?.days.get(day)) : []
      const drafted = ghost && day >= ghost.start && day <= ghost.end
      const slots = drafted && normal ? slotViews(normal, ghost.days.get(day)) : stored
      const milestones = milestonesByDay.value.get(day) ?? []
      const free = props.free ? freeViews(props.free.days.get(day)) : null
      const cell = {
        day,
        milestones,
        flag: milestones[0] ? milestoneStatus(milestones[0], props.today) : null,
        label: date.getDate() === 1 ? format(date, 'd MMM') : String(date.getDate()),
        today: day === props.today,
        slots: free ? [] : slots,
        stripes: free
          ? free.map((view) => ({ slot: view.slot, style: freeStyle(view) }))
          : slots.map((view) => ({ slot: view.slot, style: slotStyle(view) })),
        pushed: !free && !!drafted && pushedOver(stored, slots),
        aria: ''
      }
      cell.aria = free ? freeLabel(day, free) : dayLabel(cell)
      return cell
    })
    const firstOfMonth = cells.find((c) => c.day.endsWith('-01'))
    const labelDate = firstOfMonth ? parseISO(firstOfMonth.day) : index === 0 ? start : null
    const items = inLanes([...(itemsByWeek.value.get(monday)?.values() ?? [])])
    const lanes = Math.min(Math.max(...items.map((i) => i.lane + 1), 0), MAX_LANES)
    return {
      monday,
      past: iso(addDays(start, 6)) < props.today,
      month: labelDate
        ? format(labelDate, labelDate.getMonth() === 0 || index === 0 ? 'MMM ’yy' : 'MMM')
        : '',
      cells,
      items: items.filter((i) => i.lane < MAX_LANES),
      hidden: items.filter((i) => i.lane >= MAX_LANES).length,
      lanes: showBars.value ? Math.max(lanes, 1) : 0,
      status: props.free
        ? freeWeek(monday)
        : weekStatus(
            (props.ghost?.weeks.has(monday) ? props.ghost.weeks : load?.weeks)?.get(monday)
          )
    }
  })
})

function slotLabel(view: SlotView): string {
  const parts = [`${SLOT_TITLES[view.slot]}: ${percentText(view.confirmed, view.normal)}`]
  if (view.tentative) parts.push(`${percentText(view.confirmed + view.tentative, view.normal)} with tentative`)
  return parts.join(', ')
}

function freeWeek(monday: string): WeekStatus {
  const week = props.free?.weeks.get(monday)
  const round = (n: number) => Math.round(n * 10) / 10
  const slots = (n: number) => `${round(n)} ${n === 1 ? 'slot' : 'slots'}`
  const maybe = week?.maybe ? `, ${slots(week.maybe)} more if tentative work falls through` : ''
  const whose = props.free?.mode === 'overlap' ? 'free for everyone' : 'free between them'
  return {
    level: 'free',
    icon: null,
    label: '',
    text: week ? String(round(week.free)) : '',
    description: week
      ? `About ${slots(week.free)} (mornings, afternoons or evenings) ${whose}${maybe}.`
      : ''
  }
}

function freeLabel(day: string, views: ReturnType<typeof freeViews>): string {
  const free = props.free
  const date = format(parseISO(day), 'EEEE d MMMM yyyy')
  const slots = views
    .map((v) => `${SLOT_TITLES[v.slot]}: ${freeText(v, free?.mode ?? 'overlap', free?.people.length ?? 0)}`)
    .join('; ')
  return `${date}${day === props.today ? ', today' : ''}. ${slots}.`
}

function dayLabel(cell: {
  day: string
  today: boolean
  slots: SlotView[]
  pushed: boolean
  milestones: Milestone[]
}): string {
  const date = format(parseISO(cell.day), 'EEEE d MMMM yyyy')
  const loaded = cell.slots.filter((s) => s.confirmed || s.tentative)
  const slots = loaded.length ? loaded.map(slotLabel).join('; ') : 'nothing planned'
  const pushed = cell.pushed ? ' Over capacity with this change.' : ''
  const milestones = cell.milestones
    .map((m) => ` Milestone: ${m.name}, ${milestoneStatus(m, props.today).title.toLowerCase()}.`)
    .join('')
  return `${date}${cell.today ? ', today' : ''}. ${slots}.${pushed}${milestones}`
}

// The day card: on hover, focus or tap. A tap pins it until tapped again.
const scroller = ref<HTMLElement | null>(null)
const active = ref<{ day: string; pinned: boolean; top: number; left: number; above: boolean } | null>(
  null
)

function show(target: EventTarget | null, pinned: boolean) {
  const cell = (target as HTMLElement | null)?.closest<HTMLElement>('[data-day]')
  const box = scroller.value
  if (!cell || !box) return
  const day = cell.dataset.day as string
  if (active.value?.pinned && !pinned) return
  if (pinned && active.value?.pinned && active.value.day === day) {
    active.value = null
    return
  }
  const above = cell.offsetTop - box.scrollTop > box.clientHeight * 0.55
  active.value = {
    day,
    pinned,
    top: above ? cell.offsetTop - 4 : cell.offsetTop + cell.offsetHeight + 4,
    left: Math.max(0, Math.min(cell.offsetLeft, box.clientWidth - 296)),
    above
  }
}
function hide() {
  if (!active.value?.pinned) active.value = null
}

const card = computed(() => {
  const a = active.value
  const load = props.load
  const free = props.free
  if (a && free) {
    return {
      ...a,
      title: format(parseISO(a.day), 'EEEE d MMMM'),
      free: freeViews(free.days.get(a.day)).map((view) => ({
        slot: view.slot,
        text: freeText(view, free.mode, free.people.length)
      })),
      slots: [],
      milestones: [],
      commitments: [],
      draft: null
    }
  }
  if (!a || !load) return null
  const date = parseISO(a.day)
  const normal = load.normal[weekday(a.day)]
  const ghost = props.ghost
  const drafted = ghost && a.day >= ghost.start && a.day <= ghost.end
  const commitments =
    load.detail === 'full'
      ? [...load.bars.values()]
          .filter((b) => b.first <= a.day && b.last >= a.day)
          .filter((b) => !ghost || b.commitment_id !== ghost.commitmentId)
          .map((b) => {
            const commitment = load.commitments.get(b.commitment_id)
            return {
              key: `${b.commitment_id}:${b.part_id}:${b.occurrence_index}:${b.phase}`,
              name: commitment?.name ?? '',
              home: commitment?.home_name ?? '',
              tentative: commitment?.status === 'tentative',
              phase: PHASE_TITLES[b.phase],
              change: commitment?.can_change
                ? { commitmentId: b.commitment_id, partId: b.part_id, index: b.occurrence_index }
                : null
            }
          })
      : []
  const draft = (ghost?.bars ?? []).filter((b) => b.first <= a.day && b.last >= a.day)
  return {
    ...a,
    free: null,
    milestones: (milestonesByDay.value.get(a.day) ?? []).map((m) => ({
      ...m,
      status: milestoneStatus(m, props.today)
    })),
    title: format(date, 'EEEE d MMMM'),
    slots: normal ? slotViews(normal, (drafted ? ghost.days : load.days).get(a.day)) : [],
    commitments,
    draft: draft[0]
      ? [ghost?.name || 'New commitment', PHASE_TITLES[draft[0].phase]].filter(Boolean).join(' · ')
      : null
  }
})

// Keep the view where it is when weeks are added above, rows change height
// or the zoom changes: note the first row in view and its offset, and put it
// back after the update. (Browsers' own scroll anchoring isn't everywhere.)
let anchor: { monday: string; offset: number } | null = null
function rowElements(): HTMLElement[] {
  return [...(scroller.value?.querySelectorAll<HTMLElement>('[data-monday]') ?? [])]
}
onBeforeUpdate(() => {
  const box = scroller.value
  if (!box) return
  const row = rowElements().find((r) => r.offsetTop + r.offsetHeight > box.scrollTop)
  anchor = row ? { monday: row.dataset.monday as string, offset: row.offsetTop - box.scrollTop } : null
})
onUpdated(() => {
  const box = scroller.value
  const saved = anchor
  if (!box || !saved) return
  const row = rowElements().find((r) => r.dataset.monday === saved.monday)
  if (row) box.scrollTop = row.offsetTop - saved.offset
})

function onScroll() {
  const box = scroller.value
  if (!box) return
  if (box.scrollTop < 240) emit('extend', 'before')
  else if (box.scrollTop + box.clientHeight > box.scrollHeight - 240) emit('extend', 'after')
}

/** A day's row about 10% down (if it's loaded). */
function scrollToDate(day: string) {
  const box = scroller.value
  const monday = iso(startOfWeek(parseISO(day), WEEK))
  const row = rowElements().find((r) => r.dataset.monday === monday)
  if (box && row) box.scrollTop = row.offsetTop - box.clientHeight * 0.1
}
const scrollToToday = () => scrollToDate(props.today)
onMounted(() => nextTick(scrollToToday))
defineExpose({ scrollToToday, scrollToDate })

const weekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const statusColor = (level: string) =>
  level in STATUS_COLORS ? STATUS_COLORS[level as keyof typeof STATUS_COLORS] : undefined
</script>
<template>
  <div
    ref="scroller"
    class="cal"
    :class="`cal--${zoom}`"
    @scroll.passive="onScroll"
    @pointerover="(e) => e.pointerType === 'mouse' && show(e.target, false)"
    @pointerleave="hide"
    @focusin="(e) => show(e.target, false)"
    @click="(e) => show(e.target, true)"
    @keydown.escape="active = null"
  >
    <div class="cal__head" aria-hidden="true">
      <span></span>
      <span v-for="w in weekdays" :key="w" class="cal__weekday">{{ w }}</span>
      <span class="cal__weekday" :title="free ? 'Slots free in the week' : undefined">
        {{ free ? 'Free slots' : 'Week' }}
      </span>
    </div>
    <div class="cal__body">
      <div
        v-for="row in rows"
        :key="row.monday"
        :data-monday="row.monday"
        class="cal__week"
        :class="{ 'cal__week--past': row.past }"
      >
        <div class="cal__month">{{ row.month }}</div>
        <div class="cal__days" :style="{ '--lanes': row.lanes }">
          <button
            v-for="(cell, column) in row.cells"
            :key="cell.day"
            type="button"
            class="cal__day"
            :style="{ gridColumn: column + 1 }"
            :class="{ 'cal__day--today': cell.today, 'cal__day--pushed': cell.pushed }"
            :data-day="cell.day"
            :aria-label="cell.aria"
          >
            <span v-if="zoom === 'in'" class="cal__date">{{ cell.label }}</span>
            <v-icon
              v-if="cell.flag"
              :icon="cell.flag.icon"
              :color="cell.flag.color"
              class="cal__flag"
              aria-hidden="true"
            />
            <span class="cal__slots">
              <span
                v-for="stripe in cell.stripes"
                :key="stripe.slot"
                class="cal__slot"
                :style="stripe.style"
              ></span>
            </span>
          </button>
          <div
            v-for="item in row.items"
            :key="item.key"
            class="cal__bar"
            :class="{ 'cal__bar--tentative': item.tentative, 'cal__bar--ghost': item.ghost }"
            :style="{ gridColumn: `${item.start + 1} / ${item.end + 2}`, gridRow: item.lane + 2 }"
            aria-hidden="true"
          >
            <span
              v-for="segment in item.segments"
              :key="segment.phase"
              class="cal__segment"
              :class="`cal__segment--${segment.phase}`"
              :style="{ flexGrow: segment.end - segment.start + 1 }"
            ></span>
            <span class="cal__name">{{ item.name }}</span>
          </div>
          <span v-if="row.hidden" class="cal__more">+{{ row.hidden }}</span>
        </div>
        <div class="cal__figure" :title="row.status.description">
          <v-icon
            v-if="row.status.icon"
            :icon="row.status.icon"
            :color="statusColor(row.status.level)"
            size="x-small"
          />
          <span>{{ row.status.text }}</span>
          <span class="d-sr-only">{{ row.status.description }}</span>
        </div>
      </div>

      <v-card
        v-if="card"
        class="cal__card"
        :class="{ 'cal__card--above': card.above }"
        :style="{ top: `${card.top}px`, left: `${card.left}px` }"
        elevation="8"
        role="status"
      >
        <v-card-item :title="card.title" class="pb-0">
          <template v-if="card.pinned" #append>
            <v-btn icon="mdi-close" size="x-small" variant="text" aria-label="Close" @click.stop="active = null" />
          </template>
        </v-card-item>
        <v-card-text class="pt-2">
          <div v-for="slot in card.free ?? []" :key="slot.slot" class="d-flex justify-space-between ga-3">
            <span>{{ SLOT_TITLES[slot.slot] }}</span>
            <span class="text-medium-emphasis text-right">{{ slot.text }}</span>
          </div>
          <div v-for="slot in card.slots" :key="slot.slot" class="d-flex justify-space-between ga-3">
            <span>{{ SLOT_TITLES[slot.slot] }}</span>
            <span class="text-medium-emphasis">
              <template v-if="slot.confirmed || slot.tentative">
                {{ percentText(slot.confirmed, slot.normal) }}
                <template v-if="slot.tentative">
                  ({{ percentText(slot.confirmed + slot.tentative, slot.normal) }} with tentative)
                </template>
              </template>
              <template v-else>{{ slot.normal ? 'free' : 'not normally available' }}</template>
            </span>
          </div>
          <div v-for="m in card.milestones" :key="m.id" class="cal__entry text-body-small mt-2">
            <v-icon :icon="m.status.icon" :color="m.status.color" size="small" />
            <span>
              <strong>{{ m.name }}</strong>
              <span class="text-medium-emphasis"> · {{ m.commitment_name }} · {{ m.status.title }}</span>
            </span>
          </div>
          <div v-if="card.draft" class="text-body-small mt-2">
            <v-icon icon="mdi-pencil" size="x-small" /> <strong>{{ card.draft }}</strong>
            <span class="text-medium-emphasis"> · not saved</span>
          </div>
          <div v-if="card.commitments.length" class="mt-2">
            <div v-for="c in card.commitments" :key="c.key" class="cal__entry text-body-small">
              <span class="flex-grow-1">
                <strong>{{ c.name }}</strong>
                <span class="text-medium-emphasis">
                  · {{ c.home }}<template v-if="c.phase"> · {{ c.phase }}</template
                  ><template v-if="c.tentative"> · tentative</template>
                </span>
              </span>
              <template v-if="c.change">
                <v-btn
                  icon="mdi-calendar-edit"
                  size="x-small"
                  variant="text"
                  :aria-label="`Change this occurrence of ${c.name}`"
                  title="Change this occurrence"
                  @click.stop="emit('editOccurrence', c.change)"
                />
                <v-btn
                  icon="mdi-pencil"
                  size="x-small"
                  variant="text"
                  :aria-label="`Edit ${c.name}`"
                  title="Edit the commitment"
                  @click.stop="emit('edit', c.change.commitmentId)"
                />
              </template>
            </div>
          </div>
          <div
            v-else-if="!card.free && load?.detail === 'load'"
            class="text-body-small text-medium-emphasis mt-2"
          >
            Shares how busy they are, not what with.
          </div>
        </v-card-text>
      </v-card>
    </div>
  </div>
</template>
<style scoped>
.cal {
  overflow-y: auto;
  overflow-anchor: none;
  position: relative;
  --label: 3.5rem;
  --figure: 3.5rem;
}
.cal__head,
.cal__week {
  display: grid;
  grid-template-columns: var(--label) 1fr var(--figure);
  column-gap: 6px;
}
.cal__head {
  grid-template-columns: var(--label) repeat(7, 1fr) var(--figure);
  column-gap: 2px;
  position: sticky;
  top: 0;
  z-index: 3;
  background: rgb(var(--v-theme-background));
  padding: 4px 0;
}
.cal__weekday {
  text-align: center;
  font-size: 0.75rem;
  color: rgba(var(--v-theme-on-background), var(--v-medium-emphasis-opacity));
}
.cal__body {
  position: relative;
}
.cal__week {
  align-items: start;
}
.cal--out .cal__week {
  margin-bottom: 2px;
}
.cal--in .cal__week {
  margin-bottom: 6px;
}
.cal__week--past .cal__days {
  opacity: 0.55;
}
.cal__month,
.cal__figure {
  font-size: 0.7rem;
  line-height: 12px;
  white-space: nowrap;
  color: rgba(var(--v-theme-on-background), var(--v-medium-emphasis-opacity));
}
.cal--in .cal__month,
.cal--in .cal__figure {
  font-size: 0.75rem;
  line-height: 16px;
}
.cal__figure {
  display: flex;
  align-items: center;
  gap: 2px;
}
.cal__days {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  column-gap: 2px;
}
.cal--out .cal__days {
  grid-template-rows: 12px;
}
.cal--in .cal__days {
  grid-template-rows: 30px repeat(var(--lanes), 18px);
  padding-bottom: 2px;
}
.cal__day {
  grid-row: 1 / -1;
  position: relative;
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 0;
  border: 0;
  background: none;
  color: inherit;
  font: inherit;
  border-radius: 3px;
  text-align: left;
  cursor: pointer;
}
.cal--in .cal__day {
  background: rgba(255, 255, 255, 0.03);
}
.cal__day:focus-visible {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 1px;
}
.cal__day--today {
  outline: 2px solid rgb(var(--v-theme-primary));
  outline-offset: 1px;
}
.cal__day--pushed {
  outline: 2px dashed #dc3c3d;
  outline-offset: 1px;
}
.cal__date {
  font-size: 0.7rem;
  line-height: 16px;
  padding: 0 4px;
  color: rgba(var(--v-theme-on-background), var(--v-medium-emphasis-opacity));
}
.cal__slots {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  column-gap: 1px;
  height: 12px;
}
.cal__slot {
  border-radius: 2px;
}
.cal__bar {
  position: relative;
  z-index: 1;
  display: flex;
  gap: 1px;
  margin: 1px 0;
  min-width: 0;
  pointer-events: none;
  border-radius: 4px;
  overflow: hidden;
}
.cal__segment {
  flex-basis: 0;
  background: rgba(var(--v-theme-primary), 0.6);
}
.cal__segment--preparation,
.cal__segment--wrap_up {
  background: rgba(var(--v-theme-primary), 0.25);
}
.cal__bar--tentative .cal__segment {
  background: repeating-linear-gradient(
    135deg,
    rgba(var(--v-theme-primary), 0.6) 0 3px,
    rgba(var(--v-theme-primary), 0.15) 3px 6px
  );
}
.cal__bar--ghost {
  outline: 1px dashed rgb(var(--v-theme-on-background));
  outline-offset: -1px;
}
.cal__bar--ghost .cal__segment {
  opacity: 0.6;
}
.cal__entry {
  display: flex;
  align-items: center;
  gap: 2px;
}
.cal__name {
  position: absolute;
  inset: 0 4px;
  font-size: 0.7rem;
  line-height: 16px;
  color: rgb(var(--v-theme-on-background));
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.cal__more {
  grid-column: 7;
  grid-row: -2;
  justify-self: end;
  align-self: end;
  font-size: 0.65rem;
  padding-right: 4px;
  z-index: 2;
  pointer-events: none;
}
.cal__card {
  position: absolute;
  z-index: 4;
  width: 288px;
}
.cal__card--above {
  transform: translateY(-100%);
}
.cal__flag {
  position: absolute;
  top: 0;
  right: 1px;
  font-size: 12px;
  z-index: 1;
}
.cal--out .cal__flag {
  top: -3px;
  font-size: 11px;
}
</style>
