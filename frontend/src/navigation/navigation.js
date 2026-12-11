export const primaryNavigation = [
  {
    id: 'conversations', label: 'Inbox', to: '/conversations',
    routes: ['conversations', 'inbox-telegram', 'inbox-telegram-accounts', 'inbox-email', 'inbox-email-accounts'],
    children: [
      { label: 'WhatsApp', to: '/conversations', route: 'conversations' },
      { label: 'Telegram', to: '/inbox/telegram', route: 'inbox-telegram', permission: 'conversations.chats.view' },
      { label: 'Email', to: '/inbox/email', route: 'inbox-email', permission: 'conversations.chats.view' },
    ],
  },
  {
    id: 'trading', label: 'Trading', to: '/trading', industries: ['trading'],
    routes: ['trading', 'manual-inquiry', 'products', 'inquiry-products', 'non-inventory-products', 'v2-candidate-search', 'product-price-update'],
    children: [
      { label: 'Dashboard', to: '/trading', route: 'trading' },
      { label: 'Create Inquiry', to: '/inquiries/manual', route: 'manual-inquiry', permission: 'trading.inquiries.update' },
      { label: 'Products', to: '/products', route: 'products', permission: 'trading.products.view' },
      { label: 'Inquiry Products', to: '/inquiry-products', route: 'inquiry-products' },
      { label: 'Non-Inventory', to: '/non-inventory-products', route: 'non-inventory-products', permission: 'trading.products.view' },
      { label: 'Candidate Search', to: '/v2-candidate-search', route: 'v2-candidate-search' },
      { label: 'Price Updates', to: '/product-price-update', route: 'product-price-update', permission: 'trading.products.view' },
    ],
  },
  {
    id: 'real-estate', label: 'Real Estate', to: '/real-estate', industries: ['real_estate'],
    routes: ['real-estate-board', 'real-estate-search', 'real-estate-area-map', 'real-estate-properties', 'real-estate-property-create', 'real-estate-listings', 'real-estate-candidates'],
    children: [
      { label: 'Opportunity Board', to: '/real-estate', route: 'real-estate-board' },
      { label: 'Opportunity Search', to: '/real-estate/search', route: 'real-estate-search' },
      { label: 'Area Map', to: '/real-estate/area-map', route: 'real-estate-area-map' },
      { label: 'Properties', to: '/real-estate/properties', route: 'real-estate-properties' },
    ],
  },
  {
    id: 'automation', label: 'Automation', to: '/automation', industries: ['trading'],
    routes: ['price-automation'],
    children: [
      { label: 'Price Automation', to: '/automation', route: 'price-automation' },
    ],
  },
  {
    id: 'clientpulse', label: 'ClientPulse', to: '/clientpulse', permission: 'clientpulse.clients.view',
    routes: ['clientpulse', 'clientpulse-profile', 'clientpulse-reminders'],
    children: [
      { label: 'Customers', to: '/clientpulse', route: 'clientpulse', permission: 'clientpulse.clients.view' },
      { label: 'Reminders', to: '/clientpulse-reminders', route: 'clientpulse-reminders', permission: 'clientpulse.reminders.view' },
    ],
  },
  {
    id: 'campaigns', label: 'Campaigns', to: '/buying-inquiries', industries: ['trading'],
    routes: ['buying-inquiries', 'selling-offers', 'group-buying-inquiries', 'group-selling-offers', 'campaign-lists', 'campaign-settings'],
    children: [
      { label: 'Direct Buying', to: '/buying-inquiries', route: 'buying-inquiries' },
      { label: 'Direct Selling', to: '/selling-offers', route: 'selling-offers' },
      { label: 'Group Buying', to: '/group-buying-inquiries', route: 'group-buying-inquiries' },
      { label: 'Group Selling', to: '/group-selling-offers', route: 'group-selling-offers' },
      { label: 'Saved Lists', to: '/campaign-lists', route: 'campaign-lists', permission: 'campaigns.campaigns.view' },
      { label: 'Settings', to: '/campaign-settings', route: 'campaign-settings', permission: 'campaigns.campaigns.view' },
    ],
  },
  {
    id: 'reports', label: 'Reports', to: '/trading-analytics', industries: ['trading'],
    routes: ['trading-analytics', 'report-summary', 'inventory-product-mentions', 'selling-offers-report'],
    children: [
      { label: 'Analytics', to: '/trading-analytics', route: 'trading-analytics' },
      { label: 'Summary', to: '/report-summary', route: 'report-summary' },
      { label: 'Product Mentions', to: '/inventory-product-mentions', route: 'inventory-product-mentions' },
      { label: 'Selling Offers', to: '/selling-offers-report', route: 'selling-offers-report' },
    ],
  },
]

export const moreNavigation = [
  { label: 'Contacts', to: '/contacts', route: 'contacts' },
  { label: 'Groups', to: '/groups', route: 'groups' },
]

// Settings are company administration, shown with settings.company.view. Items marked
// personal are about the user's own work (their WhatsApp sessions, their inquiry sharing)
// and show whenever the user has that item's own permission.
export const settingsNavigation = [
  { label: 'Sessions', to: '/', route: 'sessions', permission: 'conversations.accounts.view', personal: true },
  { label: 'Storage', to: '/storage', route: 'storage' },
  { label: 'Integrations', to: '/integrations', route: 'integrations', permission: 'integrations.connections.view' },
  { label: 'API Consumer', to: '/api-consumer-settings', route: 'api-consumer-settings', permission: 'settings.company.manage' },
  { label: 'AI Providers', to: '/ai-providers', route: 'ai-providers', permission: 'settings.company.manage' },
  { label: 'KiwiRouter', to: '/kiwi-router', route: 'kiwi-router' },
  { label: 'AI Instructions', to: '/ai-instructions', route: 'ai-instructions', industries: ['trading', 'real_estate'], permission: 'settings.company.manage' },
  { label: 'V2 Settings', to: '/v2-settings', route: 'v2-settings', industries: ['trading'] },
  { label: 'Trading AI Review', to: '/trading-ai-review', route: 'trading-ai-review', industries: ['trading'], permission: 'trading.matches.manage' },
  { label: 'V2 Match Training', to: '/v2-match-training', route: 'v2-match-training', industries: ['trading'] },
  { label: 'Inquiry Forwarding', to: '/inquiry-forwarding', route: 'inquiry-forwarding', industries: ['trading'] },
  { label: 'Inquiry Sharing', to: '/inquiry-sharing', route: 'inquiry-sharing', industries: ['trading'], permission: 'trading.board.view', personal: true },
  { label: 'Task & Queues', to: '/task-queues', route: 'task-queues' },
  { label: 'Timeout Settings', to: '/timeout-settings', route: 'timeout-settings', permission: 'settings.company.manage' },
  { label: 'ClientPulse', to: '/clientpulse-settings', route: 'clientpulse-settings', permission: 'settings.company.view' },
  { label: 'Real Estate Mock Data', to: '/real-estate/mock-data', route: 'real-estate-mock-data', permission: 'real_estate.properties.manage', industries: ['real_estate'] },
  { label: 'Real Estate Mock Inquiries', to: '/real-estate/mock-inquiries', route: 'real-estate-mock-inquiries', permission: 'real_estate.properties.manage', industries: ['real_estate'] },
  { label: 'Users', to: '/company-users', route: 'company-users', permission: 'users.memberships.view' },
  { label: 'Roles & Permissions', to: '/company-roles', route: 'company-roles', permission: 'users.roles.view' },
  { label: 'Tenant Admin', to: '/tenant-admin', route: 'tenant-admin', tenantAdmin: true },
]

export const logsNavigation = [
  { label: 'AI Operations', to: '/ai-operations', route: 'ai-operations', permission: 'settings.company.manage' },
  { label: 'Activity', to: '/activity', route: 'activity' },
  { label: 'Message Logs', to: '/message-logs', route: 'message-logs' },
  { label: 'Dropped', to: '/dropped-messages', route: 'dropped-messages' },
  { label: 'Baileys Events', to: '/baileys-events', route: 'baileys-events' },
  { label: 'Message Trace', to: '/message-trace', route: 'message-trace' },
  { label: 'Worker Alerts', to: '/worker-alerts', route: 'worker-alerts', badge: 'worker' },
  { label: 'Stuck Receipts', to: '/stuck-receipts', route: 'stuck-receipts', badge: 'receipts' },
  { label: 'Unresolved Messages', to: '/unresolved-messages', route: 'unresolved-messages', badge: 'messages' },
  { label: 'AI Parsing', to: '/ai-parsing-log', route: 'ai-parsing-log', industries: ['trading'], permission: 'settings.company.view' },
  { label: 'AI Parse V2', to: '/ai-parse-v2-log', route: 'ai-parse-v2-log', industries: ['trading'], permission: 'settings.company.view' },
  { label: 'Task Operations', to: '/task-operations', route: 'task-operations' },
]

export function navigationItemVisible(item, context) {
  if (item.permission && !context.hasPermission(item.permission)) return false
  if (item.tenantAdmin && !context.canManageTenants) return false
  if (item.industries && !item.industries.includes(context.industry)) return false
  return true
}

export function visibleSettingsNavigation(context) {
  return settingsNavigation.filter(item => (
    (item.personal || context.hasPermission('settings.company.view')) && navigationItemVisible(item, context)
  ))
}

export function industryHomePath(industry) {
  return industry === 'real_estate' ? '/real-estate' : '/'
}
