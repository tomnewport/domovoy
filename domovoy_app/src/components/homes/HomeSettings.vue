<script setup lang="ts">
import { computed, ref } from 'vue'
import { toast } from 'vue-sonner'
import type { components } from '@/services/domovoy/schema.d.ts'
import EditableItem from '@/components/common/EditableItem.vue'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import { useHomesStore } from '@/stores/homes'
import { useRegularJobStore } from '@/stores/regular-job'
import { memberColors, textOn } from '@/utils/memberColors'

type Home = components['schemas']['HomeSchema']
type MembershipChange = components['schemas']['UpdateMembershipRequest']

// A home's name and description, who's in it, and the way to its jobs.
// Members with edit access can change the home, and others' access and
// whether they're given jobs; everyone chooses what they share themselves.
const { home, currentUserId } = defineProps<{ home: Home; currentUserId: number | null }>()
const homesStore = useHomesStore()
const regularJobStore = useRegularJobStore()

async function update(body: { name?: string; description?: string }) {
  const { response, error } = await client.PATCH('/api/homes/v1/homes/{home_id}', {
    params: { path: { home_id: String(home.id) } },
    body,
    headers: getHeaders()
  })
  if (!response.ok) throw new Error(apiErrorMessage(error, 'Could not save the change'))
  await homesStore.reloadHomes()
}
const setName = (name: string) => update({ name })
const setDescription = (description: string) => update({ description })

const mine = computed(() => home.memberships.find((m) => m.user.id === currentUserId))
const canEdit = computed(() => mine.value?.home_access === 'edit')

const colors = computed(() => memberColors(home.memberships.map((m) => m.user.id)))
const members = computed(() =>
  [...home.memberships]
    .sort((a, b) => a.user.id - b.user.id)
    .map(({ user, home_access, job_assignment }) => ({
      id: user.id,
      name: user.name_full,
      short: user.name_short ?? user.name_full,
      color: colors.value.get(user.id) ?? '#9c9c9c',
      isSelf: user.id === currentUserId,
      canEdit: home_access === 'edit',
      getsJobs: job_assignment
    }))
)

const SHARING = [
  {
    value: 'load',
    title: 'Load only',
    subtitle: 'How busy you are in each part of each day, as a percentage. No details.'
  },
  {
    value: 'read',
    title: 'Read-only',
    subtitle: 'All your commitments, in all your homes, in full.'
  },
  {
    value: 'write',
    title: 'Read-write',
    subtitle: 'As read-only, and they can change commitments in your single-person homes.'
  }
] as const

const saving = ref<number | null>(null)
async function changeMember(userId: number, body: MembershipChange) {
  saving.value = userId
  try {
    const { response, error } = await client.PATCH(
      '/api/homes/v1/homes/{home_id}/members/{user_id}',
      {
        params: { path: { home_id: home.id as number, user_id: userId } },
        body,
        headers: getHeaders()
      }
    )
    if (!response.ok) {
      toast.error(apiErrorMessage(error, 'Could not save the change'))
      return
    }
    await homesStore.reloadHomes()
    // Someone else may now have this member's jobs.
    if (body.job_assignment === false) regularJobStore.reload()
  } catch {
    toast.error('Could not reach the server. Check your connection and try again.')
  } finally {
    saving.value = null
  }
}
const jobCount = computed(
  () => regularJobStore.definitions.filter((d) => d.home === home.id).length
)

function initials(name: string) {
  return name
    .split(/\s+/)
    .map((part) => part[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()
}
</script>
<template>
  <div>
    <template v-if="canEdit">
      <EditableItem label="Name" :value="home.name" :onChange="setName" />
      <EditableItem
        label="Description"
        :value="home.description || ''"
        :onChange="setDescription"
      />
    </template>
    <template v-else>
      <v-text-field label="Name" :model-value="home.name" variant="underlined" readonly />
      <v-text-field
        label="Description"
        :model-value="home.description || ''"
        variant="underlined"
        readonly
      />
      <div class="text-body-small text-medium-emphasis">
        Only members with edit access can change this home and its jobs.
      </div>
    </template>

    <div class="text-title-medium mt-4">Jobs</div>
    <div class="d-flex align-center justify-space-between">
      <span class="text-body-medium text-medium-emphasis">
        <template v-if="regularJobStore.hasData">
          {{ jobCount }} {{ jobCount === 1 ? 'job' : 'jobs' }}
        </template>
      </span>
      <v-btn
        v-if="canEdit"
        :to="`/homes/${home.id}/jobs`"
        variant="tonal"
        prepend-icon="mdi-pencil"
      >
        Edit jobs
      </v-btn>
    </div>

    <div class="text-title-medium mt-6">Members</div>
    <v-list bg-color="transparent" class="pa-0">
      <v-list-item v-for="member in members" :key="member.id" class="px-1">
        <template #prepend>
          <v-avatar
            size="36"
            :style="{ background: member.color, color: textOn(member.color) }"
            class="text-body-small font-weight-bold"
          >
            {{ initials(member.name) }}
          </v-avatar>
        </template>
        <v-list-item-title>
          {{ member.name }}<template v-if="member.isSelf"> (you)</template>
        </v-list-item-title>
        <v-list-item-subtitle>
          {{ member.canEdit ? 'Can edit' : 'Can view' }}
          · {{ member.getsJobs ? 'Given jobs' : 'Not given jobs' }}
        </v-list-item-subtitle>
        <template v-if="canEdit" #append>
          <v-menu :close-on-content-click="false" location="bottom end">
            <template #activator="{ props: menuProps }">
              <v-btn
                v-bind="menuProps"
                icon="mdi-dots-vertical"
                variant="text"
                size="small"
                :loading="saving === member.id"
                :aria-label="`Change ${member.name}'s access`"
              />
            </template>
            <v-card min-width="260">
              <v-card-text class="py-2">
                <v-switch
                  :model-value="member.canEdit"
                  label="Can edit the home"
                  color="primary"
                  hide-details
                  :disabled="saving !== null"
                  @update:model-value="
                    (on) => changeMember(member.id, { home_access: on ? 'edit' : 'view' })
                  "
                />
                <v-switch
                  :model-value="member.getsJobs"
                  label="Given jobs"
                  color="primary"
                  hide-details
                  :disabled="saving !== null"
                  @update:model-value="
                    (on) => changeMember(member.id, { job_assignment: !!on })
                  "
                />
              </v-card-text>
            </v-card>
          </v-menu>
        </template>
      </v-list-item>
    </v-list>

    <template v-if="mine && currentUserId !== null">
      <div class="text-title-medium mt-6">What you share here</div>
      <div class="text-body-medium text-medium-emphasis mb-2">
        What the other members can see of your capacity, from your commitments in all your
        homes. Only you can change this.
      </div>
      <v-radio-group
        :model-value="mine.capacity_sharing"
        :disabled="saving !== null"
        hide-details
        @update:model-value="
          (value) =>
            changeMember(currentUserId as number, {
              capacity_sharing: value as MembershipChange['capacity_sharing']
            })
        "
      >
        <v-radio v-for="option in SHARING" :key="option.value" :value="option.value">
          <template #label>
            <div>
              <div>{{ option.title }}</div>
              <div class="text-body-small text-medium-emphasis">{{ option.subtitle }}</div>
            </div>
          </template>
        </v-radio>
      </v-radio-group>
    </template>
  </div>
</template>
