<script setup>
import { computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faTelegram } from '@fortawesome/free-brands-svg-icons'
import { telegramAccountsApi } from '@/api'
import UiButton from '@/components/ui/UiButton.vue'
import UiCard from '@/components/ui/UiCard.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import UiPage from '@/components/ui/UiPage.vue'
import UiPageHeader from '@/components/ui/UiPageHeader.vue'
import ChannelAccountList from '@/features/channelAccounts/components/ChannelAccountList.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import { telegramIdentity, telegramSync, telegramTypeLabels } from '@/features/channelAccounts/channelAccounts'
import { useChannelAccounts } from '@/features/channelAccounts/useChannelAccounts'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const auth = useAuthStore()
const canManage = computed(() => auth.hasPermission('conversations.accounts.manage'))
const { accounts, loading, error, notice, busyId, load, test, rename, toggle, remove } = useChannelAccounts(telegramAccountsApi)

const connect = () => router.push({ name: 'inbox-telegram-connect' })
const resume = account => router.push({ name: 'inbox-telegram-resume', params: { id: account.id } })
// Sync state comes from the listener service; refresh it while the page is open.
let timer = null
onMounted(() => { load(); timer = setInterval(() => { if (!busyId.value) load() }, 15000) })
onUnmounted(() => clearInterval(timer))
</script>

<template>
  <UiPage width="wide">
    <UiPageHeader eyebrow="Inbox" title="Telegram accounts" description="Telegram accounts and bots connected to this company.">
      <template #actions>
        <UiButton @click="router.push({ name: 'inbox-telegram' })">Open Telegram Inbox</UiButton>
        <UiButton v-if="canManage" variant="primary" @click="connect"><FontAwesomeIcon :icon="faTelegram" /> Connect Telegram</UiButton>
      </template>
    </UiPageHeader>
    <UiNotice v-if="error" tone="danger">{{ error }}</UiNotice>
    <UiNotice v-else-if="notice" tone="success">{{ notice }}</UiNotice>
    <UiNotice tone="info">Personal accounts sync their private chats and groups into the Telegram Inbox (broadcast channels are skipped). Bots are registered only; their messages are not synced yet.</UiNotice>

    <UiCard title="Connected accounts" subtitle="Personal accounts sign in like a linked device; bots see only the chats they are added to.">
      <ChannelAccountList
        :accounts="accounts" :loading="loading" :can-manage="canManage" :busy-id="busyId"
        :identity="telegramIdentity" :method="account => telegramTypeLabels[account.connection_type]"
        empty-title="No Telegram accounts yet"
        :empty-description="canManage ? 'Connect a personal Telegram account or a bot to get started.' : 'Ask an administrator to connect one.'"
        @test="test" @rename="rename" @toggle="toggle" @remove="remove" @resume="resume"
      >
        <template #details="{ account }">
          <span v-if="telegramSync(account)" class="telegram-sync">
            <UiBadge :tone="telegramSync(account).tone" dot>{{ telegramSync(account).label }}</UiBadge>
            <span v-if="telegramSync(account).detail" :class="{ 'telegram-sync__error': telegramSync(account).tone !== 'info' }">{{ telegramSync(account).detail }}</span>
          </span>
        </template>
      </ChannelAccountList>
    </UiCard>
  </UiPage>
</template>

<style scoped>
.telegram-sync { display:flex; flex-wrap:wrap; align-items:center; gap:.4rem; margin-top:.2rem; font-size:.82rem; color:var(--ui-text-muted); }
.telegram-sync__error { color:var(--ui-danger); }
</style>
