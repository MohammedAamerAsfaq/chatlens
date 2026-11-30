import { ref } from 'vue'
import { errorMessage } from '@/features/channelAccounts/channelAccounts'

// List state and actions shared by the Telegram and Email account pages.
export function useChannelAccounts(api) {
  const accounts = ref([])
  const loading = ref(false)
  const error = ref('')
  const notice = ref('')
  const busyId = ref(null)

  function replace(account) {
    const index = accounts.value.findIndex(item => item.id === account.id)
    if (index >= 0) accounts.value[index] = account
  }

  async function load() {
    loading.value = true
    try {
      accounts.value = (await api.list()).data
    } catch (exc) {
      error.value = errorMessage(exc, 'Unable to load accounts.')
    } finally {
      loading.value = false
    }
  }

  async function run(account, action) {
    error.value = ''; notice.value = ''; busyId.value = account.id
    try {
      await action()
    } catch (exc) {
      error.value = errorMessage(exc, 'The request failed.')
    } finally {
      busyId.value = null
    }
  }

  const test = account => run(account, async () => {
    const { data } = await api.test(account.id)
    replace(data.account)
    if (data.ok) notice.value = `${data.account.name}: ${data.detail}`
    else error.value = `${data.account.name}: ${data.detail}`
  })
  const rename = (account, name) => run(account, async () => {
    replace((await api.update(account.id, { name })).data)
  })
  const toggle = account => run(account, async () => {
    replace((await api.update(account.id, { is_active: !account.is_active })).data)
  })
  const remove = account => run(account, async () => {
    const { data } = await api.remove(account.id)
    accounts.value = accounts.value.filter(item => item.id !== account.id)
    if (data.warning) error.value = data.warning
    else notice.value = `${account.name} was removed.`
  })

  return { accounts, loading, error, notice, busyId, load, test, rename, toggle, remove }
}
