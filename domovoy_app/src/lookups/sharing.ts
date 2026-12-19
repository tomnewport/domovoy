import type { components } from '@/services/domovoy/schema.d.ts'

export type Sharing = components['schemas']['CapacitySharing']

// What a home's other members see of a member's capacity, least first. A new
// member can choose less than an invite asks, never more.
// `subtitle` speaks to the member; `aboutThem` to someone inviting them.
export const SHARING_OPTIONS: readonly {
  value: Sharing
  title: string
  subtitle: string
  aboutThem: string
}[] = [
  {
    value: 'load',
    title: 'Load only',
    subtitle: 'How busy you are in each part of each day, as a percentage. No details.',
    aboutThem: 'How busy they are in each part of each day, as a percentage. No details.'
  },
  {
    value: 'read',
    title: 'Read-only',
    subtitle: 'All your commitments, in all your homes, in full.',
    aboutThem: 'All their commitments, in all their homes, in full.'
  },
  {
    value: 'write',
    title: 'Read-write',
    subtitle: 'As read-only, and they can change commitments in your single-person homes.',
    aboutThem: 'As read-only, and members can change commitments in their single-person homes.'
  }
]

export const sharingTitle = (value: string) =>
  SHARING_OPTIONS.find((o) => o.value === value)?.title ?? value
