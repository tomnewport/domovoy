<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { toast } from 'vue-sonner'
import { format } from 'date-fns'
import type { components } from '@/services/domovoy/schema.d.ts'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import { SHARING_OPTIONS, sharingTitle, type Sharing } from '@/lookups/sharing'

type Invite = components['schemas']['InviteSchema']

// Invite links for one home, for members with edit access: make one (shown
// once, to copy), and see or withdraw those not used yet.
const { homeId } = defineProps<{ homeId: number }>()

const invites = ref<Invite[]>([])
async function load() {
  const { data } = await client.GET('/api/homes/v1/homes/{home_id}/invites', {
    params: { path: { home_id: homeId } },
    headers: getHeaders()
  })
  if (data) invites.value = data
}
onMounted(load)

const dialog = ref(false)
const canEdit = ref(false)
const getsJobs = ref(true)
const sharing = ref<Sharing>('load')
const days = ref(7)
const creating = ref(false)
const link = ref<string | null>(null)

function open() {
  canEdit.value = false
  getsJobs.value = true
  sharing.value = 'load'
  days.value = 7
  link.value = null
  dialog.value = true
}

async function create() {
  creating.value = true
  try {
    const { data, error, response } = await client.POST('/api/homes/v1/homes/{home_id}/invites', {
      params: { path: { home_id: homeId } },
      body: {
        home_access: canEdit.value ? 'edit' : 'view',
        job_assignment: getsJobs.value,
        capacity_sharing: sharing.value,
        days_valid: days.value
      },
      headers: getHeaders()
    })
    if (!response.ok || !data) {
      toast.error(apiErrorMessage(error, 'Could not make the invite'))
      return
    }
    link.value = `${window.location.origin}/join/${data.token}`
    await load()
  } catch {
    toast.error('Could not reach the server. Check your connection and try again.')
  } finally {
    creating.value = false
  }
}

async function copy() {
  if (!link.value) return
  try {
    await navigator.clipboard.writeText(link.value)
    toast.success('Link copied')
  } catch {
    toast.error('Could not copy: select the link and copy it instead')
  }
}

async function revoke(invite: Invite) {
  const { response, error } = await client.DELETE(
    '/api/homes/v1/homes/{home_id}/invites/{invite_id}',
    { params: { path: { home_id: homeId, invite_id: invite.id as number } }, headers: getHeaders() }
  )
  if (!response.ok) toast.error(apiErrorMessage(error, 'Could not withdraw the invite'))
  await load()
}

const describe = (invite: Invite) =>
  [
    invite.home_access === 'edit' ? 'Can edit' : 'Can view',
    invite.job_assignment ? 'given jobs' : 'not given jobs',
    `shares ${sharingTitle(invite.capacity_sharing).toLowerCase()}`
  ].join(' · ')
</script>

<template>
  <div>
    <div class="d-flex align-center justify-space-between mt-2">
      <span class="text-body-medium text-medium-emphasis">
        {{ invites.length ? `${invites.length} waiting to be used` : 'No invites waiting' }}
      </span>
      <v-btn variant="tonal" prepend-icon="mdi-account-plus" @click="open">Invite someone</v-btn>
    </div>
    <v-list v-if="invites.length" bg-color="transparent" density="compact" class="pa-0">
      <v-list-item v-for="invite in invites" :key="invite.id ?? 0" class="px-1">
        <v-list-item-title class="text-body-medium">{{ describe(invite) }}</v-list-item-title>
        <v-list-item-subtitle>
          Until {{ format(new Date(invite.expires_at), 'd MMM, HH:mm') }}
        </v-list-item-subtitle>
        <template #append>
          <v-btn
            icon="mdi-link-off"
            variant="text"
            size="small"
            aria-label="Withdraw this invite"
            @click="revoke(invite)"
          />
        </template>
      </v-list-item>
    </v-list>

    <v-dialog v-model="dialog" max-width="480">
      <v-card>
        <v-card-title>Invite someone</v-card-title>
        <v-card-text v-if="!link">
          <p class="text-body-medium mb-2">
            Make a link to send them. It works once, for the days you choose.
          </p>
          <v-switch v-model="canEdit" label="Can edit the home" color="primary" hide-details />
          <v-switch v-model="getsJobs" label="Given jobs" color="primary" hide-details />
          <div class="text-title-small mt-3">Ask them to share</div>
          <div class="text-body-small text-medium-emphasis">They can choose to share less.</div>
          <v-radio-group v-model="sharing" hide-details>
            <v-radio v-for="option in SHARING_OPTIONS" :key="option.value" :value="option.value">
              <template #label>
                <div>
                  <div>{{ option.title }}</div>
                  <div class="text-body-small text-medium-emphasis">{{ option.aboutThem }}</div>
                </div>
              </template>
            </v-radio>
          </v-radio-group>
          <v-select
            v-model="days"
            :items="[1, 3, 7, 14, 30].map((d) => ({ value: d, title: `${d} ${d === 1 ? 'day' : 'days'}` }))"
            label="Works for"
            variant="underlined"
            class="mt-3"
          />
        </v-card-text>
        <v-card-text v-else>
          <p class="text-body-medium mb-3">
            Send this link to the person you're inviting. It won't be shown again.
          </p>
          <v-text-field
            :model-value="link"
            readonly
            variant="outlined"
            density="compact"
            hide-details
            @focus="($event.target as HTMLInputElement).select()"
          />
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <template v-if="!link">
            <v-btn variant="text" @click="dialog = false">Cancel</v-btn>
            <v-btn color="primary" variant="flat" :loading="creating" @click="create">
              Make link
            </v-btn>
          </template>
          <template v-else>
            <v-btn variant="text" @click="dialog = false">Done</v-btn>
            <v-btn color="primary" variant="flat" prepend-icon="mdi-content-copy" @click="copy">
              Copy link
            </v-btn>
          </template>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>
