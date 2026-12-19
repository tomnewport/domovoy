// The app's main destinations, shared by the bottom bar (phones) and the side
// rail (wider screens) so they can't drift apart. A route's `meta.nav` names
// the one it belongs to.
export type NavKey = 'tasks' | 'homes' | 'capacity' | 'profile'

export interface Destination {
  key: NavKey
  to: string
  icon: string
  title: string
}

export const DESTINATIONS: readonly Destination[] = [
  { key: 'tasks', to: '/tasks', icon: 'mdi-list-box', title: 'Tasks' },
  { key: 'homes', to: '/homes', icon: 'mdi-home-group', title: 'Homes' },
  { key: 'capacity', to: '/capacity', icon: 'mdi-calendar-range', title: 'Capacity' },
  { key: 'profile', to: '/profile', icon: 'mdi-account-circle', title: 'Profile' }
]
