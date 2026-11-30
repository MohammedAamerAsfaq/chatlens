<script setup>
import { computed, onMounted } from 'vue'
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
import { telegramIdentity, telegramTypeLabels } from '@/features/channelAccounts/channelAccounts'
import { useChannelAccounts } from '@/features/channelAccounts/useChannelAccounts'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const auth = useAuthStore()
const canManage = computed(() => auth.hasPermission('conversations.accounts.manage'))
const { accounts, loading, error, notice, busyId, load, test, rename, toggle, remove } = useChannelAccounts(telegramAccountsApi)

const connect = () => router.push({ name: 'inbox-telegram-connect' })
const resume = account => router.push({ name: 'inbox-telegram-resume', params: { id: account.id } })
onMounted(load)
</script>

<template>
  <UiPage width="wide">
    <UiPageHeader eyebrow="Inbox" title="Telegram" description="Telegram accounts and bots connected to this company.">
      <template v-if="canManage" #actions>
        <UiButton variant="primary" @click="connect"><FontAwesomeIcon :icon="faTelegram" /> Connect Telegram</UiButton>
      </template>
    </UiPageHeader>
    <UiNotice v-if="error" tone="danger">{{ error }}</UiNotice>
    <UiNotice v-else-if="notice" tone="success">{{ notice }}</UiNotice>
    <UiNotice tone="info">Accounts are registered and verified only for now. Telegram messages are not synced into ChatLens yet.</UiNotice>

    <UiCard title="Connected accounts" subtitle="Personal accounts sign in like a linked device; bots see only the chats they are added to.">
      <ChannelAccountList
        :accounts="accounts" :loading="loading" :can-manage="canManage" :busy-id="busyId"
        :identity="telegramIdentity" :method="account => telegramTypeLabels[account.connection_type]"
        empty-title="No Telegram accounts yet"
        :empty-description="canManage ? 'Connect a personal Telegram account or a bot to get started.' : 'Ask an administrator to connect one.'"
        @test="test" @rename="rename" @toggle="toggle" @remove="remove" @resume="resume"
      />
    </UiCard>
  </UiPage>
</template>
