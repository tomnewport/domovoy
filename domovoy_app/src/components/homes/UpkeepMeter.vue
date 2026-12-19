<script setup lang="ts">
import { computed } from 'vue'
import type { UpkeepSegment } from '@/utils/upkeep'

// Upkeep as a bar, full at the ideal, split into each person's points in
// their member colour (with a legend, so colour isn't the only key). Past
// the ideal the bar fills and a tick marks where the ideal was.
const { ideal, segments, label } = defineProps<{
  ideal: number
  segments: UpkeepSegment[]
  label: string
}>()

const total = computed(() => segments.reduce((a, s) => a + s.points, 0))
const scale = computed(() => Math.max(ideal, total.value, 1))
const filled = computed(() => (total.value / scale.value) * 100)
const idealAt = computed(() =>
  total.value > ideal && ideal > 0 ? (ideal / scale.value) * 100 : null
)
const percent = computed(() => (ideal > 0 ? Math.round((total.value / ideal) * 100) : 0))
</script>
<template>
  <div>
    <div
      class="meter"
      role="meter"
      :aria-valuenow="percent"
      aria-valuemin="0"
      aria-valuemax="100"
      :aria-label="label"
      :aria-valuetext="`${percent}% of the ideal: ${segments
        .filter((s) => s.points > 0)
        .map((s) => `${s.label} ${s.points}`)
        .join(', ')}`"
    >
      <div class="meter__filled" :style="{ width: `${filled}%` }">
        <span
          v-for="segment in segments.filter((s) => s.points > 0)"
          :key="segment.id"
          class="meter__segment"
          :style="{ flexGrow: segment.points, background: segment.color }"
        ></span>
      </div>
      <span v-if="idealAt !== null" class="meter__ideal" :style="{ left: `${idealAt}%` }"></span>
    </div>
    <div class="meter__legend text-body-small" aria-hidden="true">
      <span
        v-for="segment in segments"
        :key="segment.id"
        class="d-inline-flex align-center ga-1"
        :class="{ 'font-weight-bold': segment.isSelf }"
      >
        <span class="meter__dot" :style="{ background: segment.color }"></span>
        {{ segment.label }} {{ segment.points }}
      </span>
    </div>
  </div>
</template>
<style scoped>
.meter {
  position: relative;
  height: 10px;
  border-radius: 5px;
  background: rgba(var(--v-theme-on-surface), 0.1);
}
.meter__filled {
  display: flex;
  gap: 2px;
  height: 100%;
  border-radius: 5px;
  overflow: hidden;
}
.meter__segment {
  flex-basis: 0;
  min-width: 3px;
}
.meter__ideal {
  position: absolute;
  top: -3px;
  bottom: -3px;
  width: 2px;
  margin-left: -1px;
  background: rgb(var(--v-theme-on-surface));
}
.meter__legend {
  display: flex;
  flex-wrap: wrap;
  column-gap: 12px;
  row-gap: 2px;
  margin-top: 6px;
}
.meter__dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
}
</style>
