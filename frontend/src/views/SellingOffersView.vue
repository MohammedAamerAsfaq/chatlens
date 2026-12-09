<template>
  <div class="selling-offers-view">
    <div class="page-head">
      <div>
        <p class="eyebrow">Customer offers</p>
        <h1>Selling Offers</h1>
        <p class="subtitle">
          Create selling inquiries, select inventory products, build a customer list, and send offers manually through WhatsApp.
        </p>
      </div>
      <button class="primary-btn" @click="resetDraft">+ New Selling Inquiry</button>
    </div>

    <div v-if="error" class="error-box">{{ error }}</div>
    <div v-if="colorEmojiError" class="error-box">Offers will go out without Color emoji: {{ colorEmojiError }}</div>

    <div class="layout-grid">
      <section class="panel compose-panel">
        <div class="panel-head">
          <div>
            <h2>Create Selling Inquiry</h2>
            <p>Save an offer first, then use the offer row to auto-add customers from WTB inquiry products.</p>
          </div>
          <span class="status-chip open">Draft</span>
        </div>

        <div class="form-grid">
          <label>
            <span>Inquiry name</span>
            <input v-model="draft.name" placeholder="Example: iPhone 17 Pro Max UAE stock offer" />
          </label>
          <label>
            <span>Status</span>
            <select v-model="draft.status">
              <option value="open">Inquiry Open</option>
              <option value="closed">Inquiry Closed</option>
            </select>
          </label>
        </div>

        <CampaignModeSelector
          v-model="draft.message_mode"
          formatted-description="Build the customer message from selected inventory products."
          direct-description="Write one message for every selected customer."
        />

        <div v-if="draft.message_mode === 'formatted'" class="section-block">
          <div class="section-title-row">
            <div>
              <h3>Products to Offer</h3>
              <p>Multiple inventory products can be added to one selling inquiry.</p>
            </div>
          </div>

          <div class="product-picker">
            <input v-model="productSearch" placeholder="Search inventory product..." @keydown.enter.prevent="searchProducts" />
            <button class="ghost-btn" :disabled="searchingProducts" @click="searchProducts">
              {{ searchingProducts ? 'Searching...' : 'Search' }}
            </button>
          </div>

          <div v-if="productOptions.length" class="option-list">
            <button v-for="product in productOptions" :key="product.id" class="option-row" @click="addDraftProduct(product)">
              <strong>{{ productLabel(product) }}</strong>
              <span>{{ product.qty }} in stock - {{ money(product.sale_price, product.currency) }}</span>
            </button>
          </div>

          <div class="product-list">
            <div v-for="product in draft.products" :key="product.id" class="product-row">
              <div>
                <strong>{{ productLabel(product) }}</strong>
                <span>{{ product.qty }} in stock - {{ money(product.sale_price, product.currency) }}</span>
              </div>
              <button class="link-btn danger" @click="removeDraftProduct(product.id)">Remove</button>
            </div>
            <div v-if="draft.products.length === 0" class="empty-note">No products selected.</div>
          </div>
        </div>

        <div v-if="draft.message_mode === 'formatted'" class="section-block">
          <div class="section-title-row">
            <div>
              <h3>Offer Message Format</h3>
              <p>Stored on this selling offer. Central reusable templates can be added later.</p>
            </div>
          </div>
          <div class="template-grid">
            <label>
              <span>Header</span>
              <textarea v-model="draft.header_template" rows="2" />
            </label>
            <label>
              <span>Product line</span>
              <textarea v-model="draft.product_line_template" rows="2" />
            </label>
            <label>
              <span>Footer</span>
              <textarea v-model="draft.footer_template" rows="2" />
            </label>
          </div>
          <div class="format-options">
            <label class="checkbox-label">
              <input v-model="draft.send_flag" type="checkbox" />
              <span>Add region flag</span>
            </label>
            <label>
              <span>Flag position</span>
              <select v-model="draft.flag_position" :disabled="!draft.send_flag">
                <option value="prefix">Before product line</option>
                <option value="suffix">After product line</option>
              </select>
            </label>
            <label class="checkbox-label">
              <input v-model="draft.send_color" type="checkbox" />
              <span>Add color icon</span>
            </label>
            <label>
              <span>Color position</span>
              <select v-model="draft.color_position" :disabled="!draft.send_color">
                <option value="prefix">Before product line</option>
                <option value="suffix">After product line</option>
              </select>
            </label>
          </div>
        </div>

        <div v-else class="section-block direct-message-block">
          <label>
            <span>Direct message</span>
            <textarea v-model="draft.direct_message" rows="7" placeholder="Write the message to send to selected customers..." />
          </label>
        </div>

        <div class="form-actions">
          <button class="ghost-btn" :disabled="savingOffer || savingFullPriceList" @click="resetDraft">Reset</button>
          <button class="ghost-btn emphasis" :disabled="savingOffer || savingFullPriceList" @click="createFullPriceListOffer">
            {{ savingFullPriceList ? 'Creating full list...' : 'Create From Current Price List' }}
          </button>
          <button class="primary-btn" :disabled="savingOffer || savingFullPriceList || (draft.message_mode === 'direct' && !draft.direct_message.trim())" @click="createOffer">
            {{ savingOffer ? 'Creating...' : 'Create Selling Inquiry' }}
          </button>
        </div>
      </section>

      <aside class="panel preview-panel">
        <CampaignMessagePreview
          title="Offer Preview"
          description="Message users will send manually through WhatsApp."
          :message="draftPreview"
          note="WhatsApp sending stays manual. The system opens WhatsApp with pre-filled text and records button presses."
        />
      </aside>
    </div>

    <section class="panel list-panel">
      <div class="panel-head">
        <div>
          <h2>Existing Selling Inquiries</h2>
          <p>Each row shows status and customer notification progress.</p>
        </div>
        <button class="ghost-btn" :disabled="loadingOffers" @click="loadOffers">
          {{ loadingOffers ? 'Refreshing...' : 'Refresh' }}
        </button>
      </div>

      <div class="list-tools">
        <input
          v-model="offerSearch"
          placeholder="Search selling inquiries, products, customers..."
          @keydown.enter.prevent="applyOfferSearch"
        />
        <button class="ghost-btn" @click="applyOfferSearch">Search</button>
        <button class="ghost-btn" :disabled="!offerSearch" @click="clearOfferSearch">Clear</button>
        <select v-model.number="offerPageSize" @change="changeOfferPageSize">
          <option :value="10">10</option>
          <option :value="25">25</option>
          <option :value="50">50</option>
          <option :value="100">100</option>
        </select>
      </div>

      <div class="list-meta">
        <span>{{ offerRangeText }}</span>
        <div class="pager">
          <button class="ghost-btn" :disabled="offerPage <= 1 || loadingOffers" @click="goOfferPage(offerPage - 1)">Previous</button>
          <span>Page {{ offerPage }} of {{ offerTotalPages }}</span>
          <button class="ghost-btn" :disabled="offerPage >= offerTotalPages || loadingOffers" @click="goOfferPage(offerPage + 1)">Next</button>
        </div>
      </div>

      <div class="offer-list">
        <div v-if="loadingOffers" class="empty-note">Loading selling offers...</div>
        <div v-else-if="offers.length === 0" class="empty-note">No selling offers created yet.</div>
        <div v-for="(offer, index) in offers" :key="offer.id" class="offer-card">
          <button class="offer-summary" @click="toggleOffer(offer.id)">
            <div class="offer-title-row">
              <span class="row-index"><span>{{ offerRowNumber(index) }}</span></span>
              <div>
                <strong>{{ offer.name }}</strong>
                <span>{{ offer.message_mode === 'direct' ? `Direct message${offer.products.length ? ` + ${offer.products.length} products` : ''}` : `${offer.products.length} products` }} - {{ offer.customer_count }} customers</span>
              </div>
            </div>
            <div class="offer-right">
              <span class="progress-pill">{{ offer.notified_count }}/{{ offer.customer_count }} notified</span>
              <span :class="['status-chip', offer.status]">{{ offer.status === 'open' ? 'Open' : 'Closed' }}</span>
              <span v-if="editingOfferId === offer.id" class="edit-pill">Editing</span>
              <span
                :class="['caret-btn', expandedOffers.has(offer.id) ? 'is-open' : '']"
                :aria-label="expandedOffers.has(offer.id) ? 'Collapse inquiry' : 'Expand inquiry'"
              >
                <FontAwesomeIcon :icon="expandedOffers.has(offer.id) ? faChevronDown : faChevronRight" />
              </span>
            </div>
          </button>

          <div v-if="expandedOffers.has(offer.id)" class="offer-detail">
            <div class="edit-toolbar">
              <template v-if="editingOfferId !== offer.id">
                <button class="ghost-btn" @click="startEditOffer(offer)">Edit Inquiry</button>
                <button class="ghost-btn" :disabled="busyAction === `duplicate-${offer.id}`" @click="duplicateOffer(offer)">
                  {{ busyAction === `duplicate-${offer.id}` ? 'Duplicating...' : 'Duplicate' }}
                </button>
              </template>
              <template v-else>
                <button class="primary-btn" :disabled="busyAction === `save-${offer.id}` || (editDraft.message_mode === 'direct' && !editDraft.direct_message.trim())" @click="saveEditOffer(offer)">
                  {{ busyAction === `save-${offer.id}` ? 'Saving...' : 'Save Changes' }}
                </button>
                <button class="ghost-btn" @click="cancelEditOffer">Cancel</button>
              </template>
            </div>

            <div v-if="editingOfferId === offer.id" class="edit-panel">
              <div class="form-grid">
                <label>
                  <span>Inquiry name</span>
                  <input v-model="editDraft.name" />
                </label>
                <label>
                  <span>Status</span>
                  <select v-model="editDraft.status">
                    <option value="open">Inquiry Open</option>
                    <option value="closed">Inquiry Closed</option>
                  </select>
                </label>
              </div>
              <CampaignModeSelector v-model="editDraft.message_mode" formatted-description="Use products and templates." direct-description="Use one customer message." />
              <div v-if="editDraft.message_mode === 'formatted'" class="template-grid edit-template-grid">
                <label>
                  <span>Header</span>
                  <textarea v-model="editDraft.header_template" rows="2" />
                </label>
                <label>
                  <span>Product line</span>
                  <textarea v-model="editDraft.product_line_template" rows="2" />
                </label>
                <label>
                  <span>Footer</span>
                  <textarea v-model="editDraft.footer_template" rows="2" />
                </label>
              </div>
              <div v-if="editDraft.message_mode === 'formatted'" class="format-options edit-format-options">
                <label class="checkbox-label">
                  <input v-model="editDraft.send_flag" type="checkbox" />
                  <span>Add region flag</span>
                </label>
                <label>
                  <span>Flag position</span>
                  <select v-model="editDraft.flag_position" :disabled="!editDraft.send_flag">
                    <option value="prefix">Before product line</option>
                    <option value="suffix">After product line</option>
                  </select>
                </label>
                <label class="checkbox-label">
                  <input v-model="editDraft.send_color" type="checkbox" />
                  <span>Add color icon</span>
                </label>
                <label>
                  <span>Color position</span>
                  <select v-model="editDraft.color_position" :disabled="!editDraft.send_color">
                    <option value="prefix">Before product line</option>
                    <option value="suffix">After product line</option>
                  </select>
                </label>
              </div>
              <label v-else class="direct-edit-message">
                <span>Direct message</span>
                <textarea v-model="editDraft.direct_message" rows="7" />
              </label>
              <label v-if="editDraft.message_mode === 'direct'" class="direct-edit-message">
                <span>Product line <small class="muted">(for products listed after the message)</small></span>
                <textarea v-model="editDraft.product_line_template" rows="2" />
              </label>
            </div>

            <CampaignCurrencyBar
              :campaign="offer"
              :company="companyCurrency"
              :save="settings => tradingApi.updateSellingOffer(offer.id, { currency_settings: settings })"
              @saved="replaceOffer"
            />

            <div class="detail-grid">
              <div>
                <div class="section-title-row compact-title">
                  <h3>Products</h3>
                  <span class="muted">{{ offer.products.length }} selected</span>
                </div>
                <CampaignListPicker
                  kind="products"
                  :apply="(listId, options) => tradingApi.addSellingOfferProductList(offer.id, listId, options)"
                  :clear="() => tradingApi.removeAllSellingOfferProducts(offer.id)"
                  :count="offer.products.length"
                  @applied="data => replaceOffer(data.offer)"
                />
                <div v-if="editingOfferId === offer.id" class="product-picker inline-picker">
                  <input
                    v-model="editProductSearch[offer.id]"
                    placeholder="Search product to add..."
                    @keydown.enter.prevent="searchEditProducts(offer)"
                  />
                  <button class="ghost-btn" @click="searchEditProducts(offer)">Search</button>
                  <button
                    class="ghost-btn"
                    :disabled="!editProductSearch[offer.id] && !editProductOptions[offer.id]?.length"
                    @click="clearEditProductSearch(offer.id)"
                  >
                    Clear
                  </button>
                </div>
                <div v-if="editingOfferId === offer.id && editProductOptions[offer.id]?.length" class="option-list">
                  <button
                    v-for="product in editProductOptions[offer.id]"
                    :key="product.id"
                    class="option-row"
                    @click="addProductToOffer(offer, product)"
                  >
                    <strong>{{ productLabel(product) }}</strong>
                    <span>{{ product.qty }} in stock - {{ money(product.sale_price, product.currency) }}</span>
                  </button>
                </div>
                <div class="detail-products">
                  <div v-for="(row, productIndex) in offer.products" :key="row.id" class="product-token-row">
                    <span class="row-index"><span>{{ productIndex + 1 }}</span></span>
                    <div>
                      <strong>{{ row.product_name }}</strong>
                      <span>{{ row.quantity ?? '-' }} qty - {{ money(row.price, row.currency) }}</span>
                    </div>
                    <div class="row-actions">
                      <button class="link-btn" :disabled="busyAction === `auto-${offer.id}-${row.product}`" @click="autoAddCustomers(offer, row)">
                        {{ busyAction === `auto-${offer.id}-${row.product}` ? 'Finding...' : 'Find customers from Inquiry Products' }}
                      </button>
                      <button
                        v-if="editingOfferId === offer.id"
                        class="link-btn danger"
                        :disabled="busyAction === `remove-product-${offer.id}-${row.product}`"
                        @click="removeProductFromOffer(offer, row)"
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                </div>
              </div>

              <div>
                <div class="section-title-row compact-title">
                  <h3>Manual Add Customer</h3>
                </div>
                <div class="select-all-row">
                  <span class="muted">Select all buyers:</span>
                  <button class="link-btn" :disabled="!offer.products.length || busyAction === `auto-all-${offer.id}`" title="Exact product match against buy-side inquiries" @click="autoAddAllCustomers(offer)">
                    {{ busyAction === `auto-all-${offer.id}` ? 'Finding...' : 'Exact Match' }}
                  </button>
                  <button class="link-btn" :disabled="!offer.products.length || busyAction === `auto-all-embedding-${offer.id}`" title="Similarity match using product embeddings" @click="autoAddAllCustomersEmbedding(offer)">
                    {{ busyAction === `auto-all-embedding-${offer.id}` ? 'Finding...' : 'Embedded Search' }}
                  </button>
                  <button class="link-btn" :disabled="busyAction === `auto-all-tagged-${offer.id}`" title="Every contact tagged Customer or Both" @click="addAllTaggedCustomers(offer)">
                    {{ busyAction === `auto-all-tagged-${offer.id}` ? 'Adding...' : 'Tagged Customer / Both' }}
                  </button>
                  <button class="link-btn" :disabled="busyAction === `auto-all-tagged-strict-${offer.id}`" title="Every contact tagged Customer only, excluding Both" @click="addAllTaggedCustomersStrict(offer)">
                    {{ busyAction === `auto-all-tagged-strict-${offer.id}` ? 'Adding...' : 'Tagged Customer' }}
                  </button>
                  <button class="link-btn" :disabled="busyAction === `auto-all-contacted-${offer.id}`" title="Every contact previously sent a selling offer" @click="addAllPreviouslyContactedCustomers(offer)">
                    {{ busyAction === `auto-all-contacted-${offer.id}` ? 'Adding...' : 'Previously Contacted' }}
                  </button>
                </div>
                <CampaignListPicker
                  kind="contacts"
                  :apply="listId => tradingApi.addSellingOfferList(offer.id, listId)"
                  @applied="data => replaceOffer(data.offer)"
                />
                <div class="customer-tools">
                  <input v-model="customerSearch[offer.id]" placeholder="Search customer name or phone..." @keydown.enter.prevent="searchContacts(offer)" />
                  <button class="ghost-btn" @click="searchContacts(offer)">Search</button>
                  <button
                    class="ghost-btn"
                    :disabled="!customerSearch[offer.id] && !contactOptions[offer.id]?.length"
                    @click="clearContactSearch(offer.id)"
                  >
                    Clear
                  </button>
                </div>
                <div v-if="contactPage(offer.id).total" class="option-list">
                  <CampaignSearchActions
                    :visible-count="contactOptions[offer.id].length"
                    :total-count="contactPage(offer.id).total"
                    :page="contactPage(offer.id).page"
                    :total-pages="contactPage(offer.id).totalPages"
                    :busy="contactBulkBusy(offer.id)"
                    @add-view="addSearchedCustomersInView(offer)"
                    @add-all="addAllReturnedCustomers(offer)"
                    @previous="changeContactPage(offer, contactPage(offer.id).page - 1)"
                    @next="changeContactPage(offer, contactPage(offer.id).page + 1)"
                  />
                  <button v-for="contact in contactOptions[offer.id]" :key="contact.id" class="option-row" :disabled="contactBulkBusy(offer.id)" @click="addCustomer(offer, contact)">
                    <strong>{{ contactLabel(contact) }}</strong>
                    <span>{{ contact.phone_number || contact.wa_contact_id }} - {{ contact.account_name }}</span>
                  </button>
                </div>
              </div>
            </div>

            <CampaignAttachmentPanel
              class="campaign-attachment"
              :file="directSender.images[offer.id]"
              :asset="offer"
              v-model:ignore-limit="directSender.ignoreLimit[offer.id]"
              :message="offerAttachmentMessage(offer)"
              description="The image and customer message will be queued only when you use ChatLens Send."
              @select="selectCampaignImage(offer.id, $event)"
              @remove="removeCampaignImage(offer.id)"
            />

            <div class="customer-list-title">
              <div>
                <h3>Customers to Send Offer</h3>
                <p>Saved customer list for this selling inquiry.</p>
              </div>
              <div class="customer-list-title-right">
                <span class="muted">{{ offer.customers.length }} customers</span>
                <button class="link-btn danger" :disabled="!offer.customers.length || busyAction === `remove-all-${offer.id}`" @click="removeAllCustomers(offer)">
                  {{ busyAction === `remove-all-${offer.id}` ? 'Removing...' : 'Remove All Customers' }}
                </button>
              </div>
            </div>
            <div class="detail-customer-list">
              <div v-if="offer.customers.length === 0" class="empty-note">No customers added yet.</div>
              <div v-for="(customer, index) in offer.customers" :key="customer.id" class="customer-row compact-row">
                <span class="row-index"><span>{{ index + 1 }}</span></span>
                <div class="customer-main">
                  <strong>{{ customer.contact_name }}</strong>
                  <span>{{ customer.phone_number || 'No phone' }} - {{ customer.account_name }} - {{ customer.source === 'auto' ? 'Auto: WTB inquiry product' : 'Manual add' }}</span>
                </div>
                <label class="chat-state-toggle" :class="{ existing: customer.is_existing_chat }">
                  <input
                    type="checkbox"
                    :checked="customer.is_existing_chat"
                    :disabled="busyAction === `chat-state-${customer.contact}`"
                    @change="setContactChatState(customer, $event)"
                  />
                  <span>{{ customer.is_existing_chat ? 'Existing Chat' : 'New Chat' }}</span>
                </label>
                <div class="notify-state">
                  <span class="notify-pill" :class="{ sent: customer.sent_count > 0 }">
                    {{ customer.sent_count > 0 ? `WA pressed ${customer.sent_count}x` : 'WA not pressed' }}
                  </span>
                  <span class="notify-pill chatlens" :class="{ sent: customer.chatlens_click_count > 0 }">
                    {{ customer.chatlens_click_count > 0 ? `ChatLens clicked ${customer.chatlens_click_count}x` : 'ChatLens not clicked' }}
                  </span>
                  <span
                    v-if="directSender.feedback[directSender.rowKey(offer.id, customer.id)]"
                    :class="['send-feedback', directSender.feedback[directSender.rowKey(offer.id, customer.id)].state]"
                  >{{ directSender.feedback[directSender.rowKey(offer.id, customer.id)].message }}</span>
                </div>
                <div class="row-actions">
                  <a
                    class="wa-btn"
                    :href="whatsappUrl(customer.phone_number, offerPreview(offer))"
                    @click="markSent(offer, customer)"
                  >
                    WA Client
                  </a>
                  <button
                    class="chatlens-btn"
                    :disabled="directSender.busy[directSender.rowKey(offer.id, customer.id)] || directSender.messageTooLong(offer, offerPreview(offer))"
                    @click="sendViaChatLens(offer, customer)"
                  >
                    {{ directSender.busy[directSender.rowKey(offer.id, customer.id)] ? 'Working...' : 'ChatLens Send' }}
                  </button>
                  <button
                    class="link-btn danger"
                    :disabled="busyAction === `remove-customer-${offer.id}-${customer.id}`"
                    @click="removeCustomerFromOffer(offer, customer)"
                  >
                    Remove
                  </button>
                </div>
              </div>
            </div>

            <div class="detail-actions">
              <button v-if="offer.status === 'open'" class="ghost-btn" @click="closeOffer(offer)">Close Inquiry</button>
              <button v-else class="ghost-btn" @click="reopenOffer(offer)">Reopen Inquiry</button>
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { FontAwesomeIcon } from '@fortawesome/vue-fontawesome'
import { faChevronDown, faChevronRight } from '@fortawesome/free-solid-svg-icons'
import { contactsApi, tradingApi } from '@/api'
import { useColorEmoji } from '@/features/trading/composables/useColorEmoji'
import {
  directMessageWithProducts,
  CampaignAttachmentPanel,
  CampaignCurrencyBar,
  CampaignListPicker,
  formatCampaignPrice,
  campaignProductName,
  settingsFor,
  CampaignMessagePreview,
  CampaignModeSelector,
  CampaignSearchActions,
  addAllCampaignResults,
  fetchAllPaginatedResults,
  useDirectCampaignSender,
} from '@/features/campaigns'

const DEFAULT_HEADER = 'Hello, available stock offer:'
const DEFAULT_LINE = '- {product_name} - {price}'
const DEFAULT_FOOTER = 'Reply with required quantity. Subject to availability.'
const DEFAULT_SEND_FLAG = false
const DEFAULT_FLAG_POSITION = 'prefix'
const DEFAULT_SEND_COLOR = false
const DEFAULT_COLOR_POSITION = 'prefix'

const { colorEmoji, loadError: colorEmojiError, load: loadColorEmoji } = useColorEmoji()

const offers = ref([])
const productOptions = ref([])
const expandedOffers = reactive(new Set())
const customerSearch = reactive({})
const contactOptions = reactive({})
const contactPagination = reactive({})
const editProductSearch = reactive({})
const editProductOptions = reactive({})
const offerSearch = ref('')
const offerPage = ref(1)
const offerPageSize = ref(25)
const offerTotal = ref(0)
const productSearch = ref('')
const loadingOffers = ref(false)
const searchingProducts = ref(false)
const savingOffer = ref(false)
const savingFullPriceList = ref(false)
const busyAction = ref('')
const error = ref('')
const editingOfferId = ref(null)
const editDraft = reactive({
  name: '',
  status: 'open',
  message_mode: 'formatted',
  direct_message: '',
  header_template: DEFAULT_HEADER,
  product_line_template: DEFAULT_LINE,
  footer_template: DEFAULT_FOOTER,
  send_flag: DEFAULT_SEND_FLAG,
  flag_position: DEFAULT_FLAG_POSITION,
  send_color: DEFAULT_SEND_COLOR,
  color_position: DEFAULT_COLOR_POSITION,
})

const draft = reactive({
  name: '',
  status: 'open',
  message_mode: 'formatted',
  direct_message: '',
  products: [],
  header_template: DEFAULT_HEADER,
  product_line_template: DEFAULT_LINE,
  footer_template: DEFAULT_FOOTER,
  send_flag: DEFAULT_SEND_FLAG,
  flag_position: DEFAULT_FLAG_POSITION,
  send_color: DEFAULT_SEND_COLOR,
  color_position: DEFAULT_COLOR_POSITION,
})

const directSender = useDirectCampaignSender({
  kind: 'selling-offer',
  markClick: tradingApi.markSellingOfferCustomerChatLensClick,
  persistAsset: async (offerId, assetId) => {
    const { data } = await tradingApi.updateSellingOffer(offerId, { image_asset: assetId })
    replaceOffer(data)
  },
  updateRecipient: updateCustomer,
})

const draftPreview = computed(() => formatOfferMessage({
  message_mode: draft.message_mode,
  direct_message: draft.direct_message,
  header_template: draft.header_template,
  product_line_template: draft.product_line_template,
  footer_template: draft.footer_template,
  send_flag: draft.send_flag,
  flag_position: draft.flag_position,
  send_color: draft.send_color,
  color_position: draft.color_position,
  products: draft.products.map(product => ({
    product_name: productLabel(product),
    brand: product.brand || '',
    quantity: product.qty,
    price: product.sale_price,
    currency: product.currency,
    attributes: product.attributes || [],
  })),
}))

const offerTotalPages = computed(() => Math.max(1, Math.ceil(offerTotal.value / offerPageSize.value)))
const offerRangeText = computed(() => {
  if (!offerTotal.value) return 'Showing 0 selling inquiries'
  const start = (offerPage.value - 1) * offerPageSize.value + 1
  const end = Math.min(start + offers.value.length - 1, offerTotal.value)
  return `Showing ${start}-${end} of ${offerTotal.value}`
})

// Company campaign currency settings; a campaign's own currency_settings replaces them.
const companyCurrency = ref(null)
async function loadCompanyCurrency() {
  try {
    companyCurrency.value = (await tradingApi.getCampaignCurrencySettings()).data
  } catch {
    error.value = 'Unable to load the campaign currency settings; prices show in the default format until the page is reloaded.'
  }
}
onMounted(loadCompanyCurrency)

onMounted(() => {
  loadOffers()
  loadColorEmoji()
})

async function loadOffers() {
  loadingOffers.value = true
  error.value = ''
  try {
    const { data } = await tradingApi.listSellingOffers({
      page: offerPage.value,
      page_size: offerPageSize.value,
      search: offerSearch.value || undefined,
      audience_type: 'contacts',
    })
    offers.value = data.results || data
    offerTotal.value = data.count ?? offers.value.length
  } catch (exc) {
    error.value = apiError(exc, 'Failed to load selling offers.')
  } finally {
    loadingOffers.value = false
  }
}

async function searchProducts() {
  searchingProducts.value = true
  error.value = ''
  try {
    const { data } = await tradingApi.listProducts({ search: productSearch.value, active: 'true' })
    productOptions.value = data.results || data
  } catch (exc) {
    error.value = apiError(exc, 'Product search failed.')
  } finally {
    searchingProducts.value = false
  }
}

function addDraftProduct(product) {
  if (draft.products.some(row => row.id === product.id)) return
  draft.products.push(product)
}

function removeDraftProduct(productId) {
  draft.products = draft.products.filter(product => product.id !== productId)
}

async function createOffer() {
  if (!draft.name.trim()) {
    error.value = 'Inquiry name is required.'
    return
  }
  if (draft.message_mode === 'direct' && !draft.direct_message.trim()) {
    error.value = 'Direct message is required.'
    return
  }
  savingOffer.value = true
  error.value = ''
  try {
    const payload = {
      name: draft.name.trim(),
      status: draft.status,
      message_mode: draft.message_mode,
      direct_message: draft.message_mode === 'direct' ? draft.direct_message.trim() : '',
      header_template: draft.header_template,
      product_line_template: draft.product_line_template,
      footer_template: draft.footer_template,
      send_flag: draft.send_flag,
      flag_position: draft.flag_position,
      send_color: draft.send_color,
      color_position: draft.color_position,
      product_ids: draft.message_mode === 'formatted' ? draft.products.map(product => product.id) : [],
    }
    const { data } = await tradingApi.createSellingOffer(payload)
    offerSearch.value = ''
    offerPage.value = 1
    await loadOffers()
    expandedOffers.add(data.id)
    resetDraft()
  } catch (exc) {
    error.value = apiError(exc, 'Create selling inquiry failed.')
  } finally {
    savingOffer.value = false
  }
}

async function createFullPriceListOffer() {
  if (!draft.name.trim()) {
    error.value = 'Inquiry name is required.'
    return
  }
  savingFullPriceList.value = true
  error.value = ''
  try {
    const payload = {
      name: draft.name.trim(),
      status: draft.status,
    }
    const { data } = await tradingApi.createFullPriceListSellingOffer(payload)
    offerSearch.value = ''
    offerPage.value = 1
    await loadOffers()
    expandedOffers.add(data.offer.id)
    resetDraft()
  } catch (exc) {
    error.value = apiError(exc, 'Create full price list inquiry failed.')
  } finally {
    savingFullPriceList.value = false
  }
}

async function autoAddCustomers(offer, productRow) {
  busyAction.value = `auto-${offer.id}-${productRow.product}`
  error.value = ''
  try {
    const { data } = await tradingApi.autoAddSellingOfferCustomers(offer.id, productRow.product)
    replaceOffer(data.offer)
  } catch (exc) {
    error.value = apiError(exc, 'Auto customer discovery failed.')
  } finally {
    busyAction.value = ''
  }
}

const CONTACT_PAGE_SIZE = 25

function contactPage(offerId) {
  return contactPagination[offerId] || { page: 1, total: 0, totalPages: 1 }
}

function contactBulkBusy(offerId) {
  return busyAction.value.endsWith(`-${offerId}`) && busyAction.value.includes('search-results')
}

async function searchContacts(offer, page = 1) {
  const query = customerSearch[offer.id] || ''
  error.value = ''
  try {
    const { data } = await contactsApi.list({ search: query, type: 'phone', page_size: CONTACT_PAGE_SIZE, page })
    const rows = data.results || data
    const total = data.count ?? rows.length
    contactOptions[offer.id] = rows
    contactPagination[offer.id] = { page, total, totalPages: Math.max(1, Math.ceil(total / CONTACT_PAGE_SIZE)) }
  } catch (exc) {
    error.value = apiError(exc, 'Contact search failed.')
  }
}

function changeContactPage(offer, page) {
  if (page < 1 || page > contactPage(offer.id).totalPages) return
  searchContacts(offer, page)
}

async function addCustomer(offer, contact) {
  error.value = ''
  try {
    await tradingApi.addSellingOfferCustomer(offer.id, contact.id)
    await refreshOffer(offer.id)
    contactOptions[offer.id] = []
    delete contactPagination[offer.id]
    customerSearch[offer.id] = ''
  } catch (exc) {
    error.value = apiError(exc, 'Add customer failed.')
  }
}

async function addCustomerResults(offer, contacts, scope) {
  if (!contacts.length) return
  busyAction.value = `add-search-results-${scope}-${offer.id}`
  error.value = ''
  try {
    const result = await addAllCampaignResults(
      contacts,
      contact => tradingApi.addSellingOfferCustomer(offer.id, contact.id),
    )
    await refreshOffer(offer.id)
    contactOptions[offer.id] = result.failed
    if (scope === 'all') {
      contactPagination[offer.id] = { page: 1, total: result.failed.length, totalPages: 1 }
      if (!result.failed.length) customerSearch[offer.id] = ''
    }
    if (result.failed.length) error.value = `${result.succeeded.length} customers added; ${result.failed.length} could not be added.`
  } catch (exc) {
    error.value = apiError(exc, 'Unable to add the searched customers.')
  } finally {
    busyAction.value = ''
  }
}

function addSearchedCustomersInView(offer) {
  return addCustomerResults(offer, [...(contactOptions[offer.id] || [])], 'view')
}

async function addAllReturnedCustomers(offer) {
  const query = customerSearch[offer.id] || ''
  busyAction.value = `load-search-results-all-${offer.id}`
  try {
    const contacts = await fetchAllPaginatedResults(async (page, pageSize) => {
      const { data } = await contactsApi.list({ search: query, type: 'phone', page_size: pageSize, page })
      return data
    })
    if (!contacts.length) busyAction.value = ''
    await addCustomerResults(offer, contacts, 'all')
  } catch (exc) {
    error.value = apiError(exc, 'Unable to load all returned customers.')
    busyAction.value = ''
  }
}

async function runBulkCustomerAction(offer, action, busyKey, message) {
  busyAction.value = `${busyKey}-${offer.id}`
  error.value = ''
  try {
    const { data } = await action(offer.id)
    replaceOffer(data.offer)
  } catch (exc) {
    error.value = apiError(exc, message)
  } finally {
    busyAction.value = ''
  }
}

const autoAddAllCustomers = offer => runBulkCustomerAction(offer, tradingApi.autoAddAllSellingOfferCustomers, 'auto-all', 'Auto customer discovery failed.')
const autoAddAllCustomersEmbedding = offer => runBulkCustomerAction(offer, tradingApi.autoAddAllSellingOfferCustomersEmbedding, 'auto-all-embedding', 'Embedded customer discovery failed.')
const addAllTaggedCustomers = offer => runBulkCustomerAction(offer, tradingApi.addAllTaggedSellingOfferCustomers, 'auto-all-tagged', 'Add tagged customers failed.')
const addAllTaggedCustomersStrict = offer => runBulkCustomerAction(offer, tradingApi.addAllTaggedSellingOfferCustomersStrict, 'auto-all-tagged-strict', 'Add tagged customers failed.')
const addAllPreviouslyContactedCustomers = offer => runBulkCustomerAction(offer, tradingApi.addAllPreviouslyContactedSellingOfferCustomers, 'auto-all-contacted', 'Add previously contacted customers failed.')

async function removeAllCustomers(offer) {
  if (!window.confirm(`Remove all ${offer.customers.length} customers from "${offer.name}"? This cannot be undone.`)) return
  await runBulkCustomerAction(offer, tradingApi.removeAllSellingOfferCustomers, 'remove-all', 'Remove all customers failed.')
}

async function removeCustomerFromOffer(offer, customer) {
  busyAction.value = `remove-customer-${offer.id}-${customer.id}`
  error.value = ''
  try {
    await tradingApi.removeSellingOfferCustomer(offer.id, customer.id)
    await refreshOffer(offer.id)
  } catch (exc) {
    error.value = apiError(exc, 'Remove customer failed.')
  } finally {
    busyAction.value = ''
  }
}

function startEditOffer(offer) {
  editingOfferId.value = offer.id
  editDraft.name = offer.name
  editDraft.status = offer.status
  editDraft.message_mode = offer.message_mode || 'formatted'
  editDraft.direct_message = offer.direct_message || ''
  editDraft.header_template = valueOrDefault(offer.header_template, DEFAULT_HEADER)
  editDraft.product_line_template = valueOrDefault(offer.product_line_template, DEFAULT_LINE)
  editDraft.footer_template = valueOrDefault(offer.footer_template, DEFAULT_FOOTER)
  editDraft.send_flag = offer.send_flag ?? DEFAULT_SEND_FLAG
  editDraft.flag_position = offer.flag_position || DEFAULT_FLAG_POSITION
  editDraft.send_color = offer.send_color ?? DEFAULT_SEND_COLOR
  editDraft.color_position = offer.color_position || DEFAULT_COLOR_POSITION
}

function cancelEditOffer() {
  editingOfferId.value = null
}

async function saveEditOffer(offer) {
  const name = editDraft.name.trim()
  if (!name) {
    error.value = 'Inquiry name is required.'
    return
  }
  if (editDraft.message_mode === 'direct' && !editDraft.direct_message.trim()) {
    error.value = 'Direct message is required.'
    return
  }
  busyAction.value = `save-${offer.id}`
  error.value = ''
  try {
    const { data } = await tradingApi.updateSellingOffer(offer.id, {
      name,
      status: editDraft.status,
      message_mode: editDraft.message_mode,
      direct_message: editDraft.message_mode === 'direct' ? editDraft.direct_message.trim() : '',
      header_template: editDraft.header_template,
      product_line_template: editDraft.product_line_template,
      footer_template: editDraft.footer_template,
      send_flag: editDraft.send_flag,
      flag_position: editDraft.flag_position,
      send_color: editDraft.send_color,
      color_position: editDraft.color_position,
    })
    replaceOffer(data)
    editingOfferId.value = null
  } catch (exc) {
    error.value = apiError(exc, 'Save inquiry changes failed.')
  } finally {
    busyAction.value = ''
  }
}

async function searchEditProducts(offer) {
  error.value = ''
  try {
    const { data } = await tradingApi.listProducts({
      search: editProductSearch[offer.id] || '',
      active: 'true',
    })
    editProductOptions[offer.id] = (data.results || data).filter(
      product => !offer.products.some(row => row.product === product.id),
    )
  } catch (exc) {
    error.value = apiError(exc, 'Product search failed.')
  }
}

function clearEditProductSearch(offerId) {
  editProductSearch[offerId] = ''
  editProductOptions[offerId] = []
}

async function addProductToOffer(offer, product) {
  busyAction.value = `add-product-${offer.id}-${product.id}`
  error.value = ''
  try {
    await tradingApi.addSellingOfferProduct(offer.id, product.id)
    clearEditProductSearch(offer.id)
    await refreshOffer(offer.id)
  } catch (exc) {
    error.value = apiError(exc, 'Add product failed.')
  } finally {
    busyAction.value = ''
  }
}

async function removeProductFromOffer(offer, productRow) {
  busyAction.value = `remove-product-${offer.id}-${productRow.product}`
  error.value = ''
  try {
    await tradingApi.removeSellingOfferProduct(offer.id, productRow.product)
    await refreshOffer(offer.id)
  } catch (exc) {
    error.value = apiError(exc, 'Remove product failed.')
  } finally {
    busyAction.value = ''
  }
}

function clearContactSearch(offerId) {
  customerSearch[offerId] = ''
  contactOptions[offerId] = []
  delete contactPagination[offerId]
}

async function markSent(offer, customer) {
  try {
    const { data } = await tradingApi.markSellingOfferCustomerSent(offer.id, customer.id)
    const current = offers.value.find(row => row.id === offer.id)
    if (!current) return
    const idx = current.customers.findIndex(row => row.id === customer.id)
    if (idx !== -1) current.customers[idx] = data
    current.notified_count = current.customers.filter(row => row.sent_count > 0).length
  } catch (exc) {
    error.value = apiError(exc, 'Could not record WA press.')
  }
}

function updateCustomer(offerId, customer) {
  const offer = offers.value.find(row => row.id === offerId)
  if (!offer) return
  const index = offer.customers.findIndex(row => row.id === customer.id)
  if (index !== -1) offer.customers[index] = customer
}

async function selectCampaignImage(offerId, event) {
  error.value = await directSender.selectImage(offerId, event)
}

async function removeCampaignImage(offerId) {
  error.value = await directSender.removeImage(offerId)
}

function sendViaChatLens(offer, customer) {
  directSender.send(offer, customer, offerPreview(offer))
}

async function setContactChatState(customer, event) {
  const isExisting = event.target.checked
  busyAction.value = `chat-state-${customer.contact}`
  error.value = ''
  try {
    const { data } = await contactsApi.update(customer.contact, { is_existing_chat: isExisting })
    offers.value.forEach(offer => {
      offer.customers.forEach(row => {
        if (row.contact === customer.contact) row.is_existing_chat = data.is_existing_chat
      })
    })
  } catch (exc) {
    event.target.checked = !isExisting
    error.value = apiError(exc, 'Could not update the contact chat state.')
  } finally {
    busyAction.value = ''
  }
}

async function duplicateOffer(offer) {
  busyAction.value = `duplicate-${offer.id}`
  error.value = ''
  try {
    const { data } = await tradingApi.duplicateSellingOffer(offer.id)
    offers.value.unshift(data)
    offerTotal.value += 1
    expandedOffers.add(data.id)
  } catch (exc) {
    error.value = apiError(exc, 'Duplicate inquiry failed.')
  } finally {
    busyAction.value = ''
  }
}

async function closeOffer(offer) {
  error.value = ''
  try {
    const { data } = await tradingApi.closeSellingOffer(offer.id)
    replaceOffer(data)
  } catch (exc) {
    error.value = apiError(exc, 'Close inquiry failed.')
  }
}

async function reopenOffer(offer) {
  error.value = ''
  try {
    const { data } = await tradingApi.updateSellingOffer(offer.id, { status: 'open' })
    replaceOffer(data)
  } catch (exc) {
    error.value = apiError(exc, 'Reopen inquiry failed.')
  }
}

async function refreshOffer(id) {
  await loadOffers()
  expandedOffers.add(id)
}

function replaceOffer(updated) {
  const idx = offers.value.findIndex(row => row.id === updated.id)
  if (idx === -1) offers.value.unshift(updated)
  else offers.value[idx] = updated
}

function resetDraft() {
  draft.name = ''
  draft.status = 'open'
  draft.message_mode = 'formatted'
  draft.direct_message = ''
  draft.products = []
  draft.header_template = DEFAULT_HEADER
  draft.product_line_template = DEFAULT_LINE
  draft.footer_template = DEFAULT_FOOTER
  draft.send_flag = DEFAULT_SEND_FLAG
  draft.flag_position = DEFAULT_FLAG_POSITION
  draft.send_color = DEFAULT_SEND_COLOR
  draft.color_position = DEFAULT_COLOR_POSITION
  productOptions.value = []
  productSearch.value = ''
}

function toggleOffer(id) {
  if (expandedOffers.has(id)) expandedOffers.delete(id)
  else expandedOffers.add(id)
}

function offerRowNumber(index) {
  return (offerPage.value - 1) * offerPageSize.value + index + 1
}

function applyOfferSearch() {
  offerPage.value = 1
  loadOffers()
}

function clearOfferSearch() {
  offerSearch.value = ''
  offerPage.value = 1
  loadOffers()
}

function goOfferPage(page) {
  offerPage.value = Math.min(Math.max(page, 1), offerTotalPages.value)
  loadOffers()
}

function changeOfferPageSize() {
  offerPage.value = 1
  loadOffers()
}

function productLabel(product) {
  return `${product.brand || ''} ${product.name || product.product_name || ''}`.trim()
}

function contactLabel(contact) {
  return contact.display_name || contact.push_name || contact.phone_number || contact.wa_contact_id
}

function money(value, currency = '') {
  if (value === null || value === undefined || value === '') return '-'
  const num = Number(value)
  const amount = Number.isNaN(num) ? value : num.toLocaleString(undefined, { maximumFractionDigits: 2 })
  return `${currency || ''} ${amount}`.trim()
}

function valueOrDefault(value, fallback) {
  return value === null || value === undefined ? fallback : value
}

function attributeValue(row, key) {
  return row?.attributes?.find(attr => attr.key === key)?.value || ''
}

function affixLine(line, token, position = 'prefix') {
  if (!token) return line
  return position === 'suffix' ? `${line} ${token}`.trim() : `${token} ${line}`.trim()
}

function formatOfferMessage(offer) {
  const lines = (offer.products || []).map(row => {
    const lineTemplate = valueOrDefault(offer.product_line_template, DEFAULT_LINE)
    let line = lineTemplate
      .replaceAll('{product_name}', campaignProductName(row, settingsFor(offer, companyCurrency.value)))
      .replaceAll('{qty}', row.quantity ?? '-')
      .replaceAll('{price}', formatCampaignPrice(row.price, row.currency, settingsFor(offer, companyCurrency.value)))
    if (offer.send_flag) {
      line = affixLine(line, attributeValue(row, 'Flag'), offer.flag_position)
    }
    if (offer.send_color) {
      line = affixLine(line, colorEmoji(attributeValue(row, 'Color')), offer.color_position)
    }
    return line
  }).filter(line => line.trim())
  if (offer.message_mode === 'direct') {
    return directMessageWithProducts(offer.direct_message, lines)
  }
  const header = valueOrDefault(offer.header_template, DEFAULT_HEADER)
  const footer = valueOrDefault(offer.footer_template, DEFAULT_FOOTER)
  const parts = []
  if (header) parts.push(header)
  if (lines.length) {
    if (parts.length) parts.push('')
    parts.push(...lines)
  }
  if (footer) {
    if (parts.length) parts.push('')
    parts.push(footer)
  }
  return parts.join('\n')
}

function offerPreview(offer) {
  return formatOfferMessage(offer)
}

function offerAttachmentMessage(offer) {
  if (editingOfferId.value !== offer.id) return offerPreview(offer)
  return formatOfferMessage({
    ...offer,
    message_mode: editDraft.message_mode,
    direct_message: editDraft.direct_message,
    header_template: editDraft.header_template,
    product_line_template: editDraft.product_line_template,
    footer_template: editDraft.footer_template,
    send_flag: editDraft.send_flag,
    flag_position: editDraft.flag_position,
    send_color: editDraft.send_color,
    color_position: editDraft.color_position,
  })
}

function whatsappUrl(phone, text = '') {
  const params = new URLSearchParams()
  if (phone) params.set('phone', phone)
  if (text) params.set('text', text)
  return `whatsapp://send?${params.toString()}`
}

function apiError(exc, fallback) {
  const data = exc?.response?.data
  if (typeof data === 'string') return data
  if (data?.detail) return data.detail
  if (data?.error) return data.error
  if (data && typeof data === 'object') return Object.entries(data).map(([key, val]) => `${key}: ${val}`).join(' | ')
  return fallback
}
</script>

<style scoped>
.selling-offers-view {
  height: 100%;
  overflow-y: auto;
  padding: 24px;
  background: #f8fafc;
  color: #111827;
}
.page-head,
.panel-head,
.section-title-row,
.offer-summary,
.customer-row,
.form-actions,
.detail-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.page-head {
  margin-bottom: 20px;
}
.eyebrow {
  margin: 0 0 6px;
  color: #0f766e;
  font-size: 0.72rem;
  font-weight: 800;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}
h1,
h2,
h3,
p {
  margin: 0;
}
h1 {
  font-size: 1.8rem;
  font-weight: 900;
}
h2 {
  font-size: 1.05rem;
  font-weight: 850;
}
h3 {
  font-size: 0.9rem;
  font-weight: 800;
}
.subtitle,
.panel-head p,
.section-title-row p {
  margin-top: 5px;
  color: #64748b;
  font-size: 0.86rem;
}
.error-box {
  margin-bottom: 14px;
  border: 1px solid #fecaca;
  border-radius: 12px;
  background: #fef2f2;
  color: #b91c1c;
  padding: 12px 14px;
  font-weight: 700;
}
.layout-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 360px;
  gap: 18px;
  align-items: start;
}
.panel {
  border: 1px solid #dbe4ee;
  border-radius: 18px;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 12px 32px rgba(15, 23, 42, 0.05);
}
.compose-panel,
.preview-panel,
.list-panel {
  padding: 18px;
}
.list-panel {
  margin-top: 18px;
}
.panel-head {
  padding-bottom: 14px;
  border-bottom: 1px solid #edf2f7;
}
.panel-head.compact {
  border-bottom: none;
  padding-bottom: 10px;
}
.form-grid {
  display: grid;
  grid-template-columns: 1fr 220px;
  gap: 12px;
  margin-top: 16px;
}
.message-mode-picker {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 16px;
}
.message-mode-picker button {
  border: 1px solid #cbd5e1;
  border-radius: 12px;
  background: #fff;
  padding: 14px;
  color: #172033;
  text-align: left;
  cursor: pointer;
}
.message-mode-picker button.active {
  border-color: #168447;
  background: #edf8f1;
  box-shadow: inset 0 0 0 1px #168447;
}
.message-mode-picker strong,
.message-mode-picker span { display: block; }
.message-mode-picker span {
  margin-top: 4px;
  color: #64748b;
  font-size: 0.8rem;
}
.edit-mode-picker { margin-bottom: 16px; }
.direct-message-block textarea,
.direct-edit-message textarea { min-height: 150px; }
label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  color: #64748b;
  font-size: 0.74rem;
  font-weight: 800;
  letter-spacing: 0.05em;
  text-transform: uppercase;
}
input,
select,
textarea {
  border: 1px solid #cbd5e1;
  border-radius: 11px;
  padding: 0 12px;
  background: #fff;
  color: #111827;
  font-size: 0.9rem;
  text-transform: none;
  letter-spacing: 0;
  font-weight: 500;
}
input,
select {
  height: 40px;
}
textarea {
  min-height: 58px;
  padding-top: 10px;
  resize: vertical;
}
.section-block {
  margin-top: 18px;
  padding-top: 18px;
  border-top: 1px solid #edf2f7;
}
.compact-title {
  margin-bottom: 10px;
}
.product-picker,
.customer-tools {
  display: grid;
  grid-template-columns: 1fr auto auto;
  gap: 8px;
  margin-top: 12px;
}
.select-all-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}
.select-all-row .muted {
  margin-top: 0;
}
.list-tools {
  display: grid;
  grid-template-columns: minmax(260px, 1fr) auto auto auto;
  gap: 8px;
  align-items: center;
  margin-top: 14px;
  padding-top: 14px;
  border-top: 1px solid #edf2f7;
}
.list-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 12px;
  color: #64748b;
  font-size: 0.84rem;
}
.pager {
  display: flex;
  align-items: center;
  gap: 8px;
}
.template-grid,
.product-list,
.customer-list,
.offer-list,
.detail-customer-list,
.option-list,
.detail-products {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 12px;
}
.format-options {
  display: grid;
  grid-template-columns: minmax(160px, auto) 1fr minmax(160px, auto) 1fr;
  gap: 10px;
  align-items: end;
  margin-top: 12px;
}
.edit-format-options {
  margin-top: 10px;
}
.checkbox-label {
  min-height: 40px;
  flex-direction: row;
  align-items: center;
  gap: 8px;
  border: 1px solid #cbd5e1;
  border-radius: 11px;
  padding: 0 12px;
  background: #fff;
}
.checkbox-label input {
  width: auto;
  height: auto;
  margin: 0;
}
.checkbox-label span {
  color: #334155;
  font-size: 0.82rem;
  text-transform: none;
  letter-spacing: 0;
}
.option-row,
.product-row,
.customer-row,
.offer-card,
.product-token-row {
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  background: #fff;
}
.option-row {
  display: block;
  width: 100%;
  padding: 10px 12px;
  text-align: left;
  cursor: pointer;
}
.product-row,
.product-token-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 12px;
}
.product-row strong,
.customer-main strong,
.offer-summary strong,
.option-row strong,
.product-token-row strong {
  display: block;
  color: #111827;
  font-weight: 850;
}
.product-row span,
.customer-main span,
.offer-summary span,
.option-row span,
.product-token-row span,
.muted {
  display: block;
  margin-top: 3px;
  color: #64748b;
  font-size: 0.78rem;
}
.customer-row {
  padding: 10px 12px;
  flex-wrap: wrap;
}
.customer-main {
  min-width: 0;
  flex: 1;
}
.row-index {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  padding: 0;
  border-radius: 999px;
  background: #f1f5f9;
  color: #475569;
  font-size: 0.76rem;
  font-weight: 850;
  font-variant-numeric: tabular-nums;
  line-height: 1;
  text-align: center;
  vertical-align: middle;
  flex: 0 0 auto;
}
.row-index > span {
  display: block;
  line-height: 1;
  transform: translateY(1px);
}
.status-chip,
.notify-pill,
.progress-pill,
.edit-pill {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  padding: 4px 10px;
  font-size: 0.72rem;
  font-weight: 850;
  white-space: nowrap;
}
.status-chip.open {
  background: #dcfce7;
  color: #15803d;
}
.status-chip.closed {
  background: #f1f5f9;
  color: #64748b;
}
.notify-pill {
  background: #f8fafc;
  color: #94a3b8;
}
.notify-pill.sent {
  background: #e0f2fe;
  color: #0369a1;
}
.progress-pill {
  background: #fff7ed;
  color: #c2410c;
}
.edit-pill {
  background: #eef2ff;
  color: #4338ca;
}
.primary-btn,
.ghost-btn,
.link-btn,
.wa-btn {
  border: 1px solid transparent;
  border-radius: 11px;
  cursor: pointer;
  font-weight: 850;
  text-decoration: none;
}
.primary-btn {
  height: 40px;
  padding: 0 16px;
  background: #0f766e;
  color: #fff;
}
.ghost-btn {
  height: 38px;
  padding: 0 13px;
  border-color: #cbd5e1;
  background: #fff;
  color: #334155;
}
.ghost-btn.emphasis {
  border-color: #99f6e4;
  background: #ecfeff;
  color: #0f766e;
}
.link-btn {
  padding: 7px 10px;
  background: #ecfeff;
  color: #0e7490;
  font-size: 0.76rem;
}
.link-btn.danger {
  background: #fff1f2;
  color: #be123c;
}
.wa-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 32px;
  padding: 0 12px;
  background: #dcfce7;
  color: #15803d;
}
button:disabled {
  cursor: not-allowed;
  opacity: 0.6;
}
.form-actions {
  justify-content: flex-end;
  margin-top: 18px;
  padding-top: 18px;
  border-top: 1px solid #edf2f7;
}
.phone-preview {
  min-height: 260px;
  border: 1px solid #dbe4ee;
  border-radius: 14px;
  background: #0f172a;
  color: #d1fae5;
  padding: 12px;
  font-size: 0.78rem;
  line-height: 1.55;
}
pre {
  margin: 0;
  white-space: pre-wrap;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}
.hint-box {
  margin-top: 12px;
  border: 1px solid #fed7aa;
  border-radius: 14px;
  background: #fff7ed;
  color: #9a3412;
  padding: 12px;
  font-size: 0.82rem;
  line-height: 1.45;
}
.offer-summary {
  width: 100%;
  min-height: 78px;
  padding: 14px 16px;
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.offer-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.offer-title-row {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}
.caret-btn {
  position: relative;
  display: block;
  width: 30px;
  height: 30px;
  border: 1px solid #dbe4ee;
  border-radius: 999px;
  background: #fff;
  color: #475569;
  flex: 0 0 auto;
}
.caret-btn :deep(svg) {
  display: block;
  position: absolute;
  top: 50%;
  left: 50%;
  width: 11px;
  height: 11px;
  transform: translate(-50%, -50%);
}
.offer-detail {
  padding: 0 16px 16px;
  border-top: 1px solid #edf2f7;
}
.edit-toolbar {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 12px;
}
.edit-panel {
  margin-top: 12px;
  padding: 14px;
  border: 1px solid #dbeafe;
  border-radius: 14px;
  background: #f8fbff;
}
.customer-list-title {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-top: 18px;
  padding-top: 16px;
  border-top: 1px solid #edf2f7;
}
.customer-list-title p {
  margin-top: 4px;
  color: #64748b;
  font-size: 0.8rem;
}
.customer-list-title-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-shrink: 0;
}
.edit-template-grid {
  margin-top: 12px;
}
.inline-picker {
  margin-bottom: 10px;
}
.detail-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
  padding-top: 12px;
}
.compact-row {
  border-radius: 12px;
}
.row-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  justify-content: flex-end;
}
.campaign-attachment {
  margin-top: 16px;
}
.notify-state { display: grid; justify-items: start; gap: 4px; }
.notify-pill.chatlens.sent { background: #dcfce7; color: #15803d; }
.send-feedback { max-width: 230px; color: #64748b; font-size: 0.72rem; font-weight: 750; }
.send-feedback.queued { color: #15803d; }
.send-feedback.failed { color: #be123c; }
.chatlens-btn { height: 32px; padding: 0 12px; border: 1px solid #0f766e; border-radius: 11px; background: #0f766e; color: #fff; cursor: pointer; font-weight: 850; }
.chat-state-toggle { display: inline-flex; align-items: center; gap: 7px; min-width: 112px; padding: 7px 10px; border: 1px solid #fed7aa; border-radius: 999px; background: #fff7ed; color: #c2410c; cursor: pointer; font-size: 0.72rem; font-weight: 850; white-space: nowrap; }
.chat-state-toggle.existing { border-color: #bbf7d0; background: #f0fdf4; color: #15803d; }
.chat-state-toggle input { width: 14px; height: 14px; margin: 0; accent-color: #15803d; }
.detail-actions {
  justify-content: flex-end;
  margin-top: 12px;
}
.empty-note {
  color: #94a3b8;
  font-size: 0.86rem;
  padding: 10px 0;
}
@media (max-width: 1080px) {
  .layout-grid,
  .detail-grid {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 720px) {
  .message-mode-picker { grid-template-columns: 1fr; }
  .selling-offers-view {
    padding: 16px;
  }
  .page-head,
  .panel-head,
  .section-title-row,
  .offer-summary,
  .customer-row,
  .form-actions {
    align-items: stretch;
    flex-direction: column;
  }
  .form-grid,
  .product-picker,
  .customer-tools,
  .list-tools {
    grid-template-columns: 1fr;
  }
  .list-meta,
  .pager {
    align-items: stretch;
    flex-direction: column;
  }
  .offer-right {
    flex-wrap: wrap;
  }
  .row-actions {
    justify-content: flex-start;
  }
}

/* Semantic campaign layer shared conceptually with BuyingInquiriesView. */
.selling-offers-view { padding: var(--ui-page-padding); background: var(--ui-bg); color: var(--ui-text); font-family: var(--ui-font-sans); }
h1, h2, h3, .product-row strong, .customer-main strong, .offer-summary strong,
.option-row strong, .product-token-row strong { color: var(--ui-text-strong); }
h1, h2 { font-family: var(--ui-font-display); }
.eyebrow { color: var(--ui-primary); }
.subtitle, .panel-head p, .section-title-row p, label, .list-meta, .product-row span,
.customer-main span, .offer-summary span, .option-row span, .product-token-row span, .muted,
.customer-list-title p, .send-feedback { color: var(--ui-text-muted); }
.error-box { border-color: color-mix(in srgb,var(--ui-danger) 30%,var(--ui-border)); background: var(--ui-danger-soft); color: var(--ui-danger); }
.panel, .message-mode-picker button, input, select, textarea, .checkbox-label, .option-row,
.product-row, .customer-row, .offer-card, .product-token-row, .caret-btn, .ghost-btn {
  border-color: var(--ui-border); background: var(--ui-surface); color: var(--ui-text);
}
.panel { border-radius: var(--ui-radius-lg); box-shadow: var(--ui-shadow-card); }
.panel-head, .section-block, .list-tools, .form-actions, .offer-detail, .customer-list-title { border-color: var(--ui-border); }
input:focus, select:focus, textarea:focus { border-color: var(--ui-primary); outline: 0; box-shadow: var(--ui-focus-ring); }
.message-mode-picker button.active { border-color: var(--ui-primary); background: var(--ui-primary-soft); box-shadow: inset 0 0 0 1px var(--ui-primary); }
.message-mode-picker span { color: var(--ui-text-muted); }
.checkbox-label span { color: var(--ui-text); }
.phone-preview { border-color: var(--ui-border); background: var(--ui-code-bg); color: var(--ui-code-text); }
.hint-box, .chat-state-toggle, .progress-pill { border-color: color-mix(in srgb,var(--ui-warning) 30%,var(--ui-border)); background: var(--ui-warning-soft); color: var(--ui-warning); }
.row-index, .status-chip.closed, .notify-pill { background: var(--ui-surface-muted); color: var(--ui-text-muted); }
.status-chip.open, .notify-pill.chatlens.sent, .wa-btn, .chat-state-toggle.existing { background: var(--ui-success-soft); color: var(--ui-success); border-color: color-mix(in srgb,var(--ui-success) 30%,var(--ui-border)); }
.notify-pill.sent, .link-btn { background: var(--ui-info-soft); color: var(--ui-info); }
.edit-pill, .edit-panel, .ghost-btn.emphasis { background: var(--ui-primary-soft); color: var(--ui-primary); border-color: color-mix(in srgb,var(--ui-primary) 25%,var(--ui-border)); }
.primary-btn, .chatlens-btn { background: var(--ui-primary); color: var(--ui-on-primary); border-color: var(--ui-primary); }
.primary-btn:hover, .chatlens-btn:hover { background: var(--ui-primary-hover); }
.link-btn.danger { background: var(--ui-danger-soft); color: var(--ui-danger); border-color: color-mix(in srgb,var(--ui-danger) 30%,var(--ui-border)); }
.send-feedback.queued { color: var(--ui-success); }
.send-feedback.failed { color: var(--ui-danger); }
.empty-note { color: var(--ui-text-subtle); }

</style>
