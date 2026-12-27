<script setup lang="ts">
import type { components } from '@/services/domovoy/schema.d.ts'
import { useHomesStore } from '@/stores/homes'
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { client, getHeaders } from '@/services/domovoy'
import CreateRegularJob from '@/components/regular-jobs/CreateRegularJob.vue'
import RegularJobDefinitionList from '@/components/regular-jobs/RegularJobDefinitionList.vue'
import JobEditor from '@/components/regular-jobs/JobEditor.vue'
import { isOneOff, ONE_OFF_ICON } from '@/components/regular-jobs/utils'
import { useRegularJobStore } from '@/stores/regular-job'
import { toast } from 'vue-sonner'
import { fetchPace, type JobPace } from '@/services/domovoy/stats'

const homesStore = useHomesStore()
const regularJobStore = useRegularJobStore()
const route = useRoute()
const home = computed(() =>
  homesStore.homes?.find((home) => home.id?.toString() === route.params.homeId)
)
const definitions = ref<components['schemas']['RegularJobDefinitionSchema'][]>([])
const deactivated = ref<components['schemas']['RegularJobDefinitionSchema'][]>([])
const reactivating = ref<number | null>(null)

async function reactivate(job: components['schemas']['RegularJobDefinitionSchema']) {
  reactivating.value = job.id as number
  try {
    await regularJobStore.setActive(job, true)
    toast.success(`${job.name} is back on the list`)
    await reload()
  } catch (err) {
    toast.error(err instanceof Error ? err.message : 'Could not reactivate the job')
  } finally {
    reactivating.value = null
  }
}
const matchedDefinitions = ref<components['schemas']['RegularJobDefinitionSchema'][]>([])
const searchTerm = ref<string>('')
const loadingJobs = ref<boolean>(true)

const SORT_LEAST_KEPT_UP = 'Least kept up first'
const SORT_MOST_KEPT_UP = 'Most kept up first'
const SORT_LOW_HIGH = 'Lowest value'
const SORT_HIGH_LOW = 'Highest value'
const SORT_NAME_AZ = 'Name (A-Z)'
const SORT_NAME_ZA = 'Name (Z-A)'

const sortOptions = [
  SORT_LEAST_KEPT_UP,
  SORT_MOST_KEPT_UP,
  SORT_LOW_HIGH,
  SORT_HIGH_LOW,
  SORT_NAME_AZ,
  SORT_NAME_ZA
]

const sortType = ref<(typeof sortOptions)[number]>(SORT_LEAST_KEPT_UP)

// How often each job was done against its schedule (see utils/pace.ts).
const paces = ref<Map<number, JobPace> | null>(null)
// Done as a share of scheduled; jobs without a figure sort after the rest.
const keptUp = (id: number | null | undefined) => {
  const pace = id ? paces.value?.get(id) : undefined
  return pace && pace.intended && pace.done != null ? pace.done / pace.intended : null
}

async function reload() {
  homesStore.ensureLoaded()
  const homeId = parseInt(
    typeof route.params.homeId === 'string' ? route.params.homeId : route.params.homeId[0]
  )
  // Pace is extra: the list shows without it if it can't be had.
  fetchPace(homeId)
    .then((list) => {
      paces.value = new Map(list.map((p) => [p.job_id, p]))
      applySortSearch()
    })
    .catch(() => (paces.value = null))
  const defResult = await client.GET('/api/regular_jobs/v1/definitions', {
    headers: getHeaders(),
    params: {
      query: {
        home_id: parseInt(
          typeof route.params.homeId === 'string' ? route.params.homeId : route.params.homeId[0]
        ),
        include_inactive: true
      }
    }
  })
  if (defResult.data) {
    // The home's schedule: one-off jobs are set up and edited from Tasks.
    definitions.value = defResult.data.filter((d) => d.kind === 'regular' && d.active)
    // Deactivated jobs of both kinds: this is where they're brought back.
    deactivated.value = defResult.data
      .filter((d) => !d.active)
      .sort((a, b) => a.name.localeCompare(b.name))
  }
  loadingJobs.value = false
  applySortSearch()
}

function applySortSearch() {
  const sortFn = (
    a: components['schemas']['RegularJobDefinitionSchema'],
    b: components['schemas']['RegularJobDefinitionSchema']
  ) => {
    if (sortType.value === SORT_LEAST_KEPT_UP || sortType.value === SORT_MOST_KEPT_UP) {
      const x = keptUp(a.id)
      const y = keptUp(b.id)
      if (x !== y) {
        if (x === null) return 1
        if (y === null) return -1
        return sortType.value === SORT_LEAST_KEPT_UP ? x - y : y - x
      }
    }
    if (sortType.value === SORT_LOW_HIGH && a.value_default != b.value_default)
      return a.value_default > b.value_default ? 1 : -1
    if (sortType.value === SORT_HIGH_LOW && a.value_default != b.value_default)
      return a.value_default > b.value_default ? -1 : 1
    if (sortType.value === SORT_NAME_ZA) return a.name > b.name ? -1 : 1
    return a.name > b.name ? 1 : -1
  }
  matchedDefinitions.value = definitions.value
    .filter((def) => def.name.toLowerCase().includes(searchTerm.value.toLowerCase()))
    .sort(sortFn)
}

watch(route, async () => {
  await reload()
})

onMounted(async () => {
  await reload()
})

watch([searchTerm, sortType], applySortSearch)
</script>
<template>
  <v-toolbar color="secondary" app fixed class="fixed-bar">
    <v-btn icon :to="`/homes/${route.params.homeId}`" aria-label="Back to home">
      <v-icon>mdi-arrow-left</v-icon>
    </v-btn>
    <v-toolbar-title v-if="home">{{ home.name }} - Jobs</v-toolbar-title>
    <v-toolbar-title v-else-if="homesStore.initialized">Home not found</v-toolbar-title>
    <v-toolbar-title v-else><span class="dmv-placeholder"></span></v-toolbar-title>
    <v-spacer></v-spacer>
    <CreateRegularJob v-if="home" :homeId="route.params.homeId" :onChange="reload" />
  </v-toolbar>
  <v-container v-if="home || !homesStore.initialized">
    <v-text-field label="Search" v-model="searchTerm"></v-text-field>
    <v-select label="Sort" :items="sortOptions" v-model="sortType"></v-select>
    <JobEditor v-if="home" :back-link="`/homes/${home.id}/jobs`" />
    <template v-if="loadingJobs">
      <v-skeleton-loader
        v-for="n in 5"
        :key="n"
        type="list-item"
        color="background"
        aria-hidden="true"
      />
    </template>
    <div
      v-else-if="matchedDefinitions.length === 0"
      class="text-center pa-6 text-medium-emphasis text-body-medium"
    >
      {{ searchTerm ? 'No jobs match your search.' : 'No jobs yet. Add one with the + button.' }}
    </div>
    <RegularJobDefinitionList
      v-else
      :jobs="matchedDefinitions"
      :paces="paces"
      :onChange="reload"
    />

    <template v-if="deactivated.length">
      <div class="text-title-small mt-6">Deactivated</div>
      <div class="text-body-small text-medium-emphasis mb-1">
        Not listed or assigned; their history stays.
      </div>
      <v-list lines="one" class="pa-0" bg-color="transparent">
        <v-list-item v-for="job of deactivated" :key="job.id ?? -1" class="px-0">
          <v-list-item-title class="text-medium-emphasis">
            <v-icon
              v-if="isOneOff(job)"
              :icon="ONE_OFF_ICON"
              size="16"
              class="mr-1"
              aria-hidden="true"
            />{{ job.name }}
          </v-list-item-title>
          <template #append>
            <v-btn
              variant="text"
              size="small"
              prepend-icon="mdi-archive-arrow-up-outline"
              :loading="reactivating === job.id"
              :aria-label="`Reactivate ${job.name}`"
              @click="reactivate(job)"
            >
              Reactivate
            </v-btn>
          </template>
        </v-list-item>
      </v-list>
    </template>
  </v-container>
</template>
