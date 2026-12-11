<script setup>
import { reactive } from 'vue'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faCircleCheck, faPen, faPowerOff, faTrashCan } from '@fortawesome/free-solid-svg-icons'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import UiInput from '@/components/ui/UiInput.vue'
import { accountStatus, formatChecked } from '@/features/channelAccounts/channelAccounts'

// One card per connected Telegram or email account. The page supplies how to describe an
// account (identity, method) and does the API calls for the emitted actions.
const props = defineProps({
  accounts: { type: Array, required: true },
  loading: Boolean,
  canManage: Boolean,
  busyId: { type: [Number, null], default: null },
  identity: { type: Function, required: true },
  method: { type: Function, required: true },
  emptyTitle: { type: String, required: true },
  emptyDescription: { type: String, default: '' },
})
const emit = defineEmits(['test', 'rename', 'toggle', 'remove', 'resume'])

const renaming = reactive({ id: null, name: '' })
function startRename(account) { Object.assign(renaming, { id: account.id, name: account.name }) }
function saveRename(account) {
  const name = renaming.name.trim()
  if (name && name !== account.name) emit('rename', account, name)
  renaming.id = null
}
function confirmRemove(account) {
  if (confirm(`Remove "${account.name}" from ChatLens? Its saved login will be deleted.`)) emit('remove', account)
}
const pending = account => ['pending_code', 'pending_password'].includes(account.status)
</script>

<template>
  <UiEmptyState v-if="loading && !accounts.length" busy title="Loading accounts..." />
  <UiEmptyState v-else-if="!accounts.length" :title="emptyTitle" :description="emptyDescription"><slot name="empty" /></UiEmptyState>
  <ul v-else class="channel-accounts">
    <li v-for="account in accounts" :key="account.id" class="channel-account" :class="{ 'is-inactive': !account.is_active }">
      <div class="channel-account__main">
        <form v-if="renaming.id === account.id" class="channel-account__rename" @submit.prevent="saveRename(account)">
          <UiInput v-model="renaming.name" aria-label="Account name" autofocus />
          <UiButton type="submit" size="small" variant="primary">Save</UiButton>
          <UiButton size="small" @click="renaming.id = null">Cancel</UiButton>
        </form>
        <div v-else class="channel-account__title">
          <strong>{{ account.name }}</strong>
          <UiBadge :tone="accountStatus(account).tone" dot>{{ accountStatus(account).label }}</UiBadge>
        </div>
        <span class="channel-account__identity">{{ props.identity(account) || '—' }}</span>
        <span class="channel-account__meta">{{ props.method(account) }} · {{ formatChecked(account.last_verified_at) }}</span>
        <slot name="details" :account="account" />
        <p v-if="account.last_error" class="channel-account__error" role="alert">{{ account.last_error }}</p>
      </div>
      <div v-if="canManage" class="channel-account__actions">
        <UiButton v-if="pending(account)" size="small" variant="primary" @click="emit('resume', account)">Finish login</UiButton>
        <UiButton v-else size="small" :disabled="busyId === account.id" title="Check the saved login still works" @click="emit('test', account)">
          <FontAwesomeIcon :icon="faCircleCheck" /> {{ busyId === account.id ? 'Checking...' : 'Test' }}
        </UiButton>
        <UiButton size="icon" title="Rename" aria-label="Rename" @click="startRename(account)"><FontAwesomeIcon :icon="faPen" /></UiButton>
        <UiButton size="icon" :title="account.is_active ? 'Disable' : 'Enable'" :aria-label="account.is_active ? 'Disable' : 'Enable'" @click="emit('toggle', account)"><FontAwesomeIcon :icon="faPowerOff" /></UiButton>
        <UiButton size="icon" variant="danger" title="Remove" aria-label="Remove" :disabled="busyId === account.id" @click="confirmRemove(account)"><FontAwesomeIcon :icon="faTrashCan" /></UiButton>
      </div>
    </li>
  </ul>
</template>

<style scoped>
.channel-accounts { display:grid; gap:.75rem; margin:0; padding:0; list-style:none; }
.channel-account { display:flex; align-items:flex-start; justify-content:space-between; gap:1rem; padding:.9rem 1rem; border:1px solid var(--ui-border); border-radius:var(--ui-radius-md); background:var(--ui-surface); }
.channel-account.is-inactive { background:var(--ui-surface-muted); }
.channel-account__main { display:grid; gap:.2rem; min-width:0; }
.channel-account__title { display:flex; flex-wrap:wrap; align-items:center; gap:.5rem; }
.channel-account__title strong { color:var(--ui-text-strong); }
.channel-account__identity { color:var(--ui-text); overflow-wrap:anywhere; }
.channel-account__meta { color:var(--ui-text-muted); font-size:.82rem; }
.channel-account__error { margin:.3rem 0 0; color:var(--ui-danger); font-size:.85rem; }
.channel-account__rename { display:flex; flex-wrap:wrap; align-items:center; gap:.4rem; }
.channel-account__rename .ui-input-wrap { min-width:14rem; }
.channel-account__actions { display:flex; flex:none; flex-wrap:wrap; justify-content:flex-end; gap:.35rem; }
@media (max-width: 640px) {
  .channel-account { flex-direction:column; }
  .channel-account__actions { justify-content:flex-start; }
}
</style>
