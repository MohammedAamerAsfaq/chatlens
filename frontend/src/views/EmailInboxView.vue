<script setup>
import { computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter } from 'vue-router'
import UiButton from '@/components/ui/UiButton.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import EmailThreadList from '@/features/emailInbox/EmailThreadList.vue'
import EmailMessagePanel from '@/features/emailInbox/EmailMessagePanel.vue'
import { useEmailInbox } from '@/features/emailInbox/useEmailInbox'
import { emailSync } from '@/features/channelAccounts/channelAccounts'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const auth = useAuthStore()
const inbox = useEmailInbox()
const canSeeAccounts = computed(() => auth.hasPermission('conversations.accounts.view'))
const canManage = computed(() => auth.hasPermission('conversations.accounts.manage'))
const canSend = computed(() => auth.hasPermission('conversations.messages.send'))
const noMailboxes = computed(() => canSeeAccounts.value && !inbox.loadingThreads.value && !inbox.syncedAccounts.value.length && !inbox.threads.value.length)

let searchTimer = null
watch(() => [inbox.filters.account, inbox.filters.unread], () => inbox.loadThreads())
watch(() => inbox.filters.search, () => {
  clearTimeout(searchTimer)
  searchTimer = setTimeout(() => inbox.loadThreads(), 300)
})

async function reply(text, replyAll, done) {
  if (await inbox.reply(text, replyAll)) done()
}

onMounted(inbox.start)
onUnmounted(() => { inbox.stop(); clearTimeout(searchTimer) })
</script>

<template>
  <div class="em-inbox">
    <header class="em-inbox__header">
      <div>
        <h1>Email Inbox</h1>
        <p>Inbox and Sent Items of connected Microsoft 365 mailboxes, synced every minute.</p>
      </div>
      <UiButton v-if="canSeeAccounts" @click="router.push({ name: 'inbox-email-accounts' })">Manage mailboxes</UiButton>
    </header>

    <div class="em-inbox__notices">
      <UiNotice v-if="inbox.error.value" tone="danger">{{ inbox.error.value }}</UiNotice>
      <UiNotice v-for="account in inbox.notSyncing.value" :key="`sync-${account.id}`" :tone="emailSync(account).tone">
        {{ account.name }} is not syncing: {{ emailSync(account).detail }}
      </UiNotice>
      <UiNotice v-for="account in inbox.needsAttention.value" :key="`err-${account.id}`" tone="danger">
        {{ account.name }} needs attention: {{ account.last_error || 'the Microsoft sign-in is no longer working.' }}
      </UiNotice>
      <UiNotice v-if="inbox.importing.value" tone="info">Importing the last 7 days of email. Conversations appear as they are imported.</UiNotice>
      <UiNotice v-if="inbox.unsupportedAccounts.value.length" tone="info">
        Not synced yet: {{ inbox.unsupportedAccounts.value.map(account => account.name).join(', ') }}. Inbox syncing is available for Microsoft 365 mailboxes for now.
      </UiNotice>
    </div>

    <UiEmptyState
      v-if="noMailboxes" title="No Microsoft 365 mailbox connected"
      :description="canManage ? 'Connect a Microsoft 365 mailbox to see its email conversations here.' : 'Ask an administrator to connect one.'"
    >
      <UiButton v-if="canManage" variant="primary" @click="router.push({ name: 'inbox-email-connect' })">Connect mailbox</UiButton>
    </UiEmptyState>

    <div v-else class="em-inbox__workspace">
      <EmailThreadList
        v-model:account="inbox.filters.account" v-model:unread="inbox.filters.unread" v-model:search="inbox.filters.search"
        class="em-inbox__threads" :threads="inbox.threads.value" :selected-thread-id="inbox.selectedThreadId.value"
        :accounts="inbox.syncedAccounts.value" :loading="inbox.loadingThreads.value" @select="inbox.selectThread"
      />
      <EmailMessagePanel
        class="em-inbox__panel" :thread="inbox.selectedThread.value" :messages="inbox.messages.value"
        :loading="inbox.loadingMessages.value" :loading-older="inbox.loadingOlder.value" :has-older="inbox.hasOlder.value"
        :can-send="canSend" :sending="inbox.sending.value" :send-error="inbox.sendError.value"
        @load-older="inbox.loadOlder" @reply="reply" @retry="inbox.retry"
      />
    </div>
  </div>
</template>

<style scoped>
.em-inbox { display:flex; flex-direction:column; height:100%; min-height:0; background:var(--ui-bg); color:var(--ui-text); font-family:var(--ui-font-sans); }
.em-inbox__header { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:.75rem; padding:.85rem 1rem; border-bottom:1px solid var(--ui-border); background:var(--ui-surface); }
.em-inbox__header h1 { margin:0; color:var(--ui-text-strong); font-size:1.1rem; }
.em-inbox__header p { margin:.15rem 0 0; color:var(--ui-text-muted); font-size:.85rem; }
.em-inbox__notices { display:grid; gap:.5rem; padding:0 1rem; }
.em-inbox__notices:not(:empty) { padding:.75rem 1rem; }
.em-inbox__workspace { display:flex; flex:1; min-height:0; }
.em-inbox__threads { width:22rem; flex:none; }
.em-inbox__panel { flex:1; }
@media (max-width: 760px) {
  .em-inbox__workspace { flex-direction:column; }
  .em-inbox__threads { width:auto; max-height:40vh; }
}
</style>
