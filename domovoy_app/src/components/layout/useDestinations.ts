import { computed } from 'vue'
import { DESTINATIONS } from './destinations'

// The destinations to show this user. (Capacity joins them only when one of
// their homes has it switched on.)
export function useDestinations() {
  return computed(() => DESTINATIONS)
}
