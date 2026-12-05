<script setup>
import { computed, onMounted, ref } from 'vue'
import { timeoutSettingsApi } from '@/api'

const data = ref(null)
const error = ref('')
const saved = ref(false)
const saving = ref(false)

async function load() {
  try { data.value = (await timeoutSettingsApi.get()).data }
  catch (e) { error.value = e.response?.data?.detail || 'Unable to load timeout settings.' }
}

const warnings = computed(() => {
  if (!data.value) return []
  const result = []
  const { trading, queues, providers } = data.value
  const pass1 = queues.find(q => q.name === 'v2_pass1')
  const pass2 = queues.find(q => q.name === 'v2_pass2')
  if (pass1 && pass1.task_timeout_seconds <= trading.pass1_seconds)
    result.push('The pass 1 task budget is no longer than its extraction timeout. The gate and other work share that budget, so extraction can receive less time.')
  if (pass2 && pass2.task_timeout_seconds <= trading.pass2_seconds)
    result.push('The pass 2 task budget is no longer than one matching call timeout. Candidate searches and multiple batches share that budget.')
  if (trading.stale_pass1_seconds <= Math.max(trading.pass1_seconds, pass1?.task_timeout_seconds || 0))
    result.push('Stale pass 1 recovery may mark work as failed while a task is still running. Allow more time than the task and extraction limits.')
  for (const p of providers.filter(p => p.active && p.timeout)) {
    if (p.timeout < trading.pass1_seconds || p.timeout < trading.pass2_seconds)
      result.push(`${p.name}: its provider timeout is shorter than a trading stage timeout and will cap calls that use it.`)
  }
  for (const r of data.value.routers) {
    for (const m of r.members) {
      const limit = m.timeout || r.timeout
      if (limit < trading.pass1_seconds || limit < trading.pass2_seconds)
        result.push(`${r.name} / ${m.name}: its ${limit}-second router limit can shorten trading calls routed through this member.`)
    }
  }
  return result
})

async function save() {
  error.value = ''; saved.value = false; saving.value = true
  try {
    const payload = JSON.parse(JSON.stringify(data.value))
    for (const p of payload.providers) if (p.timeout === '') p.timeout = null
    for (const r of payload.routers) for (const m of r.members) if (m.timeout === '') m.timeout = null
    data.value = (await timeoutSettingsApi.save(payload)).data
    saved.value = true
  } catch (e) { error.value = e.response?.data?.detail || 'Unable to save timeout settings.' }
  finally { saving.value = false }
}

onMounted(load)
</script>

<template>
  <main class="timeout-page">
    <header><div><h1>Timeout Settings</h1><p>Manage AI, trading and background work deadlines. All values are in seconds.</p></div><button :disabled="!data || saving" @click="save">{{ saving ? 'Saving...' : 'Save changes' }}</button></header>
    <p v-if="error" class="notice error">{{ error }}</p><p v-if="saved" class="notice success">Saved. New tasks and calls use these settings; existing work keeps its current deadlines.</p>
    <template v-if="data">
      <section class="notice info"><strong>How limits interact</strong><p>A call uses the shortest applicable provider, trading stage, router and remaining task limits. The task budget includes earlier work and time waiting for a provider slot. Direct provider timeouts measure network inactivity; router calls also have a total deadline.</p><p>Trading, providers and routers below belong to this workspace. Queue settings are shared across all workspaces. Other fixed integration, frontend and transport timeouts are not controlled on this page.</p></section>
      <section v-if="warnings.length" class="notice warning"><strong>Check these relationships</strong><ul><li v-for="w in warnings" :key="w">{{ w }}</li></ul></section>
      <section class="card"><h2>Trading stages and recovery</h2>
        <label>Extraction call (pass 1)<input v-model.number="data.trading.pass1_seconds" type="number" min="1" max="7200" step="1"></label><small>Maximum for the inquiry extraction call. The gate runs first and the queue budget may leave less time.</small>
        <label>Matching call (pass 2)<input v-model.number="data.trading.pass2_seconds" type="number" min="1" max="7200" step="1"></label><small>Maximum per matching call. A task may make several calls; all batches and candidate searches share the queue budget.</small>
        <label>Stale extraction recovery<input v-model.number="data.trading.stale_pass1_seconds" type="number" min="1" max="7200" step="1"></label><small>Marks an extraction log as stale when it has not been updated for this long. It does not stop the worker. Set above the pass 1 task budget to avoid premature recovery.</small>
      </section>
      <section class="card"><h2>AI provider requests</h2><p>Blank means no provider-specific limit is configured; the caller or provider fallback applies. This setting also bounds waiting for a concurrency slot. It does not change embedding or provider connection-test timeouts.</p>
        <div v-for="p in data.providers" :key="p.id" class="row"><div><strong>{{ p.name }}</strong><small>{{ p.model }} · {{ p.capability }}{{ p.active ? ' · active' : '' }}</small></div><label :for="`provider-${p.id}`">Timeout<input :id="`provider-${p.id}`" v-model.number="p.timeout" type="number" min="1" max="7200" step="1" placeholder="Not set"></label></div>
        <p v-if="!data.providers.length">No chat or agent providers configured.</p>
      </section>
      <section class="card"><h2>Kiwi Routers</h2><p>Used only for requests routed through Kiwi Router. A member value overrides its router default; the provider and remaining task limits can shorten it further. Blank member values inherit the router default.</p>
        <div v-for="r in data.routers" :key="r.id" class="subsection"><label>{{ r.name }} — default<input v-model.number="r.timeout" type="number" min="1" max="7200" step="1"></label><label v-for="m in r.members" :key="m.id">{{ m.name }} — member override<input v-model.number="m.timeout" type="number" min="1" max="7200" step="1" placeholder="Inherit"></label></div>
        <p v-if="!data.routers.length">No routers configured.</p>
      </section>
      <section class="card"><h2>Background queues <span>Shared across workspaces</span></h2><p>Task budget is shared by the entire task, including provider waits and multiple calls; it is a cooperative deadline and does not forcibly stop every kind of work. Heartbeat timeout detects lost workers based on missing heartbeats; it does not limit normal task duration.</p>
        <div v-for="q in data.queues" :key="q.name" class="queue"><strong>{{ q.display_name }}</strong><small>{{ q.name }}</small><div class="queue-inputs"><label>Task budget<input v-model.number="q.task_timeout_seconds" type="number" min="1" max="7200" step="1"></label><label>Lost-worker heartbeat<input v-model.number="q.lock_timeout_seconds" type="number" min="1" max="7200" step="1"></label></div></div>
      </section>
    </template>
  </main>
</template>

<style scoped>
.timeout-page{height:100%;overflow:auto;padding:var(--ui-page-padding);background:var(--ui-bg);color:var(--ui-text)}header{display:flex;justify-content:space-between;gap:20px;align-items:start}h1{font-size:1.7rem;color:var(--ui-text-strong);font-weight:700}header p,.card p,small{color:var(--ui-text-muted)}button{background:var(--ui-primary);color:var(--ui-on-primary);padding:10px 16px;border:0;border-radius:6px;font-weight:700}button:disabled{opacity:.5}.card,.notice{margin-top:16px;border:1px solid var(--ui-border);border-radius:10px;padding:18px;background:var(--ui-surface)}h2{font-size:1.05rem;font-weight:700;color:var(--ui-text-strong)}h2 span{font-size:.75rem;color:var(--ui-text-muted)}.notice p{margin-top:8px}.error,.warning{background:#fff4e6;color:#803900}.success{background:var(--ui-success-soft);color:var(--ui-success)}.info{line-height:1.5}ul{list-style:disc;margin:8px 0 0 20px}label{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-top:14px;font-weight:600}input{width:115px;border:1px solid var(--ui-border-strong);border-radius:5px;padding:7px;color:var(--ui-text);background:var(--ui-surface)}small{display:block;font-size:.8rem;line-height:1.4;margin-top:4px}.row,.queue,.subsection{padding:12px 0;border-bottom:1px solid var(--ui-border)}.row{display:flex;justify-content:space-between;align-items:center;gap:12px}.row label{margin:0}.queue-inputs{display:flex;gap:24px}.queue-inputs label{gap:10px}@media(max-width:700px){header,.row,.queue-inputs{flex-direction:column;align-items:stretch}label{gap:8px}}
</style>
