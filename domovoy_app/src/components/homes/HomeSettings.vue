<script setup lang="ts">
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { toast } from 'vue-sonner'
import type { components } from '@/services/domovoy/schema.d.ts'
import EditableItem from '@/components/common/EditableItem.vue'
import HomeInvites from '@/components/homes/HomeInvites.vue'
import { SHARING_OPTIONS } from '@/lookups/sharing'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import { useHomesStore } from '@/stores/homes'
import { useRegularJobStore } from '@/stores/regular-job'
import { memberColors, textOn } from '@/utils/memberColors'

type Home = components['schemas']['HomeSchema']
type MembershipChange = components['schemas']['UpdateMembershipRequest']
type HomeChange = components['schemas']['UpdateHomeRequest']

// A home's name and description, who's in it, and the way to its jobs.
// Members with edit access can change the home, invite people, remove
// members, and change others' access and whether they're given jobs.
// Everyone chooses what they share themselves, and can leave.
const { home, currentUserId } = defineProps<{ home: Home; currentUserId: number | null }>()
const homesStore = useHomesStore()
const regularJobStore = useRegularJobStore()
const router = useRouter()

async function update(body: HomeChange) {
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

const switchingPlanner = ref(false)
async function setPlanner(on: boolean) {
  switchingPlanner.value = true
  try {
    await update({ capacity_enabled: on })
  } catch (e) {
    toast.error((e as Error).message)
  } finally {
    switchingPlanner.value = false
  }
}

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
// Removing someone, or leaving (yourself): asks first.
const removing = ref<{ id: number; name: string; isSelf: boolean } | null>(null)
const removeBusy = ref(false)
async function remove() {
  if (!removing.value) return
  const { id, isSelf } = removing.value
  removeBusy.value = true
  try {
    const { response, error } = await client.DELETE(
      '/api/homes/v1/homes/{home_id}/members/{user_id}',
      { params: { path: { home_id: home.id as number, user_id: id } }, headers: getHeaders() }
    )
    if (!response.ok) {
      toast.error(apiErrorMessage(error, 'Could not do that'))
      return
    }
    removing.value = null
    if (isSelf) await router.push('/homes')
    await homesStore.reloadHomes()
    regularJobStore.reload() // their jobs have been handed on
  } catch {
    toast.error('Could not reach the server. Check your connection and try again.')
  } finally {
    removeBusy.value = false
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
              <v-card-actions v-if="!member.isSelf">
                <v-btn
                  color="error"
                  variant="text"
                  prepend-icon="mdi-account-remove"
                  @click="removing = member"
                >
                  Remove from home
                </v-btn>
              </v-card-actions>
            </v-card>
          </v-menu>
        </template>
      </v-list-item>
    </v-list>
    <HomeInvites v-if="canEdit" :home-id="home.id as number" />

    <div class="text-title-medium mt-6">Capacity planner</div>
    <v-switch
      v-if="canEdit"
      :model-value="home.capacity_enabled"
      :loading="switchingPlanner"
      :disabled="switchingPlanner"
      color="primary"
      label="Plan capacity together"
      hint="Members see each other's capacity, as far as each shares it, and can add commitments to this home."
      persistent-hint
      @update:model-value="(on) => setPlanner(!!on)"
    />
    <div v-else class="text-body-medium text-medium-emphasis">
      {{ home.capacity_enabled ? 'On' : 'Off' }}. Members with edit access can switch it
      {{ home.capacity_enabled ? 'off' : 'on' }}.
    </div>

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
        <v-radio v-for="option in SHARING_OPTIONS" :key="option.value" :value="option.value">
          <template #label>
            <div>
              <div>{{ option.title }}</div>
              <div class="text-body-small text-medium-emphasis">{{ option.subtitle }}</div>
            </div>
          </template>
        </v-radio>
      </v-radio-group>

      <v-btn
        class="mt-6"
        color="error"
        variant="tonal"
        prepend-icon="mdi-exit-run"
        @click="removing = { id: currentUserId, name: 'you', isSelf: true }"
      >
        Leave this home
      </v-btn>
    </template>

    <v-dialog :model-value="removing !== null" max-width="420" @update:model-value="removing = null">
      <v-card v-if="removing">
        <v-card-title>{{ removing.isSelf ? 'Leave this home?' : `Remove ${removing.name}?` }}</v-card-title>
        <v-card-text>
          {{ removing.isSelf ? 'Your' : 'Their' }} jobs here will be given to someone else, and
          {{ removing.isSelf ? 'your' : 'their' }} holidays in this home are deleted. Past points
          stay in the history.
          <template v-if="removing.isSelf">To come back, you'll need a new invite.</template>
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="removing = null">Cancel</v-btn>
          <v-btn color="error" variant="flat" :loading="removeBusy" @click="remove">
            {{ removing.isSelf ? 'Leave' : 'Remove' }}
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </div>
</template>
