import { computed } from 'vue'
import { useHomesStore } from '@/stores/homes'
import { DESTINATIONS } from './destinations'

// The destinations to show this user: Capacity only once one of their homes
// has the planner switched on.
export function useDestinations() {
  const homesStore = useHomesStore()
  return computed(() => {
    const planner = (homesStore.homes ?? []).some((home) => home.capacity_enabled)
    return DESTINATIONS.filter((d) => d.key !== 'capacity' || planner)
  })
}
