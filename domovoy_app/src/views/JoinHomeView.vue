<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { format } from 'date-fns'
import type { components } from '@/services/domovoy/schema.d.ts'
import AuthWall from '@/components/auth/AuthWall.vue'
import { client, getHeaders } from '@/services/domovoy'
import { apiErrorMessage } from '@/services/domovoy/errors'
import { SHARING_OPTIONS, type Sharing } from '@/lookups/sharing'
import { useHomesStore } from '@/stores/homes'
import { useRegularJobStore } from '@/stores/regular-job'
import { useSessionStore } from '@/stores/session'
import { rememberInvite, takePendingInvitePath } from '@/utils/pendingInvite'

type Preview = components['schemas']['InvitePreviewSchema']

// Opening an invite link: what joining would mean, and the choice of what to
// share (no more than the invite asks).
const route = useRoute()
const router = useRouter()
const sessionStore = useSessionStore()
const homesStore = useHomesStore()
const regularJobStore = useRegularJobStore()

const token = computed(() => route.params.token.toString())
const preview = ref<Preview | null>(null)
const problem = ref<string | null>(null)
const sharing = ref<Sharing>('load')
const joining = ref(false)

const allowed = computed(() => {
  const most = SHARING_OPTIONS.findIndex((o) => o.value === preview.value?.capacity_sharing)
  return SHARING_OPTIONS.slice(0, most + 1)
})

async function load() {
  problem.value = null
  try {
    const { data, error } = await client.GET('/api/homes/v1/invites/{token}', {
      params: { path: { token: token.value } },
      headers: getHeaders()
    })
    if (!data) {
      problem.value = apiErrorMessage(error, 'This invite could not be opened.')
      return
    }
    preview.value = data
    sharing.value = data.capacity_sharing
  } catch {
    problem.value = 'Could not reach the server. Check your connection and try again.'
  }
}

async function join() {
  joining.value = true
  try {
    const { data, error } = await client.POST('/api/homes/v1/invites/{token}/accept', {
      params: { path: { token: token.value } },
      body: { capacity_sharing: sharing.value },
      headers: getHeaders()
    })
    if (!data) {
      problem.value = apiErrorMessage(error, 'Could not join the home.')
      return
    }
    await homesStore.reloadHomes()
    regularJobStore.reload()
    router.replace(`/homes/${data.id}`)
  } catch {
    problem.value = 'Could not reach the server. Check your connection and try again.'
  } finally {
    joining.value = false
  }
}

// Logged out, the page shows the login form; keep the invite for after an
// email-link login, which lands elsewhere.
onMounted(() => {
  if (sessionStore.loggedIn) load()
  else rememberInvite(token.value)
})
watch(
  () => sessionStore.loggedIn,
  (loggedIn) => {
    if (loggedIn && !preview.value) {
      takePendingInvitePath() // logged in here: no longer needed
      load()
    }
  }
)
</script>

<template>
  <AuthWall>
    <v-toolbar color="secondary">
      <v-toolbar-title>Join a home</v-toolbar-title>
    </v-toolbar>
    <v-container class="join-page">
      <v-alert v-if="problem" type="warning" variant="tonal" :text="problem" class="mb-4" />
      <v-skeleton-loader v-if="!preview && !problem" type="article" color="transparent" />

      <template v-if="preview">
        <h2 class="text-headline-small">{{ preview.invited_by }} invited you to {{ preview.home_name }}</h2>
        <p class="text-body-small text-medium-emphasis mb-4">
          This invite works until {{ format(new Date(preview.expires_at), 'd MMMM, HH:mm') }}.
        </p>

        <template v-if="preview.already_member">
          <p class="text-body-medium">You're already a member of this home.</p>
          <v-btn :to="`/homes/${preview.home_id}`" color="primary" variant="flat" class="mt-4">
            Go to {{ preview.home_name }}
          </v-btn>
        </template>

        <template v-else>
          <v-list bg-color="transparent" density="compact" class="pa-0 mb-2">
            <v-list-item
              :prepend-icon="preview.home_access === 'edit' ? 'mdi-pencil' : 'mdi-eye-outline'"
              :title="
                preview.home_access === 'edit'
                  ? 'You can change the home, its jobs and its members'
                  : 'You can see the home and do its jobs'
              "
            />
            <v-list-item
              :prepend-icon="preview.job_assignment ? 'mdi-broom' : 'mdi-broom-off'"
              :title="
                preview.job_assignment ? 'You will be given jobs' : 'You won\'t be given jobs'
              "
            />
          </v-list>

          <div class="text-title-medium">What you share with its members</div>
          <div class="text-body-medium text-medium-emphasis">
            From your commitments in all your homes. You can change this later.
          </div>
          <v-radio-group v-model="sharing" hide-details>
            <v-radio v-for="option in allowed" :key="option.value" :value="option.value">
              <template #label>
                <div>
                  <div>{{ option.title }}</div>
                  <div class="text-body-small text-medium-emphasis">{{ option.subtitle }}</div>
                </div>
              </template>
            </v-radio>
          </v-radio-group>
          <p v-if="allowed.length < SHARING_OPTIONS.length" class="text-body-small text-medium-emphasis">
            The invite asks for no more than {{ allowed[allowed.length - 1]?.title.toLowerCase() }}.
          </p>

          <div class="d-flex mt-6">
            <v-btn to="/" variant="text">Not now</v-btn>
            <v-spacer />
            <v-btn color="primary" variant="flat" :loading="joining" @click="join">
              Join {{ preview.home_name }}
            </v-btn>
          </div>
        </template>
      </template>
    </v-container>
  </AuthWall>
</template>

<style scoped>
.join-page {
  max-width: 560px;
}
</style>
