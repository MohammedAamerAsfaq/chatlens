<script setup>
import { computed, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faEnvelope } from '@fortawesome/free-solid-svg-icons'
import { emailAccountsApi } from '@/api'
import UiButton from '@/components/ui/UiButton.vue'
import UiCard from '@/components/ui/UiCard.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import UiPage from '@/components/ui/UiPage.vue'
import UiPageHeader from '@/components/ui/UiPageHeader.vue'
import ChannelAccountList from '@/features/channelAccounts/components/ChannelAccountList.vue'
import { emailAuthLabels, emailIdentity } from '@/features/channelAccounts/channelAccounts'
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
onMounted(() => { readSignInResult(); load() })
</script>

<template>
  <UiPage width="wide">
    <UiPageHeader eyebrow="Inbox" title="Email" description="Company mailboxes connected to ChatLens.">
      <template v-if="canManage" #actions>
        <UiButton variant="primary" @click="connect"><FontAwesomeIcon :icon="faEnvelope" /> Connect mailbox</UiButton>
      </template>
    </UiPageHeader>
    <UiNotice v-if="error" tone="danger">{{ error }}</UiNotice>
    <UiNotice v-else-if="notice" tone="success">{{ notice }}</UiNotice>
    <UiNotice tone="info">Mailboxes are registered and verified only for now. Emails are not synced into ChatLens yet.</UiNotice>

    <UiCard title="Connected mailboxes" subtitle="Google and Microsoft 365 mailboxes connect by signing in; any other mailbox through IMAP and SMTP.">
      <ChannelAccountList
        :accounts="accounts" :loading="loading" :can-manage="canManage" :busy-id="busyId"
        :identity="emailIdentity" :method="account => emailAuthLabels[account.auth_type]"
        empty-title="No mailboxes yet"
        :empty-description="canManage ? 'Connect a Google, Microsoft 365 or IMAP mailbox to get started.' : 'Ask an administrator to connect one.'"
        @test="test" @rename="rename" @toggle="toggle" @remove="remove"
      />
    </UiCard>
  </UiPage>
</template>
