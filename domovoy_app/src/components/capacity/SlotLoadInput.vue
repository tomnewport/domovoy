<script setup lang="ts">
import { SLOTS, SLOT_TITLES } from './utilisation'
import type { SlotLoad } from './draft'

// How much of each part of the day a phase takes, in steps of 25%.
const model = defineModel<SlotLoad>({ required: true })
const { label } = defineProps<{ label: string }>()
const LEVELS = [0, 25, 50, 75, 100]
</script>
<template>
  <fieldset class="slot-load">
    <legend class="text-body-small text-medium-emphasis">{{ label }}</legend>
    <label v-for="slot in SLOTS" :key="slot" class="slot-load__slot">
      <span class="text-body-small">{{ SLOT_TITLES[slot] }}</span>
      <select
        class="plain-input"
        :value="model[slot]"
        @change="
          (e) => (model = { ...model, [slot]: Number((e.target as HTMLSelectElement).value) })
        "
      >
        <option v-for="level in LEVELS" :key="level" :value="level">{{ level }}%</option>
      </select>
    </label>
  </fieldset>
</template>
<style scoped>
.slot-load {
  border: 0;
  padding: 0;
  margin-inline: 0; /* not margin: utility classes set the rest */
  min-width: 0;
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.slot-load legend {
  margin-bottom: 4px;
}
.slot-load__slot {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
</style>
