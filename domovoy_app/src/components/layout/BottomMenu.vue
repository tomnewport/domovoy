<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { useDestinations } from './useDestinations'

// Navigation on phones; SideRail takes over on wider screens.
const route = useRoute()
const destinations = useDestinations()
const active = computed(() => route.meta.nav || undefined)
</script>
<template>
  <v-layout class="overflow-visible" style="height: 56px">
    <v-bottom-navigation
      bg-color="secondary"
      :active="route.meta.nav !== false"
      grow
      :model-value="active"
      mode="shift"
    >
      <v-btn v-for="d in destinations" :key="d.key" :value="d.key" :to="d.to">
        <v-icon>{{ d.icon }}</v-icon>
        <span>{{ d.title }}</span>
      </v-btn>
    </v-bottom-navigation>
  </v-layout>
</template>
