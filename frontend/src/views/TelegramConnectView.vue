<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { telegramAccountsApi } from '@/api'
import UiButton from '@/components/ui/UiButton.vue'
import UiCard from '@/components/ui/UiCard.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import UiFormField from '@/components/ui/UiFormField.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import UiPage from '@/components/ui/UiPage.vue'
import UiPageHeader from '@/components/ui/UiPageHeader.vue'
import UiRadioGroup from '@/components/ui/UiRadioGroup.vue'
import { errorField, errorMessage } from '@/features/channelAccounts/channelAccounts'

// Connect a Telegram bot (one step) or a personal account (phone -> code -> 2FA password).
// A personal login in progress is saved, so /inbox/telegram/connect/<id> resumes it.
const route = useRoute()
const router = useRouter()

const options = ref(null)
const loading = ref(true)
const busy = ref(false)
const error = ref(''), errorOn = ref(''), notice = ref('')
const account = ref(null)
const form = reactive({ type: 'user', name: '', phone_number: '', bot_token: '', code: '', password: '' })

const step = computed(() => {
  if (!account.value) return 'details'
  if (account.value.status === 'pending_password') return 'password'
  if (account.value.status === 'pending_code') return 'code'
  return 'done'
})
const typeOptions = computed(() => [
  { value: 'user', label: 'Personal account (sees your chats and groups)', disabled: !options.value?.personal_login_configured },
  { value: 'bot', label: 'Bot (sees only chats it is added to)' },
])
const blocked = computed(() => {
  if (!options.value) return ''
  if (!options.value.secrets_configured) return 'The server is missing CHANNEL_SECRETS_KEY, so Telegram logins cannot be stored safely. Ask your administrator to set it.'
  return ''
})

function fail(exc, fallback) {
  error.value = errorMessage(exc, fallback)
  errorOn.value = errorField(exc)
}
function fieldError(field) { return errorOn.value === field ? error.value : '' }

async function load() {
  try {
    const [optionsResponse, accountResponse] = await Promise.all([
      telegramAccountsApi.options(),
      route.params.id ? telegramAccountsApi.get(route.params.id) : Promise.resolve(null),
    ])
    options.value = optionsResponse.data
    if (!options.value.personal_login_configured) form.type = 'bot'
    if (accountResponse) {
      account.value = accountResponse.data
      if (step.value === 'done') router.replace({ name: 'inbox-telegram-accounts' })
    }
  } catch (exc) {
    fail(exc, 'Unable to load the Telegram connection settings.')
  } finally {
    loading.value = false
  }
}

async function submit(action, fallback) {
  busy.value = true; error.value = ''; errorOn.value = ''; notice.value = ''
  try {
    await action()
  } catch (exc) {
    fail(exc, fallback)
  } finally {
    busy.value = false
  }
}

const start = () => submit(async () => {
  if (form.type === 'bot') {
    await telegramAccountsApi.connectBot({ name: form.name.trim(), bot_token: form.bot_token.trim() })
    router.push({ name: 'inbox-telegram-accounts' })
    return
  }
  account.value = (await telegramAccountsApi.startLogin({ name: form.name.trim(), phone_number: form.phone_number.trim() })).data
  router.replace({ name: 'inbox-telegram-resume', params: { id: account.value.id } })
}, 'Unable to connect Telegram.')

const sendCode = () => submit(async () => {
  account.value = (await telegramAccountsApi.submitCode(account.value.id, form.code.trim())).data
  form.code = ''
  if (step.value === 'done') router.push({ name: 'inbox-telegram-accounts' })
}, 'The code could not be checked.')

const resend = () => submit(async () => {
  account.value = (await telegramAccountsApi.resendCode(account.value.id)).data
  notice.value = 'A new code was sent.'
}, 'A new code could not be sent.')

const sendPassword = () => submit(async () => {
  account.value = (await telegramAccountsApi.submitPassword(account.value.id, form.password)).data
  form.password = ''
  if (step.value === 'done') router.push({ name: 'inbox-telegram-accounts' })
}, 'The password could not be checked.')

function back() { router.push({ name: 'inbox-telegram-accounts' }) }
onMounted(load)
</script>

<template>
  <UiPage>
    <UiPageHeader eyebrow="Inbox / Telegram" title="Connect Telegram" description="Add a Telegram account or bot to this company.">
      <template #actions><UiButton @click="back">&larr; Back to Telegram</UiButton></template>
    </UiPageHeader>
    <UiNotice v-if="blocked" tone="warning">{{ blocked }}</UiNotice>
    <UiNotice v-if="error && !errorOn" tone="danger">{{ error }}</UiNotice>
    <UiNotice v-else-if="notice" tone="success">{{ notice }}</UiNotice>

    <UiCard v-if="loading"><UiEmptyState busy title="Loading..." /></UiCard>

    <UiCard v-else-if="step === 'details'" title="Account details">
      <form class="telegram-connect" @submit.prevent="start">
        <UiRadioGroup v-model="form.type" label="Connect as" :options="typeOptions"
          :hint="options?.personal_login_configured ? '' : 'Personal login is not set up on this server (TELEGRAM_API_ID / TELEGRAM_API_HASH).'" />
        <UiFormField label="Name in ChatLens" hint="Optional. Defaults to the Telegram username or phone number.">
          <UiInput v-model="form.name" placeholder="e.g. Dubai sales Telegram" />
        </UiFormField>
        <UiFormField v-if="form.type === 'user'" label="Phone number" hint="With country code. Telegram will send a login code to the app." :error="fieldError('phone_number')">
          <UiInput v-model="form.phone_number" type="tel" autocomplete="tel" placeholder="+971 50 123 4567" required />
        </UiFormField>
        <UiFormField v-else label="Bot token" hint="From @BotFather: /newbot or /token." :error="fieldError('bot_token')">
          <UiInput v-model="form.bot_token" autocomplete="off" placeholder="123456789:AA..." required />
        </UiFormField>
        <div class="telegram-connect__actions">
          <UiButton @click="back">Cancel</UiButton>
          <UiButton type="submit" variant="primary" :disabled="busy || !!blocked">
            {{ busy ? 'Connecting...' : form.type === 'bot' ? 'Verify and connect' : 'Send login code' }}
          </UiButton>
        </div>
      </form>
    </UiCard>

    <UiCard v-else-if="step === 'code'" title="Enter the login code" :subtitle="`Telegram sent a code to ${account.phone_number}. It arrives in the Telegram app, not by SMS.`">
      <form class="telegram-connect" @submit.prevent="sendCode">
        <UiFormField label="Login code" :error="fieldError('code')">
          <UiInput v-model="form.code" inputmode="numeric" autocomplete="one-time-code" placeholder="12345" required autofocus />
        </UiFormField>
        <div class="telegram-connect__actions">
          <UiButton :disabled="busy" @click="resend">Send a new code</UiButton>
          <UiButton type="submit" variant="primary" :disabled="busy">{{ busy ? 'Checking...' : 'Continue' }}</UiButton>
        </div>
      </form>
    </UiCard>

    <UiCard v-else-if="step === 'password'" title="Two-step verification" subtitle="This account has a cloud password. Enter it to finish signing in.">
      <form class="telegram-connect" @submit.prevent="sendPassword">
        <UiFormField label="Password" :error="fieldError('password')">
          <UiInput v-model="form.password" type="password" autocomplete="current-password" required autofocus />
        </UiFormField>
        <div class="telegram-connect__actions">
          <UiButton type="submit" variant="primary" :disabled="busy">{{ busy ? 'Checking...' : 'Finish' }}</UiButton>
        </div>
      </form>
    </UiCard>
  </UiPage>
</template>

<style scoped>
.telegram-connect { display:grid; gap:1rem; max-width:36rem; }
.telegram-connect__actions { display:flex; justify-content:flex-end; gap:.5rem; padding-top:.75rem; border-top:1px solid var(--ui-border); }
</style>
