<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faGoogle, faMicrosoft } from '@fortawesome/free-brands-svg-icons'
import { faServer } from '@fortawesome/free-solid-svg-icons'
import { emailAccountsApi } from '@/api'
import UiButton from '@/components/ui/UiButton.vue'
import UiCard from '@/components/ui/UiCard.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import UiFormField from '@/components/ui/UiFormField.vue'
import UiInput from '@/components/ui/UiInput.vue'
import UiNotice from '@/components/ui/UiNotice.vue'
import UiPage from '@/components/ui/UiPage.vue'
import UiPageHeader from '@/components/ui/UiPageHeader.vue'
import UiSelect from '@/components/ui/UiSelect.vue'
import { errorField, errorMessage } from '@/features/channelAccounts/channelAccounts'

// Connect a mailbox: sign in with Google or Microsoft (redirects away and back to the Email
// page), or enter IMAP/SMTP details, which are checked before the mailbox is saved.
const router = useRouter()

const presets = [
  { value: 'custom', label: 'Other / custom server', imap: ['', 993, 'ssl'], smtp: ['', 465, 'ssl'] },
  { value: 'gmail', label: 'Gmail (app password)', imap: ['imap.gmail.com', 993, 'ssl'], smtp: ['smtp.gmail.com', 465, 'ssl'] },
  { value: 'outlook', label: 'Outlook / Microsoft 365', imap: ['outlook.office365.com', 993, 'ssl'], smtp: ['smtp.office365.com', 587, 'starttls'] },
  { value: 'yahoo', label: 'Yahoo Mail', imap: ['imap.mail.yahoo.com', 993, 'ssl'], smtp: ['smtp.mail.yahoo.com', 465, 'ssl'] },
  { value: 'icloud', label: 'iCloud Mail', imap: ['imap.mail.me.com', 993, 'ssl'], smtp: ['smtp.mail.me.com', 587, 'starttls'] },
  { value: 'zoho', label: 'Zoho Mail', imap: ['imap.zoho.com', 993, 'ssl'], smtp: ['smtp.zoho.com', 465, 'ssl'] },
  { value: 'godaddy', label: 'GoDaddy Workspace', imap: ['imap.secureserver.net', 993, 'ssl'], smtp: ['smtpout.secureserver.net', 465, 'ssl'] },
]
const securityOptions = [
  { value: 'ssl', label: 'SSL/TLS' },
  { value: 'starttls', label: 'STARTTLS' },
  { value: 'none', label: 'None (not recommended)' },
]

const options = ref(null)
const loading = ref(true)
const busy = ref('')
const error = ref(''), errorOn = ref('')
const method = ref('')
const preset = ref('custom')
const form = reactive({
  name: '', email_address: '', username: '', password: '',
  imap_host: '', imap_port: 993, imap_security: 'ssl', smtp_host: '', smtp_port: 465, smtp_security: 'ssl',
})

const blocked = computed(() => options.value && !options.value.secrets_configured
  ? 'The server is missing CHANNEL_SECRETS_KEY, so mailbox logins cannot be stored safely. Ask your administrator to set it.'
  : '')
const oauthProviders = computed(() => [
  { key: 'gmail', label: 'Sign in with Google', icon: faGoogle, configured: options.value?.providers?.gmail },
  { key: 'microsoft', label: 'Sign in with Microsoft', icon: faMicrosoft, configured: options.value?.providers?.microsoft },
])

function applyPreset(value) {
  preset.value = value
  const chosen = presets.find(item => item.value === value)
  ;[form.imap_host, form.imap_port, form.imap_security] = chosen.imap
  ;[form.smtp_host, form.smtp_port, form.smtp_security] = chosen.smtp
}
function fail(exc, fallback) { error.value = errorMessage(exc, fallback); errorOn.value = errorField(exc) }
function fieldError(field) { return errorOn.value === field ? error.value : '' }

async function load() {
  try { options.value = (await emailAccountsApi.options()).data }
  catch (exc) { fail(exc, 'Unable to load the email connection settings.') }
  finally { loading.value = false }
}

async function signIn(provider) {
  busy.value = provider; error.value = ''; errorOn.value = ''
  try {
    const { data } = await emailAccountsApi.startOAuth(provider, form.name.trim())
    window.location.assign(data.authorization_url)
  } catch (exc) {
    fail(exc, 'Sign-in could not be started.')
    busy.value = ''
  }
}

async function connectImap() {
  busy.value = 'imap'; error.value = ''; errorOn.value = ''
  try {
    await emailAccountsApi.connectImap({
      ...form, name: form.name.trim(), email_address: form.email_address.trim(), username: form.username.trim(),
      imap_host: form.imap_host.trim(), smtp_host: form.smtp_host.trim(),
      imap_port: Number(form.imap_port), smtp_port: Number(form.smtp_port),
    })
    router.push({ name: 'inbox-email-accounts', query: { connected: 'imap' } })
  } catch (exc) {
    fail(exc, 'The mailbox could not be connected.')
  } finally {
    busy.value = ''
  }
}

function back() { router.push({ name: 'inbox-email-accounts' }) }
onMounted(load)
</script>

<template>
  <UiPage>
    <UiPageHeader eyebrow="Inbox / Email" title="Connect mailbox" description="Add a company mailbox to ChatLens.">
      <template #actions><UiButton @click="back">&larr; Back to Email</UiButton></template>
    </UiPageHeader>
    <UiNotice v-if="blocked" tone="warning">{{ blocked }}</UiNotice>
    <UiNotice v-if="error && !errorOn" tone="danger">{{ error }}</UiNotice>

    <UiCard v-if="loading"><UiEmptyState busy title="Loading..." /></UiCard>
    <template v-else>
      <UiCard title="How should this mailbox connect?" subtitle="Signing in is the safest option for Google and Microsoft mailboxes; ChatLens never sees the password.">
        <div class="email-connect__name">
          <UiFormField label="Name in ChatLens" hint="Optional. Defaults to the email address.">
            <UiInput v-model="form.name" placeholder="e.g. Sales inbox" />
          </UiFormField>
        </div>
        <div class="email-connect__methods">
          <div v-for="provider in oauthProviders" :key="provider.key" class="email-connect__method">
            <UiButton variant="outline" :disabled="!provider.configured || !!blocked || !!busy" @click="signIn(provider.key)">
              <FontAwesomeIcon :icon="provider.icon" /> {{ busy === provider.key ? 'Opening...' : provider.label }}
            </UiButton>
            <small v-if="!provider.configured">Not set up on this server yet.</small>
            <small v-else>Redirect URI: {{ options.redirect_uris[provider.key] }}</small>
          </div>
          <div class="email-connect__method">
            <UiButton :variant="method === 'imap' ? 'soft' : 'outline'" :aria-pressed="method === 'imap'" :disabled="!!blocked" @click="method = 'imap'">
              <FontAwesomeIcon :icon="faServer" /> IMAP / SMTP
            </UiButton>
            <small>Any other mailbox, using its server settings.</small>
          </div>
        </div>
      </UiCard>

      <UiCard v-if="method === 'imap'" title="IMAP / SMTP settings" subtitle="Both servers are signed in to before the mailbox is saved. Many providers need an app password here.">
        <form class="email-connect__form" @submit.prevent="connectImap">
          <UiFormField class="wide" label="Provider">
            <UiSelect :model-value="preset" :options="presets" @update:model-value="applyPreset" />
          </UiFormField>
          <UiFormField label="Email address" :error="fieldError('email_address')">
            <UiInput v-model="form.email_address" type="email" autocomplete="email" required />
          </UiFormField>
          <UiFormField label="Username" hint="Leave blank to use the email address.">
            <UiInput v-model="form.username" autocomplete="username" />
          </UiFormField>
          <UiFormField class="wide" label="Password or app password" :error="fieldError('password')">
            <UiInput v-model="form.password" type="password" autocomplete="new-password" required />
          </UiFormField>
          <UiFormField label="IMAP server" :error="fieldError('imap_host')"><UiInput v-model="form.imap_host" placeholder="imap.example.com" required /></UiFormField>
          <div class="email-connect__pair">
            <UiFormField label="Port"><UiInput v-model="form.imap_port" type="number" min="1" max="65535" required /></UiFormField>
            <UiFormField label="Security"><UiSelect v-model="form.imap_security" :options="securityOptions" /></UiFormField>
          </div>
          <UiFormField label="SMTP server" :error="fieldError('smtp_host')"><UiInput v-model="form.smtp_host" placeholder="smtp.example.com" required /></UiFormField>
          <div class="email-connect__pair">
            <UiFormField label="Port"><UiInput v-model="form.smtp_port" type="number" min="1" max="65535" required /></UiFormField>
            <UiFormField label="Security"><UiSelect v-model="form.smtp_security" :options="securityOptions" /></UiFormField>
          </div>
          <div class="email-connect__actions wide">
            <UiButton @click="back">Cancel</UiButton>
            <UiButton type="submit" variant="primary" :disabled="!!busy || !!blocked">{{ busy === 'imap' ? 'Checking both servers...' : 'Verify and connect' }}</UiButton>
          </div>
        </form>
      </UiCard>
    </template>
  </UiPage>
</template>

<style scoped>
.email-connect__name { max-width:28rem; margin-bottom:1rem; }
.email-connect__methods { display:grid; grid-template-columns:repeat(auto-fit,minmax(14rem,1fr)); gap:1rem; }
.email-connect__method { display:grid; gap:.35rem; align-content:start; }
.email-connect__method small { color:var(--ui-text-muted); overflow-wrap:anywhere; }
.email-connect__form { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:1rem; }
.email-connect__form .wide { grid-column:1 / -1; }
.email-connect__pair { display:grid; grid-template-columns:7rem minmax(0,1fr); gap:.75rem; }
.email-connect__actions { display:flex; justify-content:flex-end; gap:.5rem; padding-top:.75rem; border-top:1px solid var(--ui-border); }
@media (max-width: 700px) { .email-connect__form { grid-template-columns:1fr; } }
</style>
