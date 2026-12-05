import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import TimeoutSettingsView from '../TimeoutSettingsView.vue'

const api = vi.hoisted(() => ({ get: vi.fn(), save: vi.fn() }))
vi.mock('@/api', () => ({ timeoutSettingsApi: api }))

beforeEach(() => {
  vi.clearAllMocks()
  api.get.mockResolvedValue({ data: {
    trading: { pass1_seconds: 180, pass2_seconds: 300, stale_pass1_seconds: 600 },
    providers: [{ id: 1, name: 'Local', model: 'model', capability: 'agent', active: true, timeout: 360 }],
    routers: [], queues: [{ name: 'v2_pass1', display_name: 'Extraction', task_timeout_seconds: 180, lock_timeout_seconds: 300 }],
  } })
  api.save.mockImplementation(async data => ({ data }))
})

it('shows overlapping deadlines and saves modified values', async () => {
  const view = mount(TimeoutSettingsView)
  await flushPromises()
  expect(view.text()).toContain('The pass 1 task budget is no longer')
  await view.get('#provider-1').setValue('240')
  await view.get('button').trigger('click')
  await flushPromises()
  expect(api.save.mock.calls[0][0].providers[0].timeout).toBe(240)
  expect(view.text()).toContain('Saved.')
})
