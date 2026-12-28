<script setup lang="ts">
// How many times a job has been done in the last month (30 days), 90 days and
// year, and ever: a row of four small figures.
const { month, quarter, year, all } = defineProps<{
  month: number
  quarter: number
  year: number
  all: number
}>()
</script>
<template>
  <dl class="done-counts" aria-label="Times done">
    <div>
      <dt>Month</dt>
      <dd>{{ month }}</dd>
    </div>
    <div>
      <dt>90 days</dt>
      <dd>{{ quarter }}</dd>
    </div>
    <div>
      <dt>Year</dt>
      <dd>{{ year }}</dd>
    </div>
    <div>
      <dt>All time</dt>
      <dd>{{ all }}</dd>
    </div>
  </dl>
</template>
<style scoped>
.done-counts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin: 0;
}
dt {
  font-size: 0.75rem;
  color: rgba(var(--v-theme-on-surface), var(--v-medium-emphasis-opacity));
}
dd {
  margin: 0;
  font-size: 0.95rem;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}
</style>
