<script setup lang="ts">
import { ref } from 'vue'
import { toast } from 'vue-sonner'
import { useRegularJobStore, type RegularJobDefinition } from '@/stores/regular-job'

// Take a job out of use instead of deleting it: after a confirmation, it
// leaves the task list and stops being assigned, keeping its history. Undo
// (in the message) or the home's job list puts it back.
const { job } = defineProps<{ job: RegularJobDefinition }>()
const emit = defineEmits<{ deactivated: [] }>()
const store = useRegularJobStore()

const confirming = ref(false)
const busy = ref(false)

async function deactivate() {
  busy.value = true
  try {
    await store.setActive(job, false)
    confirming.value = false
    emit('deactivated')
    toast(`${job.name} deactivated`, {
      action: {
        label: 'Undo',
        onClick: () =>
          store
            .setActive(job, true)
            .then(() => toast.success(`${job.name} is back`))
            .catch((err) => toast.error(err instanceof Error ? err.message : 'Could not undo'))
      }
    })
  } catch (err) {
    toast.error(err instanceof Error ? err.message : 'Could not deactivate the job')
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <v-btn
    variant="text"
    color="error"
    prepend-icon="mdi-archive-arrow-down-outline"
    @click="confirming = true"
  >
    Deactivate job
  </v-btn>
  <v-dialog v-model="confirming" max-width="420">
    <v-card :title="`Deactivate ${job.name}?`">
      <v-card-text class="text-body-medium">
        It leaves the task list and won't be assigned to anyone. Its history and the points earned
        from it stay. You can reactivate it from the home's job list.
      </v-card-text>
      <v-card-actions>
        <v-btn :disabled="busy" @click="confirming = false">Cancel</v-btn>
        <v-spacer />
        <v-btn color="error" variant="flat" :loading="busy" @click="deactivate">Deactivate</v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>
