<script setup>
import { computed, onMounted, onUnmounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faEnvelope } from '@fortawesome/free-solid-svg-icons'
import { emailAccountsApi } from '@/api'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiCard from '@/components/ui/UiCard.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import UiPage from '@/components/ui/UiPage.vue'
import UiPageHeader from '@/components/ui/UiPageHeader.vue'
import ChannelAccountList from '@/features/channelAccounts/components/ChannelAccountList.vue'
import { emailAuthLabels, emailIdentity, emailSync } from '@/features/channelAccounts/channelAccounts'
import { useChannelAccounts } from '@/features/channelAccounts/useChannelAccounts'
import { useAuthStore } from '@/stores/auth'

const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const canManage = computed(() => auth.hasPermission('conversations.accounts.manage'))
const { accounts, loading, error, notice, busyId, load, test, rename, toggle, remove } = useChannelAccounts(emailAccountsApi)

// Google / Microsoft sign-in comes back here with ?connected=<id> or ?error=<reason>.
function readSignInResult() {
  const { connected, error: signInError, ...rest } = route.query
  if (!connected && !signInError) return
  if (signInError) error.value = String(signInError)
  else notice.value = 'Mailbox connected.'
  router.replace({ query: rest })
}

const connect = () => router.push({ name: 'inbox-email-connect' })
// Sync state comes from the background sync task; refresh it while the page is open.
let timer = null
onMounted(() => { readSignInResult(); load(); timer = setInterval(() => { if (!busyId.value) load() }, 15000) })
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <UiPage width="wide">
    <UiPageHeader eyebrow="Inbox" title="Email accounts" description="Company mailboxes connected to ChatLens.">
      <template #actions>
        <UiButton @click="router.push({ name: 'inbox-email' })">Open Email Inbox</UiButton>
        <UiButton v-if="canManage" variant="primary" @click="connect"><FontAwesomeIcon :icon="faEnvelope" /> Connect mailbox</UiButton>
      </template>
    </UiPageHeader>
    <UiNotice v-if="error" tone="danger">{{ error }}</UiNotice>
    <UiNotice v-else-if="notice" tone="success">{{ notice }}</UiNotice>
    <UiNotice tone="info">
      Microsoft 365 mailboxes sync their Inbox and Sent Items into the Email Inbox every minute (the last 7 days on first connect).
      Google and IMAP mailboxes are registered only for now. If a Microsoft sign-in expires, connect the same mailbox again; its synced mail is kept.
    </UiNotice>

    <UiCard title="Connected mailboxes" subtitle="Google and Microsoft 365 mailboxes connect by signing in; any other mailbox through IMAP and SMTP.">
      <ChannelAccountList
        :accounts="accounts" :loading="loading" :can-manage="canManage" :busy-id="busyId"
        :identity="emailIdentity" :method="account => emailAuthLabels[account.auth_type]"
        empty-title="No mailboxes yet"
        :empty-description="canManage ? 'Connect a Google, Microsoft 365 or IMAP mailbox to get started.' : 'Ask an administrator to connect one.'"
        @test="test" @rename="rename" @toggle="toggle" @remove="remove"
      >
        <template #details="{ account }">
          <span v-if="emailSync(account)" class="email-sync">
            <UiBadge :tone="emailSync(account).tone" dot>{{ emailSync(account).label }}</UiBadge>
            <span v-if="emailSync(account).detail" :class="{ 'email-sync__error': ['warning', 'danger'].includes(emailSync(account).tone) }">{{ emailSync(account).detail }}</span>
          </span>
        </template>
      </ChannelAccountList>
    </UiCard>
  </UiPage>
</template>

<style scoped>
.email-sync { display:flex; flex-wrap:wrap; align-items:center; gap:.4rem; margin-top:.2rem; font-size:.82rem; color:var(--ui-text-muted); }
.email-sync__error { color:var(--ui-danger); }
</style>
