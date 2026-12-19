import { defineStore } from 'pinia'
import { ref } from 'vue'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import type { components } from '@/services/domovoy/schema.d.ts'

export type UserSettings = components['schemas']['UserSettingsSchema']
export type SettingsChange = components['schemas']['UpdateUserSettingsRequest']

// Your capacity settings: timezone, when your morning, afternoon and evening
// are, and how much of each you normally have, Monday first.
export const useUserSettingsStore = defineStore('user-settings', () => {
  const settings = ref<UserSettings | null>(null)

  async function load(): Promise<void> {
    const { data } = await client.GET('/api/users/v1/settings', { headers: getHeaders() })
    if (data) settings.value = data
  }

  async function ensureLoaded(): Promise<void> {
    if (!settings.value) await load()
  }

  /** Saves the change; throws with the server's reason if refused. */
  async function save(change: SettingsChange): Promise<void> {
    const { data, error } = await client.PATCH('/api/users/v1/settings', {
      body: change,
      headers: getHeaders()
    })
    if (!data) throw new Error(apiErrorMessage(error, 'Could not save your settings'))
    settings.value = data
  }

  return { settings, load, ensureLoaded, save }
})
