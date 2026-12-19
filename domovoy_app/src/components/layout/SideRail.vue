<script setup lang="ts">
import { useRoute } from 'vue-router'
import { useDestinations } from './useDestinations'

// Navigation on wider screens: a rail down the left, icon over label, in
// place of the phone's bottom bar.
const route = useRoute()
const destinations = useDestinations()
</script>
<template>
  <v-navigation-drawer permanent width="88" color="secondary" class="side-rail">
    <div class="d-flex justify-center py-4">
      <img src="/favicon.svg" alt="Domovoy" width="36" height="36" />
    </div>
    <nav aria-label="Main">
      <v-btn
        v-for="d in destinations"
        :key="d.key"
        :to="d.to"
        variant="text"
        block
        height="64"
        rounded="0"
        class="rail-item"
        :class="{ 'rail-item--active': route.meta.nav === d.key }"
        :aria-current="route.meta.nav === d.key ? 'page' : undefined"
        :active="false"
      >
        <div class="d-flex flex-column align-center">
          <v-icon size="24">{{ d.icon }}</v-icon>
          <span class="text-label-medium mt-1">{{ d.title }}</span>
        </div>
      </v-btn>
    </nav>
  </v-navigation-drawer>
</template>
<style scoped>
.rail-item {
  text-transform: none;
  letter-spacing: normal;
  opacity: 0.75;
}
.rail-item--active {
  opacity: 1;
  background: rgba(255, 255, 255, 0.16);
}
</style>
