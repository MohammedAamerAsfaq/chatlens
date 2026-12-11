import axios from 'axios'

function getCsrfToken() {
  const match = document.cookie.match(/csrftoken=([^;]+)/)
  return match ? match[1] : ''
}

const http = axios.create({
  baseURL: '/api',
  withCredentials: true,
})

http.interceptors.request.use(config => {
  if (['post', 'put', 'patch', 'delete'].includes(config.method)) {
    config.headers['X-CSRFToken'] = getCsrfToken()
  }
  return config
})

http.interceptors.response.use(
  res => res,
  err => {
    if (err.response?.status === 401 && !err.config?.url?.includes('/auth/')) {
      window.location.href = '/login'
    }
    return Promise.reject(err)
  },
)

export const authApi = {
  login:  (data)  => http.post('/auth/login/',  data),
  logout: ()      => http.post('/auth/logout/'),
  me:     ()      => http.get('/auth/me/'),
  selectCompany: (company_id) => http.post('/auth/select-company/', { company_id }),
  updatePreferences: (data) => http.patch('/auth/preferences/', data),
  updateCurrentCompanySettings: (data) => http.patch('/auth/current-company-settings/', data),
  updateAccount: (data) => http.patch('/auth/account/', data),
}

export const companyAccessApi = {
  users: () => http.get('/company/users/'),
  createUser: (data) => http.post('/company/users/', data),
  updateUser: (id, data) => http.patch(`/company/users/${id}/`, data),
  removeUser: (id) => http.delete(`/company/users/${id}/`),
  setUserPassword: (id, password) => http.post(`/company/users/${id}/password/`, { password }),
  passwordRules: () => http.get('/company/users/password-rules/'),
  communicationAccounts: () => http.get('/company/communication-accounts/'),
  updateUserCommunicationAccounts: (id, data) => http.put(
    `/company/users/${id}/communication-accounts/`, data,
  ),
  roles: () => http.get('/company/roles/'),
  createRole: (data) => http.post('/company/roles/', data),
  updateRole: (id, data) => http.patch(`/company/roles/${id}/`, data),
  permissions: () => http.get('/company/permissions/'),
}

export const clientPulseApi = {
  clients: (params = {}) => http.get('/clientpulse/clients/', { params }),
  createClient: (data) => http.post('/clientpulse/clients/', data),
  conversationContacts: (params = {}) => http.get('/clientpulse/conversation-contacts/', { params }),
  convertConversationContact: (contactId, data) => http.post(
    `/clientpulse/conversation-contacts/${contactId}/convert/`, data,
  ),
  client: (id) => http.get(`/clientpulse/clients/${id}/`),
  updateClient: (id, data) => http.patch(`/clientpulse/clients/${id}/`, data),
  deactivateClient: (id) => http.post(`/clientpulse/clients/${id}/deactivate/`),
  activateClient: (id) => http.post(`/clientpulse/clients/${id}/activate/`),
  archiveClient: (id) => http.post(`/clientpulse/clients/${id}/archive/`),
  timeline: (id) => http.get(`/clientpulse/clients/${id}/timeline/`),
  conversations: (id, params = {}) => http.get(`/clientpulse/clients/${id}/conversations/`, { params }),
  sendFollowUp: (id, data) => http.post(`/clientpulse/clients/${id}/follow-up/`, data, { timeout: 15000 }),
  notes: (id) => http.get(`/clientpulse/clients/${id}/notes/`),
  addNote: (id, data) => http.post(`/clientpulse/clients/${id}/notes/`, data),
  updateNote: (id, noteId, data) => http.patch(`/clientpulse/notes/${noteId}/`, data),
  deleteNote: (id, noteId) => http.delete(`/clientpulse/notes/${noteId}/`),
  consents: (id) => http.get(`/clientpulse/clients/${id}/consents/`),
  saveConsent: (id, data) => http.put(`/clientpulse/clients/${id}/consents/`, data),
  addIdentity: (id, data) => http.post(`/clientpulse/clients/${id}/identities/`, data),
  deleteIdentity: (id, identityId) => http.delete(`/clientpulse/clients/${id}/identities/${identityId}/`),
  tags: () => http.get('/clientpulse/tags/'),
  createTag: (data) => http.post('/clientpulse/tags/', data),
  updateTag: (id, data) => http.patch(`/clientpulse/tags/${id}/`, data),
  deleteTag: (id) => http.delete(`/clientpulse/tags/${id}/`),
  options: () => http.get('/clientpulse/options/'),
  settings: () => http.get('/clientpulse/settings/'),
  updateSettings: (data) => http.patch('/clientpulse/settings/', data),
  dashboard: (params = {}) => http.get('/clientpulse/dashboard/', { params }),
  reminderPhrases: () => http.get('/clientpulse/reminder-phrases/'),
  createReminderPhrase: (data) => http.post('/clientpulse/reminder-phrases/', data),
  updateReminderPhrase: (id, data) => http.patch(`/clientpulse/reminder-phrases/${id}/`, data),
  deleteReminderPhrase: (id) => http.delete(`/clientpulse/reminder-phrases/${id}/`),
  reorderReminderPhrases: (ids) => http.post('/clientpulse/reminder-phrases/order/', { ids }),
  reminders: (params = {}) => http.get('/clientpulse/reminders/', { params }),
  createReminder: (data) => http.post('/clientpulse/reminders/', data),
  updateReminder: (id, data) => http.patch(`/clientpulse/reminders/${id}/`, data),
  reminderThread: (id) => http.get(`/clientpulse/reminders/${id}/thread/`),
  completeReminder: (id) => http.post(`/clientpulse/reminders/${id}/complete/`),
  snoozeReminder: (id, snoozed_until) => http.post(`/clientpulse/reminders/${id}/snooze/`, { snoozed_until }),
  cancelReminder: (id) => http.post(`/clientpulse/reminders/${id}/cancel/`),
  notifications: () => http.get('/clientpulse/notifications/'),
  notificationPreferences: () => http.get('/clientpulse/notification-preferences/'),
  readNotification: (id) => http.post(`/clientpulse/notifications/${id}/read/`),
  dismissNotification: (id) => http.post(`/clientpulse/notifications/${id}/dismiss/`),
}

export const realEstateApi = {
  listPrompts: () => http.get('/real-estate/prompts/'),
  savePrompt: (key, body, agent_config, kiwi_router) => http.patch(
    `/real-estate/prompts/${key}/`, { body, agent_config, kiwi_router },
  ),
  savePromptAgent: (key, agent_config, kiwi_router) => http.patch(
    `/real-estate/prompts/${key}/`, { agent_config, kiwi_router },
  ),
  resetPrompt: key => http.delete(`/real-estate/prompts/${key}/`),
  // How extraction tells a sale price from a year's rent (off / AI knowledge / web search / price table).
  getPriceCheck: () => http.get('/real-estate/prompts/price-check/'),
  getLocationSearch: () => http.get('/real-estate/prompts/location-search/'),
  setLocationSearch: mode => http.put('/real-estate/prompts/location-search/', { mode }),
  setPriceCheck: mode => http.put('/real-estate/prompts/price-check/', { mode }),
  marketPrices: () => http.get('/real-estate/market-prices/'),
  createMarketPrice: data => http.post('/real-estate/market-prices/', data),
  updateMarketPrice: (id, data) => http.patch(`/real-estate/market-prices/${id}/`, data),
  deleteMarketPrice: id => http.delete(`/real-estate/market-prices/${id}/`),
  listPromptAgentOptions: () => http.get('/real-estate/prompts/agent-options/'),
  listPromptKiwiRouterOptions: () => http.get('/real-estate/prompts/kiwi-router-options/'),
  listAgentLogs: (params = {}) => http.get('/real-estate/prompts/agent-logs/', { params }),
  getActiveAgent: () => http.get('/prompts/active-agent/'),
  saveAgentPricing: data => http.patch('/prompts/active-agent/', data),
  propertyTypes: (params = {}) => http.get('/real-estate/property-types/', { params }),
  createPropertyType: data => http.post('/real-estate/property-types/', data),
  updatePropertyType: (id, data) => http.patch(`/real-estate/property-types/${id}/`, data),
  deactivatePropertyType: id => http.delete(`/real-estate/property-types/${id}/`),
  propertyAttributes: (params = {}) => http.get('/real-estate/property-attributes/', { params }),
  createPropertyAttribute: data => http.post('/real-estate/property-attributes/', data),
  updatePropertyAttribute: (id, data) => http.patch(`/real-estate/property-attributes/${id}/`, data),
  deletePropertyAttribute: id => http.delete(`/real-estate/property-attributes/${id}/`),
  properties: (params = {}) => http.get('/real-estate/properties/', { params }),
  propertyHierarchyOptions: () => http.get('/real-estate/properties/hierarchy-options/'),
  createProperty: data => http.post('/real-estate/properties/', data),
  updateProperty: (id, data) => http.patch(`/real-estate/properties/${id}/`, data),
  archiveProperty: id => http.delete(`/real-estate/properties/${id}/`),
  propertyMarketActivity: id => http.get(`/real-estate/properties/${id}/market-activity/`),
  parties: (params = {}) => http.get('/real-estate/parties/', { params }),
  createParty: data => http.post('/real-estate/parties/', data),
  updateParty: (id, data) => http.patch(`/real-estate/parties/${id}/`, data),
  deactivateParty: id => http.delete(`/real-estate/parties/${id}/`),
  propertyPartyAssociations: (params = {}) => http.get('/real-estate/property-party-associations/', { params }),
  createPropertyPartyAssociation: data => http.post('/real-estate/property-party-associations/', data),
  updatePropertyPartyAssociation: (id, data) => http.patch(`/real-estate/property-party-associations/${id}/`, data),
  deletePropertyPartyAssociation: id => http.delete(`/real-estate/property-party-associations/${id}/`),
  previewPropertyImport: file => {
    const data = new FormData()
    data.append('file', file)
    return http.post('/real-estate/properties/import-preview/', data)
  },
  previewRealEstateMockSources: (files, recordLimit) => {
    const data = new FormData()
    files.forEach(file => data.append('files', file))
    data.append('record_limit', String(recordLimit))
    return http.post('/real-estate/properties/mock-source-preview/', data)
  },
  mockSourceFiles: () => http.get('/real-estate/mock-source-records/available-files/'),
  mockSourceRecords: (params = {}) => http.get('/real-estate/mock-source-records/', { params }),
  mockSourceSummary: () => http.get('/real-estate/mock-source-records/summary/'),
  importMockSources: data => http.post('/real-estate/mock-source-records/import-files/', data),
  deleteMockSources: () => http.delete('/real-estate/mock-source-records/delete-all/'),
  mockInquiryDatasets: () => http.get('/real-estate/mock-inquiries/datasets/'),
  mockInquiryRuns: () => http.get('/real-estate/mock-inquiries/runs/'),
  mockInquiries: (params = {}) => http.get('/real-estate/mock-inquiries/', { params }),
  mockInquirySummary: () => http.get('/real-estate/mock-inquiries/summary/'),
  startMockInquiryRun: data => http.post('/real-estate/mock-inquiries/start-run/', data),
  clearMockInquiries: () => http.delete('/real-estate/mock-inquiries/clear-all/'),
  importProperties: rows => http.post('/real-estate/properties/bulk-import/', { rows }),
  reviewPropertyImportRows: rows => http.post('/real-estate/properties/review-import-rows/', { rows }),
  exportProperties: (params = {}) => http.get('/real-estate/properties/export/', { params, responseType: 'blob' }),
  realEstateEmbeddingStatus: () => http.get('/real-estate/properties/embedding-status/'),
  backfillRealEstateEmbeddings: () => http.post('/real-estate/properties/backfill-embeddings/'),
  createAddress: data => http.post('/real-estate/property-addresses/', data),
  updateAddress: (id, data) => http.patch(`/real-estate/property-addresses/${id}/`, data),
  propertyDevelopments: (params = {}) => http.get('/real-estate/property-developments/', { params }),
  createPropertyDevelopment: data => http.post('/real-estate/property-developments/', data),
  updatePropertyDevelopment: (id, data) => http.patch(`/real-estate/property-developments/${id}/`, data),
  deactivatePropertyDevelopment: id => http.delete(`/real-estate/property-developments/${id}/`),
  createMedia: data => http.post('/real-estate/property-media/', data),
  deleteMedia: id => http.delete(`/real-estate/property-media/${id}/`),
  listings: (params = {}) => http.get('/real-estate/listings/', { params }),
  createListing: data => http.post('/real-estate/listings/', data),
  updateListing: (id, data) => http.patch(`/real-estate/listings/${id}/`, data),
  archiveListing: id => http.delete(`/real-estate/listings/${id}/`),
  opportunities: (params = {}) => http.get('/real-estate/opportunities/', { params }),
  searchOpportunities: (params = {}) => http.get('/real-estate/opportunities/search/', { params }),
  // The other side of an opportunity (sellers for a buyer, tenants for a leasing offer...).
  opportunityCounterparts: (id, params = {}) => http.get(`/real-estate/opportunities/${id}/counterparts/`, { params }),
  areaMap: (params = {}) => http.get('/real-estate/opportunities/area-map/', { params }),
  areaMapInquiries: (params = {}) => http.get('/real-estate/opportunities/area-map/inquiries/', { params }),
  placeAreas: (params = {}) => http.post('/real-estate/opportunities/area-map/place/', null, { params }),
  locationStatus: (params = {}) => http.get('/real-estate/opportunities/area-map/locate/', { params }),
  locateAreas: (scope, params = {}) => http.post('/real-estate/opportunities/area-map/locate/', { scope }, { params }),
  mergeAreas: (source, target, params = {}) => http.post('/real-estate/opportunities/area-map/merge/', { source, target }, { params }),
  createManualOpportunity: data => http.post('/real-estate/opportunities/manual/', data),
  getOpportunity: (id) => http.get(`/real-estate/opportunities/${id}/`),
  updateOpportunity: (id, data) => http.patch(`/real-estate/opportunities/${id}/`, data),
  locateOpportunity: id => http.post(`/real-estate/opportunities/${id}/locate/`),
  setOpportunityLocation: (id, data) => http.post(`/real-estate/opportunities/${id}/location/`, data),
  inquiryMedia: (params = {}) => http.get('/real-estate/inquiry-media/', { params }),
  createInquiryMedium: data => http.post('/real-estate/inquiry-media/', data),
  getCardFieldConfig: () => http.get('/real-estate/prompts/card-field-config/'),
  setCardFieldConfig: fields => http.put('/real-estate/prompts/card-field-config/', { fields }),
  getCardActionConfig: () => http.get('/real-estate/prompts/card-action-config/'),
  setCardActionConfig: (statuses, maxInline) => http.put('/real-estate/prompts/card-action-config/', { statuses, max_inline: maxInline }),
  updateOpportunityItem: (id, data) => http.patch(`/real-estate/opportunity-items/${id}/`, data),
  linkOpportunityItem: (id, propertyId) => http.post(`/real-estate/opportunity-items/${id}/link/`, { property_id: propertyId }),
  unlinkOpportunityItem: id => http.post(`/real-estate/opportunity-items/${id}/unlink/`),
  createPropertyFromOpportunityItem: id => http.post(`/real-estate/opportunity-items/${id}/create-property/`),
  candidates: (params = {}) => http.get('/real-estate/candidates/', { params }),
  updateCandidate: (id, data) => http.patch(`/real-estate/candidates/${id}/`, data),
  promoteCandidate: (id, data) => http.post(`/real-estate/candidates/${id}/promote/`, data),
  mergeCandidate: (id, listingId) => http.post(`/real-estate/candidates/${id}/merge/`, { listing_id: listingId }),
  rejectCandidate: id => http.post(`/real-estate/candidates/${id}/reject/`),
}

export const integrationsApi = {
  overview: () => http.get('/integrations/overview/'),
  saveGeographySource: data => http.put('/integrations/geography-source/', data),
  testGeographySource: () => http.post('/integrations/geography-source/test/'),
  syncGeography: country_code => http.post('/integrations/geography-source/sync/', { country_code }),
  locations: (params = {}) => http.get('/integrations/locations/', { params }),
  countries: (search = '') => http.get('/integrations/countries/', { params: search ? { search } : {} }),
  // POST avoids IIS/WebDAV intercepting PUT before the request reaches Django.
  saveGoogleMaps: data => http.post('/integrations/google-maps/', data),
  testGoogleMaps: () => http.post('/integrations/google-maps/test/'),
  propertyMapConfig: () => http.get('/integrations/google-maps/property-map-config/'),
  propertyAddressSuggestions: data => http.post('/integrations/google-maps/property-address-suggestions/', data),
  propertyPlaceDetails: data => http.post('/integrations/google-maps/property-place-details/', data),
  propertyReverseGeocode: data => http.post('/integrations/google-maps/property-reverse-geocode/', data),
  googleLocalitySuggestions: (localityId, data) => http.post(`/integrations/google-maps/localities/${localityId}/suggestions/`, data),
  resolveGoogleLocality: (localityId, data) => http.post(`/integrations/google-maps/localities/${localityId}/resolve/`, data),
}

export const taskQueueApi = {
  overview: () => http.get('/task-queue/overview/'),
  settings: () => http.get('/task-queue/settings/'),
  saveSettings: (data) => http.patch('/task-queue/settings/', data),
  tasks: (params = {}) => http.get('/task-queue/tasks/', { params }),
  task: (id) => http.get(`/task-queue/tasks/${id}/`),
  stopWorker: (workerId) => http.post(`/task-queue/workers/${encodeURIComponent(workerId)}/stop/`),
}

export const aiOperationsApi = {
  overview: () => http.get('/ai-operations/overview/'),
  records: (params = {}) => http.get('/ai-operations/records/', { params }),
}

export const accountsApi = {
  list: (params) => http.get('/accounts/', { params }),
  create: (data) => http.post('/accounts/', data),
  get: (id) => http.get(`/accounts/${id}/`),
  startSession: (id) => http.post(`/accounts/${id}/start-session/`),
  getQR: (id) => http.get(`/accounts/${id}/qr/`),
  disconnect: (id) => http.post(`/accounts/${id}/disconnect/`),
  softDisconnect: (id) => http.post(`/accounts/${id}/soft-disconnect/`),
  delete: (id, { force = false } = {}) => http.delete(`/accounts/${id}/`, { params: force ? { force: true } : undefined }),
  updateSettings: (id, data) => http.patch(`/accounts/${id}/update-settings/`, data),
  toggleAi: (id, enabled) => http.patch(`/accounts/${id}/toggle-ai/`, { ai_parsing_enabled: enabled }),
  preflightMessage: (id, destinationJid) => http.post(`/accounts/${id}/message-preflight/`, {
    destination_jid: destinationJid,
  }),
  sendMessage: (id, data) => http.post(`/accounts/${id}/messages/`, data, { timeout: 15000 }),
  getMessageCapacity: (id) => http.get(`/accounts/${id}/message-capacity/`),
  refreshMessageCapacity: (id) => http.post(`/accounts/${id}/message-capacity/refresh/`),
  export: (id) => http.get(`/accounts/${id}/export/`, { responseType: 'blob' }),
  storage: (id) => http.get(`/accounts/${id}/storage/`),
  deleteMessages: (id) => http.post(`/accounts/${id}/delete-messages/`),
  deleteMedia: (id) => http.post(`/accounts/${id}/delete-media/`),
  deleteAllMessages: () => http.post('/accounts/delete-all-messages/'),
  deleteAllMedia: () => http.post('/accounts/delete-all-media/'),
  backupMedia: (id) => http.get(`/accounts/${id}/backup-media/`, { responseType: 'blob' }),
  restoreMessages: (id, file) => {
    const fd = new FormData(); fd.append('file', file)
    return http.post(`/accounts/${id}/restore-messages/`, fd)
  },
  restoreMedia: (id, file) => {
    const fd = new FormData(); fd.append('file', file)
    return http.post(`/accounts/${id}/restore-media/`, fd)
  },
  setAutoDownload: (id, enabled) => http.post(`/accounts/${id}/set-auto-download/`, { enabled }),
  setAutoDownloadAll: (enabled) => http.post('/accounts/set-auto-download-all/', { enabled }),
  syncProgress: (id) => http.get(`/accounts/${id}/sync-progress/`),
}

export const outboundMessagesApi = {
  list: (params = {}) => http.get('/outbound-messages/', { params }),
  get: (id) => http.get(`/outbound-messages/${id}/`),
  cancel: (id) => http.post(`/outbound-messages/${id}/cancel/`),
  retry: (id) => http.post(`/outbound-messages/${id}/retry/`),
}

export const outboundAssetsApi = {
  upload: (file) => {
    const data = new FormData()
    data.append('file', file)
    return http.post('/outbound-assets/', data)
  },
}

export const chatsApi = {
  list: (params) => http.get('/chats/', { params }),
  resolveDirect: (account, contact) => http.post('/chats/resolve-direct/', { account, contact }),
  messages: (id, params = {}) => http.get(`/chats/${id}/messages/`, { params }),
  markRead: (id) => http.post(`/chats/${id}/mark-read/`),
  markAllRead: (accountId) => http.post('/chats/mark-all-read/', {}, { params: accountId ? { account: accountId } : {} }),
  info: (id) => http.get(`/chats/${id}/info/`),
  groupInfo: (id) => http.get(`/chats/${id}/group-info/`),
  setAiParsing: (id, value) => http.patch(`/chats/${id}/set-ai-parsing/`, { ai_parsing: value }),
}

export const activityApi = {
  list: (params) => http.get('/activity/', { params }),
  clearAll: (params) => http.post('/activity/clear-all/', {}, { params }),
}

export const messageLogsApi = {
  list:  (accountId, params) => http.get(`/accounts/${accountId}/message-logs/`, { params }),
  clear: (accountId)         => http.delete(`/accounts/${accountId}/message-logs/`),
}

export const contactsApi = {
  list:            (params)       => http.get('/contacts/', { params }),
  stats:           (params)       => http.get('/contacts/stats/', { params }),
  update:          (id, data)     => http.patch(`/contacts/${id}/`, data),
  setAiParsing:    (id, value)    => http.patch(`/contacts/${id}/set-ai-parsing/`, { ai_parsing: value }),
  confirmCategory: (id, category) => http.patch(`/contacts/${id}/confirm-category/`, { category }),
}

export const embeddingsApi = {
  status:   (params) => http.get('/intelligence/embedding-status/', { params }),
  backfill: (data)   => http.post('/intelligence/backfill/', data),
}

export const droppedApi = {
  list:     (params) => http.get('/dropped-messages/', { params }),
  clearAll: (params) => http.post('/dropped-messages/clear-all/', {}, { params }),
}

export const workerAlertsApi = {
  list:               (params) => http.get('/worker-alerts/', { params }),
  unacknowledgedCount: ()      => http.get('/worker-alerts/unacknowledged-count/'),
  acknowledge:        (id)     => http.post(`/worker-alerts/${id}/acknowledge/`),
  acknowledgeAll:     (params) => http.post('/worker-alerts/acknowledge-all/', {}, { params }),
}

export const baileysEventsApi = {
  list: (params) => http.get('/baileys-events/', { params }),
}

export const stuckReceiptsApi = {
  list:            (params) => http.get('/stuck-receipts/', { params }),
  unresolvedCount:  ()      => http.get('/stuck-receipts/unresolved-count/'),
  resolve:          (id)    => http.post(`/stuck-receipts/${id}/resolve/`),
}

export const unresolvedMessagesApi = {
  list:               (params) => http.get('/unresolved-messages/', { params }),
  counts:             (params) => http.get('/unresolved-messages/counts/', { params }),
  retryResolution:    (id)     => http.post(`/unresolved-messages/${id}/retry-resolution/`),
  resolveWithContact: (id, contactId) => http.post(`/unresolved-messages/${id}/resolve-with-contact/`, { contact_id: contactId }),
  createContactAndResolve: (id, data) => http.post(`/unresolved-messages/${id}/create-contact-and-resolve/`, data),
  dismiss:            (id, reason) => http.post(`/unresolved-messages/${id}/dismiss/`, { reason }),
}

export const messageTraceApi = {
  list:  (params) => http.get('/message-trace/list/', { params }),
  trace: (accountId, providerMessageId) => http.get('/message-trace/', {
    params: { account: accountId, provider_message_id: providerMessageId },
  }),
}

export const groupsApi = {
  list:         (params)    => http.get('/groups/', { params }),
  get:          (id)        => http.get(`/groups/${id}/`),
  stats:        (params)    => http.get('/groups/stats/', { params }),
  syncGroups:   (accountId) => http.post('/groups/sync/', { account: accountId }),
  setAiParsing: (id, value) => http.patch(`/groups/${id}/set-ai-parsing/`, { ai_parsing: value }),
}

// Saved, reusable campaign lists (kind 'contacts', 'groups' or 'products').
export const campaignListsApi = {
  list:          (params)     => http.get('/campaign-lists/', { params }),
  get:           (id)         => http.get(`/campaign-lists/${id}/`),
  create:        (data)       => http.post('/campaign-lists/', data),
  update:        (id, data)   => http.patch(`/campaign-lists/${id}/`, data),
  remove:        (id)         => http.delete(`/campaign-lists/${id}/`),
  candidates:    (id, params) => http.get(`/campaign-lists/${id}/candidates/`, { params }),
  addMembers:    (id, data)   => http.post(`/campaign-lists/${id}/add-members/`, data),
  removeMembers: (id, ids)    => http.post(`/campaign-lists/${id}/remove-members/`, { ids }),
}

export const tradingApi = {
  // Products
  listProducts:   (params)      => http.get('/products/', { params }),
  createProduct:  (data)        => http.post('/products/', data),
  updateProduct:  (id, data)    => http.patch(`/products/${id}/`, data),
  deleteProduct:  (id)          => http.delete(`/products/${id}/`),
  getProductStats:(params)      => http.get('/products/stats/', { params }),

  // Product aliases — each one gets its own embedding (see backend ProductAliasEmbedding),
  // so these are managed live/independently of the main product create/update.
  listProductAliases:  (productId)         => http.get(`/products/${productId}/aliases/`),
  addProductAlias:     (productId, alias)  => http.post(`/products/${productId}/aliases/`, { alias }),
  deleteProductAlias:  (productId, aliasId) => http.delete(`/products/${productId}/aliases/${aliasId}/`),
  searchInquiryMentions: (productId, params) => http.get(`/products/${productId}/search-inquiry-mentions/`, { params }),

  // Product attributes — hot-addable key/value pairs, independent of the main product
  // create/update, same live-CRUD pattern as aliases above.
  listProductAttributes:  (productId)                  => http.get(`/products/${productId}/attributes/`),
  addProductAttribute:    (productId, key, value)       => http.post(`/products/${productId}/attributes/`, { key, value }),
  updateProductAttribute: (productId, attributeId, patch) => http.patch(`/products/${productId}/attributes/${attributeId}/`, patch),
  deleteProductAttribute: (productId, attributeId)      => http.delete(`/products/${productId}/attributes/${attributeId}/`),

  // Bulk product helpers
  parseProductText:     (text)           => http.post('/products/parse-text/', { text }),
  bulkCreateProducts:   (products)       => http.post('/products/bulk-create/', { products }),
  parseInventory:       (cost_text, sale_text) => http.post('/products/parse-inventory/', { cost_text, sale_text }),
  bulkUpdateInventory:  (items)          => http.post('/products/bulk-update-inventory/', { items }),

  // AI-formatted price list (for the WhatsApp "Price List" button)
  getPriceList:         ()               => http.get('/products/price-list/'),
  regeneratePriceList:  ()               => http.post('/products/regenerate-price-list/'),

  // Product Price Update page — new, independent qty/cost + sale-price pipeline,
  // separate from parseInventory/bulkUpdateInventory above.
  parseQtyCost:    (text)  => http.post('/product-price-update/parse-qty-cost/', { text }),
  applyQtyCost:    (items) => http.post('/product-price-update/apply-qty-cost/', { items }),
  previewZeroQty:  (items) => http.post('/product-price-update/preview-zero-qty/', { items }),
  parseSalePrice:  (text)  => http.post('/product-price-update/parse-sale-price/', { text }),
  applySalePrice:  (items) => http.post('/product-price-update/apply-sale-price/', { items }),

  // Automated Price Updates (Sale Price tab) — watch rules + review queue
  listAutomationRules:   ()          => http.get('/automation-rules/'),
  createAutomationRule:  (data)      => http.post('/automation-rules/', data),
  updateAutomationRule:  (id, data)  => http.patch(`/automation-rules/${id}/`, data),
  deleteAutomationRule:  (id)        => http.delete(`/automation-rules/${id}/`),
  toggleAutomationRule:  (id)        => http.post(`/automation-rules/${id}/toggle/`),
  listInquiryForwardingRules: () => http.get('/inquiry-forwarding-rules/'),
  createInquiryForwardingRule: (data) => http.post('/inquiry-forwarding-rules/', data),
  updateInquiryForwardingRule: (id, data) => http.patch(`/inquiry-forwarding-rules/${id}/`, data),
  deleteInquiryForwardingRule: (id) => http.delete(`/inquiry-forwarding-rules/${id}/`),
  listPriceCaptures:     (params)    => http.get('/automated-price-captures/', { params }),
  captureSummary:        ()          => http.get('/automated-price-captures/summary/'),
  applyPriceCapture:     (id, items) => http.post(`/automated-price-captures/${id}/apply/`, items ? { items } : {}),
  ignorePriceCapture:    (id)        => http.post(`/automated-price-captures/${id}/ignore/`),

  // AI Prompts
  listPrompts:      ()            => http.get('/prompts/'),
  savePrompt:       (key, body, agent_config, kiwi_router) => http.patch(`/prompts/${key}/`, { body, agent_config, kiwi_router }),
  savePromptAgent:  (key, agent_config, kiwi_router) => http.patch(`/prompts/${key}/`, { agent_config, kiwi_router }),
  resetPrompt:      (key)         => http.delete(`/prompts/${key}/`),
  getActiveAgent:   ()            => http.get('/prompts/active-agent/'),
  listPromptAgentOptions: ()      => http.get('/prompts/agent-options/'),
  listPromptKiwiRouterOptions: () => http.get('/prompts/kiwi-router-options/'),
  saveAgentPricing: (data)        => http.patch('/prompts/active-agent/', data),
  listAgentLogs:    (params)      => http.get('/agent-logs/', { params }),
  listAiParsingLogs: (params)     => http.get('/ai-parsing-logs/', { params }),
  listAiParseV2Logs: (params)     => http.get('/ai-parse-v2-logs/', { params }),

  // Inquiries
  listInquiries:          (params)      => http.get('/inquiries/', { params }),
  listInquiryProducts:    (params)      => http.get('/inquiry-products/', { params }),
  listNonInventoryProducts: (params)    => http.get('/non-inventory-products/', { params }),
  searchInquiryProductEmbeddings: (params) => http.get('/inquiry-products/search-embeddings/', { params }),
  searchNonInventoryProductEmbeddings: (params) => http.get('/non-inventory-products/search-embeddings/', { params }),
  backfillInquiryProductEmbeddings: (data) => http.post('/inquiry-products/backfill-embeddings/', data || {}),
  backfillNonInventoryProductEmbeddings: (data) => http.post('/non-inventory-products/backfill-embeddings/', data || {}),
  getNonInventoryProductEmbeddingStatus: (params) => http.get('/non-inventory-products/embedding-status/', { params }),
  createInventoryProductFromNonInventory: (id, data) => http.post(`/non-inventory-products/${id}/create-inventory-product/`, data),
  getInquiry:             (id)          => http.get(`/inquiries/${id}/`),
  createManualInquiry:    (data)        => http.post('/inquiries/manual/', data),
  getInquiryProductLines:  (id)          => http.get(`/inquiries/${id}/product-lines/`),
  getInquiryMarketParties: (id, params)  => http.get(`/inquiries/${id}/market-parties/`, { params }),
  createProductFromInquiryLine: (id, index, data) => http.post(`/inquiries/${id}/product-lines/${index}/create-product/`, data),
  createInquiryProductFromLine: (id, index) => http.post(`/inquiries/${id}/product-lines/${index}/create-inquiry/`),
  trackNonInventoryFromInquiryLine: (id, index) => http.post(`/inquiries/${id}/product-lines/${index}/track-non-inventory/`),
  updateInquiry:          (id, data)    => http.patch(`/inquiries/${id}/`, data),
  getInquiryShares:       (id)          => http.get(`/inquiries/${id}/shares/`),
  getInquiryStatusHistory: (id)         => http.get(`/inquiries/${id}/status-history/`),
  setInquiryShares:       (id, recipientIds) => http.post(`/inquiries/${id}/shares/`, { recipient_ids: recipientIds }),
  sharedDirectChat:       (id, account) => http.post(`/inquiries/${id}/shared-direct-chat/`, { account }),
  getInquirySharing:      ()            => http.get('/inquiry-sharing/'),
  setInquirySharing:      (recipientIds) => http.put('/inquiry-sharing/recipients/', { recipient_ids: recipientIds }),
  getStats:               (params)      => http.get('/inquiries/stats/', { params }),
  getOpenFeed:            (params)      => http.get('/inquiries/open-feed/', { params }),
  getClassificationActivity: (params)  => http.get('/inquiries/classification-activity/', { params }),
  backfillClassify:       (data)        => http.post('/inquiries/backfill-classify/', data),
  retryInquiries:         (data)        => http.post('/inquiries/retry-inquiries/', data),
  correctMatch:           (id, data)    => http.post(`/inquiries/${id}/correct-match/`, data),
  verifyMatch:            (id, data)    => http.post(`/inquiries/${id}/verify-match/`, data),
  searchProductEmbeddings: (params)    => http.get('/products/search-embeddings/', { params }),
  searchV2Candidates:      (params)    => http.get('/products/search-v2-candidates/', { params }),
  getNextV2TrainingSample: (params)    => http.get('/v2-match-training/next/', { params }),
  submitV2TrainingSample:  (data)      => http.post('/v2-match-training/submit/', data),
  getV2TrainingStats:      ()          => http.get('/v2-match-training/stats/'),
  getEmbeddingStatus:      ()          => http.get('/products/embedding-status/'),
  backfillEmbeddings:      ()          => http.post('/products/backfill-embeddings/'),
  closeStaleInquiries:    (data)        => http.post('/inquiries/close-stale/', data),

  // Reports
  getReportSummary: (params) => http.get('/reports/summary/', { params }),
  getInventoryProductMentions: (params) => http.get('/reports/inventory-product-mentions/', { params }),
  getSellingOffersReport: (params) => http.get('/reports/selling-offers/', { params }),

  // Trading settings (hot-settable plain UI values, not AI prompts)
  getWtsReplySettings: () => http.get('/trading-settings/wts-reply/'),
  setWtsReplySettings: (data) => http.put('/trading-settings/wts-reply/', data),
  getCampaignCurrencySettings: () => http.get('/trading-settings/campaign-currency/'),
  setCampaignCurrencySettings: (data) => http.put('/trading-settings/campaign-currency/', data),
  getColorEmojiSettings: () => http.get('/trading-settings/color-emoji/'),
  setColorEmojiSettings: (emoji) => http.put('/trading-settings/color-emoji/', { emoji }),
  getCardAnimationSettings: () => http.get('/trading-settings/card-animation/'),
  setCardAnimationSettings: (data) => http.put('/trading-settings/card-animation/', data),
  getInquiryProductSaveSettings: () => http.get('/trading-settings/inquiry-products/'),
  setInquiryProductSaveSettings: (data) => http.put('/trading-settings/inquiry-products/', data),
  getV2MatchingSettings: () => http.get('/trading-settings/v2-matching/'),
  setV2MatchingSettings: (data) => http.put('/trading-settings/v2-matching/', data),
  getV2MatchingThresholds: () => http.get('/trading-settings/v2-matching/'),
  setV2MatchingThresholds: (data) => http.put('/trading-settings/v2-matching/', data),

  // Buying Inquiries (manual RFQ-to-suppliers workflow)
  listBuyingInquiries:  (params)     => http.get('/buying-inquiries/', { params }),
  createBuyingInquiry:  (data)       => http.post('/buying-inquiries/', data),
  updateBuyingInquiry:  (id, data)   => http.patch(`/buying-inquiries/${id}/`, data),
  deleteBuyingInquiry:  (id)         => http.delete(`/buying-inquiries/${id}/`),
  duplicateBuyingInquiry: (id)       => http.post(`/buying-inquiries/${id}/duplicate/`),
  closeBuyingInquiry:   (id)         => http.post(`/buying-inquiries/${id}/close/`),
  addBuyingInquiryProduct: (id, product_id) => http.post(`/buying-inquiries/${id}/add-product/`, { product_id }),
  removeBuyingInquiryProduct: (id, product_id) => http.post(`/buying-inquiries/${id}/remove-product/`, { product_id }),
  autoAddBuyingInquirySuppliers: (id, product_id) => http.post(`/buying-inquiries/${id}/auto-add-suppliers/`, { product_id }),
  autoAddAllBuyingInquirySuppliers: (id) => http.post(`/buying-inquiries/${id}/auto-add-all-suppliers/`),
  autoAddAllBuyingInquirySuppliersEmbedding: (id) => http.post(`/buying-inquiries/${id}/auto-add-all-suppliers-embedding/`),
  addAllTaggedBuyingInquirySuppliers: (id) => http.post(`/buying-inquiries/${id}/add-all-tagged-suppliers/`),
  addAllTaggedBuyingInquirySuppliersStrict: (id) => http.post(`/buying-inquiries/${id}/add-all-tagged-suppliers-strict/`),
  addAllPreviouslyContactedBuyingInquirySuppliers: (id) => http.post(`/buying-inquiries/${id}/add-all-previously-contacted-suppliers/`),
  removeAllBuyingInquirySuppliers: (id) => http.post(`/buying-inquiries/${id}/remove-all-suppliers/`),
  addSupplierToInquiry: (id, supplier_id) => http.post(`/buying-inquiries/${id}/add-supplier/`, { supplier_id }),
  removeBuyingInquirySupplier: (id, supplier_id) => http.post(`/buying-inquiries/${id}/remove-supplier/`, { supplier_id }),
  markBuyingInquirySupplierSent: (id, supplier_id) => http.post(`/buying-inquiries/${id}/mark-sent/`, { supplier_id }),
  markBuyingInquirySupplierChatLensClick: (id, supplier_id) => http.post(`/buying-inquiries/${id}/mark-supplier-chatlens-click/`, { supplier_id }),
  addBuyingInquiryGroup: (id, group_id) => http.post(`/buying-inquiries/${id}/add-group/`, { group_id }),
  addBuyingInquiryList: (id, list_id) => http.post(`/buying-inquiries/${id}/add-list/`, { list_id }),
  addBuyingInquiryProductList: (id, list_id, { replace = false } = {}) => http.post(`/buying-inquiries/${id}/add-product-list/`, { list_id, replace }),
  removeAllBuyingInquiryProducts: (id) => http.post(`/buying-inquiries/${id}/remove-all-products/`),
  removeBuyingInquiryGroup: (id, recipient_id) => http.post(`/buying-inquiries/${id}/remove-group/`, { recipient_id }),
  markBuyingInquiryGroupChatLensClick: (id, recipient_id) => http.post(`/buying-inquiries/${id}/mark-group-chatlens-click/`, { recipient_id }),

  // Selling Offers (manual offer-to-customers workflow)
  listSellingOffers:       (params) => http.get('/selling-offers/', { params }),
  createSellingOffer:      (data)   => http.post('/selling-offers/', data),
  createFullPriceListSellingOffer: (data) => http.post('/selling-offers/create-full-price-list/', data),
  updateSellingOffer:      (id, data) => http.patch(`/selling-offers/${id}/`, data),
  closeSellingOffer:       (id)     => http.post(`/selling-offers/${id}/close/`),
  duplicateSellingOffer:   (id)     => http.post(`/selling-offers/${id}/duplicate/`),
  addSellingOfferProduct:  (id, product_id) => http.post(`/selling-offers/${id}/add-product/`, { product_id }),
  removeSellingOfferProduct: (id, product_id) => http.post(`/selling-offers/${id}/remove-product/`, { product_id }),
  autoAddSellingOfferCustomers: (id, product_id) => http.post(`/selling-offers/${id}/auto-add-customers/`, { product_id }),
  autoAddAllSellingOfferCustomers: (id) => http.post(`/selling-offers/${id}/auto-add-all-customers/`),
  autoAddAllSellingOfferCustomersEmbedding: (id) => http.post(`/selling-offers/${id}/auto-add-all-customers-embedding/`),
  addAllTaggedSellingOfferCustomers: (id) => http.post(`/selling-offers/${id}/add-all-tagged-customers/`),
  addAllTaggedSellingOfferCustomersStrict: (id) => http.post(`/selling-offers/${id}/add-all-tagged-customers-strict/`),
  addAllPreviouslyContactedSellingOfferCustomers: (id) => http.post(`/selling-offers/${id}/add-all-previously-contacted-customers/`),
  removeAllSellingOfferCustomers: (id) => http.post(`/selling-offers/${id}/remove-all-customers/`),
  addSellingOfferCustomer: (id, contact_id) => http.post(`/selling-offers/${id}/add-customer/`, { contact_id }),
  removeSellingOfferCustomer: (id, customer_id) => http.post(`/selling-offers/${id}/remove-customer/`, { customer_id }),
  markSellingOfferCustomerSent: (id, customer_id) => http.post(`/selling-offers/${id}/mark-sent/`, { customer_id }),
  markSellingOfferCustomerChatLensClick: (id, customer_id) => http.post(`/selling-offers/${id}/mark-customer-chatlens-click/`, { customer_id }),
  addSellingOfferGroup: (id, group_id) => http.post(`/selling-offers/${id}/add-group/`, { group_id }),
  addSellingOfferList: (id, list_id) => http.post(`/selling-offers/${id}/add-list/`, { list_id }),
  addSellingOfferProductList: (id, list_id, { replace = false } = {}) => http.post(`/selling-offers/${id}/add-product-list/`, { list_id, replace }),
  removeAllSellingOfferProducts: (id) => http.post(`/selling-offers/${id}/remove-all-products/`),
  removeSellingOfferGroup: (id, recipient_id) => http.post(`/selling-offers/${id}/remove-group/`, { recipient_id }),
  markSellingOfferGroupChatLensClick: (id, recipient_id) => http.post(`/selling-offers/${id}/mark-group-chatlens-click/`, { recipient_id }),

  askSupplierQuote:     (id)         => http.post(`/supplier-quotes/${id}/ask/`),
  updateSupplierQuote:  (id, data)   => http.patch(`/supplier-quotes/${id}/`, data),
  deleteSupplierQuote:  (id)         => http.delete(`/supplier-quotes/${id}/`),
}

export const aiProvidersApi = {
  list:        ()              => http.get('/ai-providers/'),
  get:         (id)            => http.get(`/ai-providers/${id}/`),
  create:      (data)          => http.post('/ai-providers/', data),
  update:      (id, data)      => http.patch(`/ai-providers/${id}/`, data),
  delete:      (id)            => http.delete(`/ai-providers/${id}/`),
  activate:    (id)            => http.post(`/ai-providers/${id}/activate/`),
  deactivate:  (id)            => http.post(`/ai-providers/${id}/deactivate/`),
  test:        (id)            => http.post(`/ai-providers/${id}/test/`),
  loadContext: (id)            => http.post(`/ai-providers/${id}/load-context/`, {}, { timeout: 125000 }),
  meta:        ()              => http.get('/ai-providers/meta/'),
  fetchModels: (data)          => http.post('/ai-providers/fetch-models/', data),
  lookupModel: (data)          => http.post('/ai-providers/lookup-model/', data),
  fetchMetadata: (id)          => http.post(`/ai-providers/${id}/fetch-metadata/`),
  agentTarget: ()              => http.get('/ai-providers/agent-target/'),
  setAgentTarget: (data)       => http.patch('/ai-providers/agent-target/', data),
}

export const timeoutSettingsApi = {
  get: () => http.get('/timeout-settings/'),
  save: data => http.patch('/timeout-settings/', data),
}

export const apiConsumerApi = {
  list:   ()     => http.get('/apiconsumer/keys/'),
  create: (data) => http.post('/apiconsumer/keys/', data),
  revoke: (id)   => http.post(`/apiconsumer/keys/${id}/revoke/`),
}

export const telegramInboxApi = {
  chats: (params = {}) => http.get('/telegram-inbox/chats/', { params }),
  messages: (chatId, params = {}) => http.get(`/telegram-inbox/chats/${chatId}/messages/`, { params }),
  markRead: (chatId) => http.post(`/telegram-inbox/chats/${chatId}/mark-read/`),
  send: (chatId, text) => http.post(`/telegram-inbox/chats/${chatId}/send/`, { text }),
  retry: (messageId) => http.post(`/telegram-inbox/messages/${messageId}/retry/`),
}

export const telegramAccountsApi = {
  options: () => http.get('/telegram-accounts/options/'),
  list: () => http.get('/telegram-accounts/'),
  get: (id) => http.get(`/telegram-accounts/${id}/`),
  connectBot: (data) => http.post('/telegram-accounts/', { connection_type: 'bot', ...data }, { timeout: 30000 }),
  startLogin: (data) => http.post('/telegram-accounts/', { connection_type: 'user', ...data }, { timeout: 30000 }),
  submitCode: (id, code) => http.post(`/telegram-accounts/${id}/code/`, { code }, { timeout: 30000 }),
  resendCode: (id) => http.post(`/telegram-accounts/${id}/resend-code/`, {}, { timeout: 30000 }),
  submitPassword: (id, password) => http.post(`/telegram-accounts/${id}/password/`, { password }, { timeout: 30000 }),
  test: (id) => http.post(`/telegram-accounts/${id}/test/`, {}, { timeout: 30000 }),
  update: (id, data) => http.patch(`/telegram-accounts/${id}/`, data),
  remove: (id) => http.delete(`/telegram-accounts/${id}/`, { timeout: 30000 }),
}

export const emailInboxApi = {
  threads: (params = {}) => http.get('/email-inbox/threads/', { params }),
  messages: (threadId, params = {}) => http.get(`/email-inbox/threads/${threadId}/messages/`, { params }),
  markRead: (threadId) => http.post(`/email-inbox/threads/${threadId}/mark-read/`),
  reply: (threadId, data) => http.post(`/email-inbox/threads/${threadId}/reply/`, data),
  retry: (messageId) => http.post(`/email-inbox/messages/${messageId}/retry/`),
}

export const emailAccountsApi = {
  options: () => http.get('/email-accounts/options/'),
  list: () => http.get('/email-accounts/'),
  connectImap: (data) => http.post('/email-accounts/', data, { timeout: 60000 }),
  startOAuth: (provider, name) => http.post('/email-accounts/oauth/start/', { provider, name }),
  test: (id) => http.post(`/email-accounts/${id}/test/`, {}, { timeout: 60000 }),
  update: (id, data) => http.patch(`/email-accounts/${id}/`, data),
  remove: (id) => http.delete(`/email-accounts/${id}/`, { timeout: 30000 }),
}

export const kiwiRoutersApi = {
  list: () => http.get('/kiwi-routers/'),
  create: (data) => http.post('/kiwi-routers/', data),
  update: (id, data) => http.put(`/kiwi-routers/${id}/`, data),
  delete: (id) => http.delete(`/kiwi-routers/${id}/`),
  decisions: (id) => http.get(`/kiwi-routers/${id}/decisions/`),
}

export const tenantAdminApi = {
  listCompanies: () => http.get('/admin/companies/'),
  updateCompany: (id, data) => http.patch(`/admin/companies/${id}/`, data),
  deleteCompany: (id, data) => http.delete(`/admin/companies/${id}/`, { data }),
  enrollCompany: (data) => http.post('/admin/companies/enroll/', data),
  listUsers: (params) => http.get('/admin/users/', { params }),
  createUser: (data) => http.post('/admin/users/', data),
  updateUser: (id, data) => http.patch(`/admin/users/${id}/`, data),
  removeUser: (id) => http.delete(`/admin/users/${id}/`),
}

export const tradingReviewApi = {
  batchNext: (after = 0) => http.get('/trading-ai-review/batch-next/', { params: { after } }),
  reviewNext: (origin, after = 0, sample = 'all') => http.get('/trading-ai-review/review-next/', { params: { origin, after, sample } }),
  correct: (data) => http.post('/trading-ai-review/correct/', data),
  next: (pool, after = 0) => http.get('/trading-ai-review/next/', { params: { pool, after } }),
  submit: (data) => http.post('/trading-ai-review/submit/', data),
}
