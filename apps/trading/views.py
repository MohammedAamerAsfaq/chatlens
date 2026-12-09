import json
import logging
import threading
from django.http import FileResponse
from django.db import connection as _db_conn, transaction
from django.db.models import Count, F, Max, Min, OuterRef, Prefetch, Q, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.dateparse import parse_datetime
from django.utils.timezone import now, make_aware, is_naive
from datetime import timedelta, date as _date, datetime as _datetime, time as _time
from rest_framework import viewsets, mixins, permissions, status
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.pagination import PageNumberPagination
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.tenancy.services.access import (
    default_company_for_user,
    company_for_whatsapp_account,
    scope_queryset_to_visible_accounts,
    scope_queryset_to_visible_companies,
    visible_accounts_queryset,
)
from apps.tenancy.api_permissions import ANY_MEMBER, CATALOG_READ_PERMISSIONS, CompanyPermissionRequired
from apps.tenancy.services.authorization import permission_scope
from .models import Product, ProductAlias, ProductAttribute, MessageClassification, Inquiry, InquiryProduct, SharedInquiryAction, NonInventoryProduct, NonInventoryProductMention, InquiryStatus, PromptConfig, PRODUCT_EXTRACTION_DEFAULT, INQUIRY_CLASSIFICATION_DEFAULT, INQUIRY_GATE_V2_DEFAULT, INQUIRY_EXTRACTION_V2_DEFAULT, INQUIRY_MATCH_DECISION_V2_DEFAULT, INVENTORY_UPDATE_DEFAULT, PRICE_LIST_FORMAT_DEFAULT, QTY_COST_UPDATE_DEFAULT, SALE_PRICE_UPDATE_DEFAULT, MATCH_VERIFICATION_DEFAULT, AgentCallLog, AiParsingLog, AiParseV2Log, BuyingInquiry, BuyingInquiryGroup, BuyingInquiryProduct, BuyingInquirySupplier, BuyingInquirySupplierSource, BuyingInquiryStatus, CampaignAudience, CampaignMessageMode, SupplierQuote, AutomationRule, AutomationRuleSource, AutomatedPriceCapture, InquiryForwardingExclusion, InquiryForwardingRule, InquiryForwardingTarget, SellingOffer, SellingOfferCustomer, SellingOfferCustomerSource, SellingOfferGroup, SellingOfferProduct, SellingOfferStatus
from .serializers import (
    ProductSerializer,
    ProductAliasSerializer,
    ProductAttributeSerializer,
    MessageClassificationSerializer,
    InquirySerializer,
    InquiryDetailSerializer,
    ManualInquirySerializer,
    InquiryProductSerializer,
    NonInventoryProductSerializer,
    NonInventoryProductMentionSerializer,
    AiParsingLogSerializer,
    AiParseV2LogSerializer,
    BuyingInquirySerializer,
    BuyingInquirySupplierSerializer,
    SupplierQuoteSerializer,
    SellingOfferCustomerSerializer,
    SellingOfferSerializer,
    AutomationRuleSerializer,
    AutomatedPriceCaptureSerializer,
    InquiryForwardingRuleSerializer,
)
from .services.inquiry_match_filter import MATCH_FILTER_ALL, MATCH_FILTERS, filter_inquiries_by_match
from .services import inquiry_sharing, inquiry_status
from .services.campaign_currency import clean_currency_settings, company_currency_settings, save_company_currency_settings
from .services.campaign_lists import (
    add_campaign_groups,
    apply_product_list,
    campaign_list_for,
    product_list_for,
    replace_flag,
    usable_member_ids,
)
from .services.product_cache import invalidate as invalidate_product_cache
from .services.product_search import search_products

logger = logging.getLogger(__name__)


def _sendable_campaign_group(user, company, group_id):
    from apps.whatsapp_bridge.models import WhatsAppGroup

    group = scope_queryset_to_visible_accounts(
        WhatsAppGroup.objects.select_related('account'), user, account_field='account',
    ).filter(pk=group_id).first()
    if not group or company_for_whatsapp_account(group.account) != company:
        raise ValidationError({'group_id': 'A visible group is required.'})
    if (
        not group.can_send
        or not group.account_is_participant
        or group.is_community
        or group.is_community_announcement
        or group.announce
    ):
        raise ValidationError({'group_id': 'Only sendable, participating non-announcement groups can be selected.'})
    return group


_CAMPAIGN_COPY_FIELDS = (
    'company_id', 'audience_type', 'message_mode', 'direct_message', 'image_asset_id',
    'header_template', 'product_line_template', 'footer_template', 'currency_settings',
)


def _duplicate_campaign(source, user, *, extra_fields, product_model, parent_field, product_fields, status):
    """Copies a buying/selling campaign (direct or group): message, image, templates,
    currency display and products. Recipients (suppliers, customers, groups) are
    deliberately left empty so the copy starts with no sent/clicked history; add them
    fresh on the copy."""
    model = type(source)
    fields = {name: getattr(source, name) for name in (*_CAMPAIGN_COPY_FIELDS, *extra_fields)}
    if hasattr(source, 'account_id'):
        fields['account_id'] = source.account_id
    with transaction.atomic():
        copy = model.objects.create(
            **fields, name=f'{source.name} (Copy)'[:255], status=status, created_by=user,
        )
        product_model.objects.bulk_create([
            product_model(**{parent_field: copy, 'product_id': row.product_id},
                          **{name: getattr(row, name) for name in product_fields})
            for row in source.products.all()
        ])
    return copy


def _campaign_currency_settings(value, previous):
    """A campaign's own currency display, or None to use the company's."""
    if value is None:
        return None
    return clean_currency_settings(value, previous=previous)


def _campaign_audience(value):
    audience = value or CampaignAudience.CONTACTS
    if audience not in CampaignAudience.values:
        raise ValidationError({'audience_type': 'Audience must be contacts or groups.'})
    return audience


def _campaign_message_mode(value):
    mode = value or CampaignMessageMode.FORMATTED
    if mode not in CampaignMessageMode.values:
        raise ValidationError({'message_mode': 'Message mode must be formatted or direct.'})
    return mode


def _campaign_image_response(campaign):
    """Stream a campaign's image to a signed-in member of its company."""
    asset = campaign.image_asset
    if not asset or not asset.file:
        raise NotFound('This campaign has no image.')
    try:
        handle = asset.file.open('rb')
    except FileNotFoundError:
        logger.error('Campaign image file missing | asset=%s path=%s', asset.pk, asset.file.name)
        raise NotFound('The image file is missing from the server.')
    response = FileResponse(handle, content_type=asset.mime_type)
    response['Cache-Control'] = 'private, max-age=86400'
    return response


def _campaign_image_asset(request, company):
    from apps.whatsapp_bridge.models import OutboundAsset

    asset_id = request.data.get('image_asset')
    if asset_id in (None, ''):
        return None
    try:
        asset = OutboundAsset.objects.filter(pk=asset_id, company=company).first()
    except (TypeError, ValueError):
        asset = None
    if not asset:
        raise ValidationError({'image_asset': 'Image was not found for this company.'})
    return asset


def _visible_account_or_none(user, account_id):
    if not account_id:
        return None
    return visible_accounts_queryset(user).filter(pk=account_id).first()


def _visible_product_or_none(user, product_id):
    if not product_id:
        return None
    return scope_queryset_to_visible_companies(
        Product.objects.all(),
        user,
        company_field='company',
    ).filter(pk=product_id).first()


def _visible_rule_queryset(user, qs=None):
    qs = qs if qs is not None else AutomationRule.objects.all()
    visible_account_ids = visible_accounts_queryset(user).values('pk')
    return qs.filter(
        Q(sources__contact__account__in=visible_account_ids) |
        Q(sources__group__account__in=visible_account_ids)
    ).distinct()


def _visible_inquiry_queryset(user, qs=None):
    qs = qs if qs is not None else Inquiry.objects.all()
    qs = scope_queryset_to_visible_companies(qs, user, company_field='company')
    return scope_queryset_to_visible_accounts(qs, user, account_field='account')


def _visible_inquiry_product_queryset(user, qs=None):
    qs = qs if qs is not None else InquiryProduct.objects.all()
    qs = scope_queryset_to_visible_companies(qs, user, company_field='company')
    return scope_queryset_to_visible_accounts(qs, user, account_field='account')


def _has_all_account_access(user):
    company = default_company_for_user(user)
    return bool(
        company
        and permission_scope(user, 'conversations.accounts.view', company) == 'all'
    )


def _visible_buying_inquiry_queryset(user, qs=None):
    """Scope campaigns by creator and recipient accounts, not a nullable account hint."""
    qs = qs if qs is not None else BuyingInquiry.objects.all()
    qs = scope_queryset_to_visible_companies(qs, user, company_field='company')
    if _has_all_account_access(user):
        return qs.distinct()
    visible_account_ids = visible_accounts_queryset(user).values('pk')
    return qs.filter(
        Q(created_by=user)
        | Q(account__in=visible_account_ids)
        | Q(suppliers__contact__account__in=visible_account_ids)
        | Q(groups__group__account__in=visible_account_ids)
    ).distinct()


def _visible_selling_offer_queryset(user, qs=None):
    """Keep drafts owned by the user and campaigns targeting visible accounts."""
    qs = qs if qs is not None else SellingOffer.objects.all()
    qs = scope_queryset_to_visible_companies(qs, user, company_field='company')
    if _has_all_account_access(user):
        return qs.distinct()
    visible_account_ids = visible_accounts_queryset(user).values('pk')
    return qs.filter(
        Q(created_by=user)
        | Q(customers__contact__account__in=visible_account_ids)
        | Q(groups__group__account__in=visible_account_ids)
    ).distinct()


def _parse_date_or_datetime_param(value, *, date_end_exclusive=False):
    if len(value) == 10:
        parsed_date = _date.fromisoformat(value)
        parsed_start = make_aware(_datetime.combine(parsed_date, _time.min))
        return parsed_start + timedelta(days=1) if date_end_exclusive else parsed_start

    parsed = parse_datetime(value)
    if parsed is not None:
        return make_aware(parsed) if is_naive(parsed) else parsed

    parsed_date = _date.fromisoformat(value)
    parsed_start = make_aware(_datetime.combine(parsed_date, _time.min))
    return parsed_start + timedelta(days=1) if date_end_exclusive else parsed_start


def _json_path_exists(field, path):
    """Postgres jsonb_path_exists(field, path) as a boolean expression (NULL counts as no)."""
    from django.db.models import BooleanField, Func, Value
    from django.db.models.functions import Coalesce
    return Coalesce(
        Func(F(field), Value(path), template='jsonb_path_exists(%(expressions)s::jsonpath)', output_field=BooleanField()),
        Value(False),
    )


def _resolve_date_range(request):
    """(start, end) timezone-aware datetimes for the requested date_from/date_to query
    params. Date-only values are inclusive on both ends. Defaults to "today" when
    neither is given — preserves the existing behavior for callers that don't pass them,
    e.g. the Trading Dashboard's stat chips, which must keep showing today-only numbers.
    """
    date_from = request.query_params.get('date_from')
    date_to   = request.query_params.get('date_to')

    if date_from:
        start = _parse_date_or_datetime_param(date_from)
    else:
        start = now().replace(hour=0, minute=0, second=0, microsecond=0)

    if date_to:
        end = _parse_date_or_datetime_param(date_to, date_end_exclusive=True)
    else:
        end = start + timedelta(days=1)

    return start, end


def _embed_product_in_background(product_id: int):
    """Fire-and-forget embedding after a product create/update — same pattern as live
    message embedding in ingestion_service.py. Never blocks the save request; a failure
    here (provider hiccup) is logged and otherwise invisible, never surfaced to the user
    editing the product, since the classification prompt still works off plain text
    regardless of whether this embedding exists yet."""
    try:
        from apps.message_intelligence.services.embedding_dispatch import enqueue_embedding
        if enqueue_embedding('product', product_id):
            return
    except Exception:
        logger.exception('Product embedding task enqueue failed | product_id=%s', product_id)
        return

    def _run():
        try:
            from apps.message_intelligence.services.embedding_service import embed_product
            embed_product(product_id)
        except Exception:
            logger.warning('Background product embedding failed for product_id=%s', product_id, exc_info=True)
        finally:
            _db_conn.close()

    threading.Thread(target=_run, daemon=True).start()


def _embed_products_batch_in_background(product_ids: list):
    """Same as _embed_product_in_background but for a batch (bulk import) — one
    background thread, one provider-side batch call, instead of N individual threads."""
    if not product_ids:
        return

    try:
        from apps.message_intelligence.services.embedding_dispatch import enqueue_embeddings
        if enqueue_embeddings('product', product_ids):
            return
    except Exception:
        logger.exception('Product embedding tasks enqueue failed | product_ids=%s', product_ids)
        return

    def _run():
        try:
            from apps.message_intelligence.services.embedding_service import embed_products_batch
            embed_products_batch(product_ids)
        except Exception:
            logger.warning('Background batch product embedding failed for %d product(s)', len(product_ids), exc_info=True)
        finally:
            _db_conn.close()

    threading.Thread(target=_run, daemon=True).start()


def _embed_alias_in_background(alias_id: int):
    """Same pattern as _embed_product_in_background, for a single new/edited alias."""
    try:
        from apps.message_intelligence.services.embedding_dispatch import enqueue_embedding
        if enqueue_embedding('product_alias', alias_id):
            return
    except Exception:
        logger.exception('Alias embedding task enqueue failed | alias_id=%s', alias_id)
        return

    def _run():
        try:
            from apps.message_intelligence.services.embedding_service import embed_product_alias
            embed_product_alias(alias_id)
        except Exception:
            logger.warning('Background alias embedding failed for alias_id=%s', alias_id, exc_info=True)
        finally:
            _db_conn.close()

    threading.Thread(target=_run, daemon=True).start()


def _embed_aliases_batch_in_background(alias_ids: list):
    """Same as _embed_alias_in_background but for a batch (bulk import)."""
    if not alias_ids:
        return

    try:
        from apps.message_intelligence.services.embedding_dispatch import enqueue_embeddings
        if enqueue_embeddings('product_alias', alias_ids):
            return
    except Exception:
        logger.exception('Alias embedding tasks enqueue failed | alias_ids=%s', alias_ids)
        return

    def _run():
        try:
            from apps.message_intelligence.services.embedding_service import embed_product_aliases_batch
            embed_product_aliases_batch(alias_ids)
        except Exception:
            logger.warning('Background batch alias embedding failed for %d alias(es)', len(alias_ids), exc_info=True)
        finally:
            _db_conn.close()

    threading.Thread(target=_run, daemon=True).start()


class ProductViewSet(viewsets.ModelViewSet):
    serializer_class   = ProductSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = CATALOG_READ_PERMISSIONS
    write_permission = 'trading.products.manage'

    def get_queryset(self):
        qs = scope_queryset_to_visible_companies(
            Product.objects.all().select_related('embedding').prefetch_related('alias_set__embedding', 'attribute_set'),
            self.request.user,
            company_field='company',
        )
        active = self.request.query_params.get('active')
        if active == 'true':
            qs = qs.filter(is_active=True)
        elif active == 'false':
            qs = qs.filter(is_active=False)
        return search_products(qs, self.request.query_params.get('search'))

    def perform_create(self, serializer):
        company = default_company_for_user(self.request.user)
        product = serializer.save(company=company)
        invalidate_product_cache()
        _embed_product_in_background(product.pk)

    def perform_update(self, serializer):
        product = serializer.save()
        invalidate_product_cache()
        _embed_product_in_background(product.pk)

    def perform_destroy(self, instance):
        instance.is_active = False
        instance.save(update_fields=['is_active', 'updated_at'])
        invalidate_product_cache()

    @action(detail=False, methods=['post'], url_path='parse-text')
    def parse_text(self, request):
        """Extract product names from free-form price list text using AI."""
        from apps.trading.models import PromptConfig, PRODUCT_EXTRACTION_DEFAULT

        text = (request.data.get('text') or '').strip()
        if not text:
            return Response({'error': 'text is required'}, status=status.HTTP_400_BAD_REQUEST)

        company = default_company_for_user(request.user)
        system_prompt = PromptConfig.get_body(
            PromptConfig.KEY_PRODUCT_EXTRACTION,
            PRODUCT_EXTRACTION_DEFAULT,
            company=company,
        )

        messages = [
            {'role': 'system', 'content': system_prompt},
            {'role': 'user',   'content': text},
        ]
        try:
            from apps.trading.services.agent_logger import call_agent
            raw = call_agent(
                PromptConfig.KEY_PRODUCT_EXTRACTION,
                messages,
                agent_config=PromptConfig.get_agent_config(PromptConfig.KEY_PRODUCT_EXTRACTION, company=company),
                prompt_key=PromptConfig.KEY_PRODUCT_EXTRACTION,
                company=company,
                temperature=0,
            )
            cleaned = raw.strip()
            if cleaned.startswith('```'):
                cleaned = cleaned.split('\n', 1)[-1].rsplit('```', 1)[0]
            products = json.loads(cleaned)
            if not isinstance(products, list):
                raise ValueError('AI did not return a list')
            return Response({'products': products})
        except Exception as exc:
            logger.exception('parse_text | failed')
            return Response({'error': str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path='bulk-create')
    def bulk_create(self, request):
        """Create multiple products; skips names that already exist (case-insensitive)."""
        items = request.data.get('products') or []
        created, skipped = [], []
        new_alias_ids = []
        for item in items:
            name = (item.get('name') or '').strip()
            if not name:
                continue
            if self.get_queryset().filter(name__iexact=name).exists():
                skipped.append(name)
                continue
            p = Product.objects.create(
                company=default_company_for_user(request.user),
                name=name,
                brand=(item.get('brand') or '').strip(),
                category=(item.get('category') or '').strip(),
                sku=(item.get('sku') or '').strip(),
            )
            seen = set()
            for raw in (item.get('aliases') or []):
                alias_text = (raw or '').strip()
                key = alias_text.lower()
                if not alias_text or key in seen:
                    continue
                seen.add(key)
                new_alias_ids.append(ProductAlias.objects.create(product=p, alias=alias_text).pk)
            created.append(ProductSerializer(p).data)
        if created:
            invalidate_product_cache()
            _embed_products_batch_in_background([p['id'] for p in created])
            _embed_aliases_batch_in_background(new_alias_ids)
        return Response({'created': created, 'skipped': skipped})

    @action(detail=True, methods=['get', 'post'], url_path='aliases')
    def aliases(self, request, pk=None):
        """List or add aliases for one product. Each addition gets its own embedding
        (see ProductAliasEmbedding) — this is the CRUD surface the frontend's alias
        chip input in the product form talks to; it's independent of the main
        product PATCH/PUT, so adding an alias never requires re-saving the product."""
        product = self.get_object()
        if request.method == 'GET':
            return Response(ProductAliasSerializer(product.alias_set.all(), many=True).data)

        alias_text = (request.data.get('alias') or '').strip()
        if not alias_text:
            return Response({'detail': 'alias is required'}, status=status.HTTP_400_BAD_REQUEST)
        if product.alias_set.filter(alias__iexact=alias_text).exists():
            return Response({'detail': 'This alias already exists for this product'}, status=status.HTTP_400_BAD_REQUEST)

        obj = ProductAlias.objects.create(product=product, alias=alias_text)
        invalidate_product_cache()
        _embed_alias_in_background(obj.pk)
        return Response(ProductAliasSerializer(obj).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['delete'], url_path=r'aliases/(?P<alias_id>\d+)')
    def delete_alias(self, request, pk=None, alias_id=None):
        product = self.get_object()
        deleted, _ = product.alias_set.filter(pk=alias_id).delete()
        if not deleted:
            return Response({'detail': 'Alias not found'}, status=status.HTTP_404_NOT_FOUND)
        invalidate_product_cache()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['get', 'post'], url_path='attributes')
    def attributes(self, request, pk=None):
        """List or add hot key/value attributes for one product — arbitrary per-product
        details (color, warranty, etc.) that don't warrant their own column on Product."""
        product = self.get_object()
        if request.method == 'GET':
            return Response(ProductAttributeSerializer(product.attribute_set.all(), many=True).data)

        key   = (request.data.get('key') or '').strip()
        value = (request.data.get('value') or '').strip()
        if not key:
            return Response({'detail': 'key is required'}, status=status.HTTP_400_BAD_REQUEST)
        if product.attribute_set.filter(key__iexact=key).exists():
            return Response({'detail': 'This key already exists for this product'}, status=status.HTTP_400_BAD_REQUEST)

        obj = ProductAttribute.objects.create(product=product, key=key, value=value)
        return Response(ProductAttributeSerializer(obj).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['patch', 'delete'], url_path=r'attributes/(?P<attribute_id>\d+)')
    def edit_attribute(self, request, pk=None, attribute_id=None):
        product = self.get_object()
        try:
            attr = product.attribute_set.get(pk=attribute_id)
        except ProductAttribute.DoesNotExist:
            return Response({'detail': 'Attribute not found'}, status=status.HTTP_404_NOT_FOUND)

        if request.method == 'DELETE':
            attr.delete()
            return Response(status=status.HTTP_204_NO_CONTENT)

        key   = request.data.get('key')
        value = request.data.get('value')
        update_fields = ['updated_at']
        if key is not None:
            key = key.strip()
            if not key:
                return Response({'detail': 'key cannot be empty'}, status=status.HTTP_400_BAD_REQUEST)
            if product.attribute_set.filter(key__iexact=key).exclude(pk=attr.pk).exists():
                return Response({'detail': 'This key already exists for this product'}, status=status.HTTP_400_BAD_REQUEST)
            attr.key = key
            update_fields.append('key')
        if value is not None:
            attr.value = value.strip()
            update_fields.append('value')
        attr.save(update_fields=update_fields)
        return Response(ProductAttributeSerializer(attr).data)

    @action(detail=False, methods=['post'], url_path='parse-inventory')
    def parse_inventory(self, request):
        """
        Send one or two free-form text blocks to the AI to extract inventory updates.
        cost_text: product names + qty + cost prices
        sale_text: product names + sale prices (optional)
        Returns [{product_id, canonical_name, qty, cost_price, sale_price, currency}].
        """
        cost_text = (request.data.get('cost_text') or '').strip()
        sale_text = (request.data.get('sale_text') or '').strip()

        if not cost_text and not sale_text:
            return Response({'error': 'Provide at least cost_text or sale_text.'}, status=status.HTTP_400_BAD_REQUEST)

        from apps.trading.services.product_cache import get_product_prompt_block
        from apps.trading.services.agent_logger import call_agent

        company = default_company_for_user(request.user)
        product_block = get_product_prompt_block(company=company)
        system_prompt = PromptConfig.get_body(
            PromptConfig.KEY_INVENTORY_UPDATE,
            INVENTORY_UPDATE_DEFAULT,
            company=company,
        ).replace('{product_block}', product_block)

        parts = []
        if cost_text:
            parts.append(f'STOCK & COST:\n{cost_text}')
        if sale_text:
            parts.append(f'SALE PRICE:\n{sale_text}')
        user_text = '\n---\n'.join(parts)

        try:
            raw = call_agent(
                PromptConfig.KEY_INVENTORY_UPDATE,
                [
                    {'role': 'system', 'content': system_prompt},
                    {'role': 'user',   'content': user_text},
                ],
                agent_config=PromptConfig.get_agent_config(PromptConfig.KEY_INVENTORY_UPDATE, company=company),
                prompt_key=PromptConfig.KEY_INVENTORY_UPDATE,
                company=company,
                temperature=0,
            )
            cleaned = raw.strip()
            if cleaned.startswith('```'):
                cleaned = cleaned.split('\n', 1)[-1].rsplit('```', 1)[0]
            items = json.loads(cleaned)
            if not isinstance(items, list):
                raise ValueError('AI did not return a list')
            return Response({'items': items})
        except Exception as exc:
            logger.exception('parse_inventory | failed')
            return Response({'error': str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['post'], url_path='bulk-update-inventory')
    def bulk_update_inventory(self, request):
        """
        Apply inventory updates: set qty, cost_price, sale_price, currency on matched products.
        Items with product_id are matched by PK; items without are matched by name (iexact).
        """
        items = request.data.get('items') or []
        updated, skipped = [], []

        for item in items:
            product_id = item.get('product_id')
            name       = (item.get('canonical_name') or '').strip()
            qty        = item.get('qty')
            cost_price = item.get('cost_price')
            sale_price = item.get('sale_price')
            currency   = (item.get('currency') or 'USD').strip()

            product = None
            if product_id:
                product = _visible_product_or_none(request.user, product_id)
            if not product and name:
                product = self.get_queryset().filter(name__iexact=name, is_active=True).first()

            if not product:
                skipped.append(name or str(product_id))
                continue

            update_fields = ['updated_at']
            if qty is not None:
                product.qty = int(qty)
                update_fields.append('qty')
            if cost_price is not None:
                product.cost_price = cost_price
                update_fields.append('cost_price')
            if sale_price is not None:
                product.sale_price = sale_price
                update_fields.append('sale_price')
            if currency:
                product.currency = currency
                update_fields.append('currency')

            product.save(update_fields=update_fields)
            updated.append(ProductSerializer(product).data)

        if updated:
            invalidate_product_cache()
        return Response({'updated': updated, 'skipped': skipped})

    @action(detail=False, methods=['get'], url_path='price-list')
    def price_list(self, request):
        """Return the current AI-formatted price list (empty body if never generated)."""
        from apps.trading.models import FormattedPriceList

        obj = FormattedPriceList.get_current(company=default_company_for_user(request.user))
        return Response({
            'body':         obj.body if obj else '',
            'generated_at': obj.generated_at.isoformat() if obj and obj.generated_at else None,
        })

    @action(detail=False, methods=['post'], url_path='regenerate-price-list')
    def regenerate_price_list(self, request):
        """Re-run the AI formatting prompt against the current in-stock, priced catalog."""
        from apps.trading.services.price_list_service import generate_price_list

        try:
            obj = generate_price_list(default_company_for_user(request.user))
        except Exception as exc:
            logger.exception('regenerate_price_list | failed')
            return Response({'error': str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response({
            'body':         obj.body,
            'generated_at': obj.generated_at.isoformat() if obj.generated_at else None,
        })

    @action(detail=False, methods=['get'], url_path='search-embeddings')
    def search_embeddings(self, request):
        """Embedding-based product search — multi-vector (product name + every alias,
        §6.8.1), so a query in any word order or phrasing can match. Two callers as of
        this writing: the trading dashboard's "Auto" match-fix button (only called
        client-side after a direct name/alias search over the loaded catalog comes up
        empty, and never applies a match on its own — just narrows candidates for a
        human to confirm) and the Products page's standalone "Smart Search" box (a
        dedicated search feature, not a matching aid). `top_k` defaults to 5 to match
        the original caller's behavior unchanged; pass a higher value for a fuller
        result list.
        """
        from apps.message_intelligence.services.embedding_service import find_similar_products

        query = request.query_params.get('q', '').strip()
        if not query:
            return Response({'results': []})

        try:
            top_k = int(request.query_params.get('top_k', 5))
        except (TypeError, ValueError):
            top_k = 5
        top_k = max(1, min(top_k, 20))

        try:
            hits = find_similar_products(query, top_k=top_k)
        except Exception as exc:
            logger.warning(f'search_embeddings | query={query!r} failed: {exc}')
            return Response({'detail': 'Embedding search unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        visible_product_ids = set(self.get_queryset().values_list('id', flat=True))
        results = [
            {'product': ProductSerializer(hit.product).data, 'distance': round(float(hit.distance), 4)}
            for hit in hits
            if hit.product_id in visible_product_ids
        ]
        return Response({'results': results})

    @action(detail=False, methods=['get'], url_path='search-v2-candidates')
    def search_v2_candidates(self, request):
        """Diagnostic search that uses the same candidate retrieval and attribute
        reranking path as V2 pass 2 candidate selection.
        """
        import json
        from apps.trading.services.classification_service import _find_v2_candidates
        from apps.tenancy.services.access import default_company_for_user

        query = request.query_params.get('q', '').strip()
        if not query:
            return Response({'results': []})

        brand = request.query_params.get('brand', '').strip()
        try:
            top_k = int(request.query_params.get('top_k', 10))
        except (TypeError, ValueError):
            top_k = 10
        top_k = max(1, min(top_k, 20))

        raw_attributes = request.query_params.get('attributes', '').strip()
        attributes = {}
        if raw_attributes:
            try:
                parsed = json.loads(raw_attributes)
            except json.JSONDecodeError as exc:
                return Response({'detail': f'attributes must be valid JSON: {exc}'}, status=status.HTTP_400_BAD_REQUEST)
            if not isinstance(parsed, dict):
                return Response({'detail': 'attributes must be a JSON object'}, status=status.HTTP_400_BAD_REQUEST)
            attributes = parsed

        try:
            candidates = _find_v2_candidates(
                query,
                default_company_for_user(request.user),
                top_k=top_k,
                brand=brand,
                attributes=attributes,
            )
        except Exception as exc:
            logger.warning('search_v2_candidates | query=%r failed: %s', query, exc)
            return Response({'detail': 'V2 candidate search unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        return Response({
            'query': query,
            'brand': brand,
            'attributes': attributes,
            'results': candidates,
        })

    @action(detail=False, methods=['get'], url_path='embedding-status')
    def embedding_status(self, request):
        """Counts of embedded vs. missing for products and their aliases — the only
        durable signal for a background embedding job that failed (a provider hiccup,
        rate limit, etc.). Those failures only ever land in a console warning with
        nothing persisted, so "missing an embedding" is itself the record; this and
        backfill-embeddings below are how that gets noticed and fixed instead of
        silently sitting broken forever."""
        from apps.message_intelligence.models import ProductEmbedding, ProductAliasEmbedding

        visible_products = scope_queryset_to_visible_companies(
            Product.objects.filter(is_active=True),
            request.user,
            company_field='company',
        )
        visible_aliases = scope_queryset_to_visible_companies(
            ProductAlias.objects.filter(product__is_active=True),
            request.user,
            company_field='product__company',
        )

        product_total = visible_products.count()
        product_embedded = ProductEmbedding.objects.filter(
            product__in=visible_products, embedding__isnull=False,
        ).count()

        alias_total = visible_aliases.count()
        alias_embedded = ProductAliasEmbedding.objects.filter(
            alias__in=visible_aliases, embedding__isnull=False,
        ).count()

        return Response({
            'products': {'total': product_total, 'embedded': product_embedded, 'missing': product_total - product_embedded},
            'aliases':  {'total': alias_total, 'embedded': alias_embedded, 'missing': alias_total - alias_embedded},
        })

    @action(detail=False, methods=['post'], url_path='backfill-embeddings')
    def backfill_embeddings(self, request):
        """Re-attempt embedding for every active product/alias that doesn't have one yet.
        Synchronous (not fire-and-forget) — this is an explicit, user-initiated action on
        a small catalog, so it's more useful to wait a second and report real counts than
        to say "queued" and leave the same invisibility problem this exists to fix."""
        from apps.message_intelligence.services.embedding_service import (
            embed_products_batch, embed_product_aliases_batch,
        )
        from apps.message_intelligence.models import ProductEmbedding, ProductAliasEmbedding

        visible_products = scope_queryset_to_visible_companies(
            Product.objects.filter(is_active=True),
            request.user,
            company_field='company',
        )
        visible_aliases = scope_queryset_to_visible_companies(
            ProductAlias.objects.filter(product__is_active=True),
            request.user,
            company_field='product__company',
        )

        missing_product_ids = list(
            visible_products
            .exclude(id__in=ProductEmbedding.objects.filter(embedding__isnull=False).values('product_id'))
            .values_list('id', flat=True)
        )
        missing_alias_ids = list(
            visible_aliases
            .exclude(id__in=ProductAliasEmbedding.objects.filter(embedding__isnull=False).values('alias_id'))
            .values_list('id', flat=True)
        )

        product_result = embed_products_batch(missing_product_ids) if missing_product_ids else \
            {'total': 0, 'embedded': 0, 'skipped': 0, 'errors': 0}
        alias_result = embed_product_aliases_batch(missing_alias_ids) if missing_alias_ids else \
            {'total': 0, 'embedded': 0, 'skipped': 0, 'errors': 0}

        return Response({'products': product_result, 'aliases': alias_result})

    @action(detail=True, methods=['get'], url_path='search-inquiry-mentions')
    def search_inquiry_mentions(self, request, pk=None):
        """Candidate alias text for this product, mined from inquiry mentions, split
        into two tiers:

        'confirmed' — distinct raw text from InquiryProduct rows already mapped
        directly to this product (classification already resolved them here), ranked
        by how often each phrasing recurred. No embedding needed; always available
        as long as this product has inquiry history.

        'similar' — InquiryProduct rows never mapped to any product at all, ranked by
        cosine distance to this product's own embedding. InquiryProduct.embedding is
        only ever populated for unmapped rows (mapped rows reuse the product/alias
        embedding instead — see backfill-embeddings on InquiryProductViewSet), so
        this tier is genuinely "text nobody has linked to a product yet, but reads
        similar to this one" — it starts empty until unmapped mentions exist.

        Neither tier is auto-added as an alias — a close phrase isn't always actually
        this exact SKU, so a human reviews and picks."""
        product = self.get_object()
        limit = min(max(int(request.query_params.get('limit') or 20), 1), 50)
        existing_aliases = {a.lower() for a in product.alias_set.values_list('alias', flat=True)}
        product_name = (product.name or '').strip().lower()

        def is_candidate(text):
            text = (text or '').strip()
            key = text.lower()
            return text if text and key != product_name and key not in existing_aliases else None

        confirmed_counts = {}
        for canonical, original in InquiryProduct.objects.filter(product=product).values_list('canonical_name', 'original_text'):
            text = is_candidate(canonical or original)
            if not text:
                continue
            key = text.lower()
            entry = confirmed_counts.setdefault(key, {'text': text, 'occurrences': 0})
            entry['occurrences'] += 1
        confirmed = sorted(confirmed_counts.values(), key=lambda r: -r['occurrences'])[:limit]

        similar = []
        similar_available = True
        with _db_conn.cursor() as cursor:
            cursor.execute(
                'SELECT 1 FROM product_embedding WHERE product_id = %(product_id)s AND embedding IS NOT NULL',
                {'product_id': product.pk},
            )
            if not cursor.fetchone():
                similar_available = False
            else:
                try:
                    cursor.execute(
                        """
                        SELECT COALESCE(NULLIF(ip.canonical_name, ''), ip.original_text) AS text,
                               (ip.embedding <=> (SELECT embedding FROM product_embedding WHERE product_id = %(product_id)s)) AS distance
                        FROM trading_inquiry_product ip
                        WHERE ip.company_id = %(company_id)s
                          AND ip.product_id IS NULL
                          AND ip.embedding IS NOT NULL
                        ORDER BY distance ASC
                        LIMIT %(fetch_limit)s
                        """,
                        {'product_id': product.pk, 'company_id': product.company_id, 'fetch_limit': limit * 5},
                    )
                    rows = cursor.fetchall()
                except Exception as exc:
                    logger.exception('search_inquiry_mentions | product_id=%s failed', product.pk)
                    return Response({'detail': f'Embedding search unavailable: {exc}'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

                by_text = {}
                for text, distance in rows:
                    text = is_candidate(text)
                    if not text:
                        continue
                    key = text.lower()
                    entry = by_text.get(key)
                    if entry is None:
                        by_text[key] = {'text': text, 'distance': float(distance), 'occurrences': 1}
                    else:
                        entry['occurrences'] += 1
                        entry['distance'] = min(entry['distance'], float(distance))
                similar = sorted(by_text.values(), key=lambda r: r['distance'])[:limit]
                for r in similar:
                    r['distance'] = round(r['distance'], 4)

        return Response({'confirmed': confirmed, 'similar': similar, 'similar_available': similar_available})

    @action(detail=False, methods=['get'], url_path='stats')
    def stats(self, request):
        start, end = _resolve_date_range(request)
        account_id = request.query_params.get('account')

        qs = _visible_inquiry_queryset(
            request.user,
            Inquiry.objects.filter(first_seen_at__gte=start, first_seen_at__lt=end),
        )
        if account_id:
            visible_account = _visible_account_or_none(request.user, account_id)
            qs = qs.filter(account=visible_account) if visible_account else qs.none()

        product_ids = list(
            scope_queryset_to_visible_companies(
                Product.objects.filter(is_active=True),
                request.user,
                company_field='company',
            ).values_list('id', 'name', 'brand')
        )
        results = []
        for pk, name, brand in product_ids:
            wtb = qs.filter(inquiry_type='buy',
                            products__contains=[{'product_id': pk}]).count()
            wts = qs.filter(inquiry_type='sell',
                            products__contains=[{'product_id': pk}]).count()
            deals = qs.filter(status=InquiryStatus.DEAL_DONE,
                              products__contains=[{'product_id': pk}]).count()
            if wtb + wts + deals:
                results.append({
                    'product_id': pk,
                    'name': f'{brand} {name}'.strip(),
                    'wtb': wtb,
                    'wts': wts,
                    'deals': deals,
                })
        results.sort(key=lambda r: -(r['wtb'] + r['wts']))
        return Response(results)


class InquiryViewSet(viewsets.GenericViewSet,
                     mixins.ListModelMixin,
                     mixins.RetrieveModelMixin,
                     mixins.UpdateModelMixin):
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]

    def permission_code_for(self, request):
        return (
            'trading.inquiries.update'
            if request.method not in permissions.SAFE_METHODS
            else 'trading.board.view'
        )

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return InquiryDetailSerializer
        return InquirySerializer

    # Actions a recipient may take on an inquiry shared with them. Everything else
    # (matching, rating, product lines, market parties) stays with the owner.
    SHARED_ACTIONS = {'partial_update', 'shared_direct_chat'}

    def get_queryset(self):
        base = Inquiry.objects.select_related('account', 'contact').prefetch_related('contact__role_tags').order_by('-first_seen_at')
        qs = _visible_inquiry_queryset(self.request.user, base)
        if self.action in self.SHARED_ACTIONS:
            shared = inquiry_sharing.shared_inquiry_queryset(
                self.request.user, default_company_for_user(self.request.user), Inquiry.objects.all(),
            )
            qs = base.filter(Q(pk__in=qs.values('pk')) | Q(pk__in=shared.values('pk')))
        p = self.request.query_params

        if account_id := p.get('account'):
            visible_account = _visible_account_or_none(self.request.user, account_id)
            qs = qs.filter(account=visible_account) if visible_account else qs.none()
        if status := p.get('status'):
            qs = qs.filter(status=status)
        if inquiry_type := p.get('type'):
            qs = qs.filter(inquiry_type=inquiry_type)
        if source := p.get('source'):
            qs = qs.filter(source_type=source)
        if date := p.get('date'):
            try:
                from datetime import date as dt
                d = dt.fromisoformat(date)
                qs = qs.filter(first_seen_at__date=d)
            except ValueError:
                pass

        return qs

    def _is_own(self, inquiry):
        return _visible_inquiry_queryset(self.request.user, Inquiry.objects.filter(pk=inquiry.pk)).exists()

    def partial_update(self, request, *args, **kwargs):
        inquiry = self.get_object()
        status_val = request.data.get('status')
        remarks    = request.data.get('remarks')
        rating     = request.data.get('classification_rating')

        if not self._is_own(inquiry):
            return self._update_shared(inquiry, status_val, remarks, rating)

        update_fields = ['updated_at']
        if rating is not None:
            try:
                rating = int(rating)
            except (TypeError, ValueError):
                return Response({'detail': 'classification_rating must be an integer 1-5'}, status=status.HTTP_400_BAD_REQUEST)
            if rating not in (1, 2, 3, 4, 5):
                return Response({'detail': 'classification_rating must be an integer 1-5'}, status=status.HTTP_400_BAD_REQUEST)
            inquiry.classification_rating = rating
            update_fields.append('classification_rating')

        with transaction.atomic():
            if status_val:
                # Status (with its remarks) goes through the status service so the change
                # is recorded with who made it.
                try:
                    inquiry_status.set_status(inquiry, status_val, user=request.user, remarks=remarks)
                except inquiry_status.InquiryStatusError as exc:
                    return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            elif remarks is not None:
                inquiry.remarks = remarks
                update_fields.append('remarks')
            if len(update_fields) > 1:
                inquiry.save(update_fields=update_fields)
        return Response(InquiryDetailSerializer(inquiry).data)

    def update(self, request, *args, **kwargs):
        # Full PUT would write status through the serializer and skip the status
        # history; every client uses PATCH.
        if not kwargs.get('partial'):
            return Response(
                {'detail': 'Use PATCH to update an inquiry.'}, status=status.HTTP_405_METHOD_NOT_ALLOWED,
            )
        return super().update(request, *args, **kwargs)

    @action(detail=True, methods=['get'], url_path='status-history')
    def status_history(self, request, pk=None):
        """Every change to this inquiry's status: who, from, to, remarks, when."""
        return Response({'results': inquiry_status.status_history(self.get_object())})

    def _update_shared(self, inquiry, status_val, remarks, rating):
        # A recipient's action is theirs alone: recorded on SharedInquiryAction, never on
        # the inquiry, so the owner's status and other recipients' are untouched.
        if rating is not None:
            return Response(
                {'detail': 'Only the inquiry owner can rate its classification.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if status_val is None and remarks is None:
            return Response({'detail': 'Provide status or remarks.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            inquiry_sharing.record_shared_action(inquiry, self.request.user, status=status_val or None, remarks=remarks)
        except inquiry_sharing.SharingError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        company = default_company_for_user(self.request.user)
        inquiry_sharing.attach_viewer_context([inquiry], self.request.user, company, {inquiry.pk})
        return Response(InquirySerializer(inquiry).data)

    @action(detail=True, methods=['get', 'post'], url_path='shares')
    def shares(self, request, pk=None):
        """Who this inquiry is shared with. POST {recipient_ids: [...]} sets the individual
        shares to exactly that list; shares from a 'share all' rule are reported, not changed."""
        inquiry = self.get_object()
        if request.method == 'GET':
            return Response(inquiry_sharing.inquiry_shares(inquiry, request.user))
        try:
            data = inquiry_sharing.set_inquiry_shares(inquiry, request.user, request.data.get('recipient_ids'))
        except inquiry_sharing.SharingError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(data)

    @action(detail=True, methods=['post'], url_path='shared-direct-chat')
    def shared_direct_chat(self, request, pk=None):
        """A recipient's own 1:1 chat with a shared inquiry's contact, on their account."""
        from apps.api.serializers import ChatSerializer

        inquiry = self.get_object()
        if self._is_own(inquiry):
            return Response(
                {'detail': 'This inquiry is your own; open its direct chat normally.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        account = _visible_account_or_none(request.user, request.data.get('account'))
        if not account:
            return Response({'detail': 'Choose one of your own WhatsApp accounts.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            chat = inquiry_sharing.recipient_direct_chat(inquiry, account)
        except inquiry_sharing.SharingError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(ChatSerializer(chat, context={'request': request}).data)

    @action(detail=False, methods=['post'], url_path='manual')
    def manual(self, request):
        from apps.trading.services.manual_inquiries import create_manual_inquiry

        company = default_company_for_user(request.user)
        serializer = ManualInquirySerializer(data=request.data, context={'request': request, 'company': company})
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            inquiry = create_manual_inquiry(company=company, validated_data=serializer.validated_data)
            inquiry_status.record_initial_status(inquiry, user=request.user)
        return Response(InquiryDetailSerializer(inquiry).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='product-lines')
    def product_lines(self, request, pk=None):
        inquiry = self.get_object()
        products = inquiry.products or []
        trace_rows = {
            row.source_product_index: row
            for row in inquiry.tracked_products.select_related('product').all()
            if row.source_product_index is not None
        }
        non_inventory_mentions = {
            row.source_product_index: row
            for row in inquiry.non_inventory_mentions.select_related('non_inventory_product').all()
            if row.source_product_index is not None
        }

        rows = []
        for index, line in enumerate(products):
            if not isinstance(line, dict):
                rows.append({
                    'index': index,
                    'valid': False,
                    'error': 'Product line is not an object.',
                    'raw': line,
                })
                continue

            product = None
            product_id = line.get('product_id')
            if product_id:
                product = Product.objects.filter(pk=product_id, company=inquiry.company).first()
            if not product and line.get('canonical_name'):
                product = Product.objects.filter(
                    company=inquiry.company,
                    is_active=True,
                    name__iexact=str(line.get('canonical_name')).strip(),
                ).first()

            trace = trace_rows.get(index)
            non_inventory_mention = non_inventory_mentions.get(index)
            rows.append({
                'index': index,
                'valid': True,
                'canonical_name': line.get('canonical_name') or '',
                'brand': line.get('brand') or '',
                'attributes': line.get('attributes') or {},
                'quantity': line.get('quantity'),
                'price': line.get('price'),
                'currency': line.get('currency') or '',
                'match_type': line.get('match_type') or '',
                'product_id': product.pk if product else None,
                'product_name': f'{product.brand} {product.name}'.strip() if product else '',
                'has_inventory_mapping': bool(product),
                'inquiry_product_id': trace.pk if trace else None,
                'decision_status': trace.decision_status if trace else '',
                'match_status': trace.match_status if trace else '',
                'can_create_product': not product and trace is None,
                'non_inventory_product_id': (
                    non_inventory_mention.non_inventory_product_id
                    if non_inventory_mention else None
                ),
                'non_inventory_product_name': (
                    non_inventory_mention.non_inventory_product.canonical_name
                    if non_inventory_mention else ''
                ),
                'non_inventory_mention_id': non_inventory_mention.pk if non_inventory_mention else None,
                'can_track_non_inventory': bool(not product and non_inventory_mention is None),
            })

        return Response({
            'inquiry': InquiryDetailSerializer(inquiry).data,
            'products': rows,
        })

    @action(detail=True, methods=['post'], url_path=r'product-lines/(?P<line_index>[^/.]+)/create-product')
    def create_product_from_line(self, request, pk=None, line_index=None):
        inquiry = self.get_object()
        try:
            from apps.trading.services.inquiry_product_service import create_manual_product_from_inquiry_line
            product, trace = create_manual_product_from_inquiry_line(
                inquiry,
                int(line_index),
                created_by=request.user,
                overrides={
                    'name': request.data.get('name'),
                    'brand': request.data.get('brand'),
                    'category': request.data.get('category'),
                    'sku': request.data.get('sku'),
                    'currency': request.data.get('currency'),
                },
            )
            invalidate_product_cache()
            _embed_product_in_background(product.pk)
        except Exception as exc:
            logger.exception(
                'InquiryViewSet.create_product_from_line | failed | inquiry_id=%s | index=%s',
                inquiry.pk,
                line_index,
            )
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        inquiry.refresh_from_db()
        return Response({
            'product': ProductSerializer(product).data,
            'inquiry_product': InquiryProductSerializer(trace).data,
            'inquiry': InquiryDetailSerializer(inquiry).data,
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path=r'product-lines/(?P<line_index>[^/.]+)/create-inquiry')
    def create_inquiry_product_from_line(self, request, pk=None, line_index=None):
        inquiry = self.get_object()
        try:
            from apps.trading.services.inquiry_product_service import create_manual_inquiry_product_from_matched_line
            trace = create_manual_inquiry_product_from_matched_line(
                inquiry,
                int(line_index),
                created_by=request.user,
            )
        except Exception as exc:
            logger.exception(
                'InquiryViewSet.create_inquiry_product_from_line | failed | inquiry_id=%s | index=%s',
                inquiry.pk,
                line_index,
            )
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        inquiry.refresh_from_db()
        return Response({
            'inquiry_product': InquiryProductSerializer(trace).data,
            'inquiry': InquiryDetailSerializer(inquiry).data,
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path=r'product-lines/(?P<line_index>[^/.]+)/track-non-inventory')
    def track_non_inventory_from_line(self, request, pk=None, line_index=None):
        inquiry = self.get_object()
        products = inquiry.products or []
        try:
            line_index_int = int(line_index)
            line = products[line_index_int]
        except (TypeError, ValueError, IndexError):
            return Response({'detail': 'Invalid product line index.'}, status=status.HTTP_400_BAD_REQUEST)

        if not isinstance(line, dict):
            return Response({'detail': 'Product line is not an object.'}, status=status.HTTP_400_BAD_REQUEST)

        product_id = line.get('product_id')
        if product_id and Product.objects.filter(pk=product_id, company=inquiry.company).exists():
            return Response({'detail': 'This line is already mapped to inventory.'}, status=status.HTTP_400_BAD_REQUEST)
        canonical_name = str(line.get('canonical_name') or '').strip()
        if canonical_name and Product.objects.filter(
            company=inquiry.company,
            is_active=True,
            name__iexact=canonical_name,
        ).exists():
            return Response({'detail': 'This line already resolves to an inventory product.'}, status=status.HTTP_400_BAD_REQUEST)

        trace = inquiry.tracked_products.filter(source_product_index=line_index_int).first()
        try:
            from apps.trading.services.non_inventory_product_service import resolve_unmatched_inquiry_product
            non_inventory_product, mention = resolve_unmatched_inquiry_product(
                inquiry=inquiry,
                line={**line, 'source_product_index': line_index_int},
                inquiry_product=trace,
                match_reason=(
                    f'Manually tracked as non-inventory from inquiry line by '
                    f'{getattr(request.user, "username", "") or "user"}.'
                ),
            )
        except Exception as exc:
            logger.exception(
                'InquiryViewSet.track_non_inventory_from_line | failed | inquiry_id=%s | index=%s',
                inquiry.pk,
                line_index,
            )
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        inquiry.refresh_from_db()
        return Response({
            'non_inventory_product': NonInventoryProductSerializer(non_inventory_product).data,
            'non_inventory_mention': NonInventoryProductMentionSerializer(mention).data,
            'inquiry': InquiryDetailSerializer(inquiry).data,
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='correct-match')
    def correct_match(self, request, pk=None):
        """Manually override the AI's product match for one line item — for when a
        'closest match only' pick was actually exact. `products` is a plain JSONField
        list with no per-item id, so the frontend addresses a line by its array index.
        """
        inquiry = self.get_object()
        index = request.data.get('index')
        product_id = request.data.get('product_id')
        if index is None or product_id is None:
            return Response({'detail': 'index and product_id are required'}, status=status.HTTP_400_BAD_REQUEST)

        products = inquiry.products or []
        try:
            index = int(index)
            line = products[index]
        except (ValueError, TypeError, IndexError):
            return Response({'detail': 'invalid index'}, status=status.HTTP_400_BAD_REQUEST)

        product = _visible_product_or_none(request.user, product_id)
        if not product:
            return Response({'detail': 'product not found'}, status=status.HTTP_400_BAD_REQUEST)

        line['product_id'] = product.id
        line['match_type'] = 'exact'
        line['manually_corrected'] = True
        inquiry.products = products
        inquiry.save(update_fields=['products', 'updated_at'])
        return Response(InquiryDetailSerializer(inquiry).data)

    @action(detail=True, methods=['post'], url_path='verify-match')
    def verify_match(self, request, pk=None):
        """Manually ask the configured AI agent to audit one stock suggestion.

        This is intentionally read-only: it reports whether the shown stock suggestion
        matches the original message and AI summary, but never silently changes the
        stored inquiry product match.
        """
        inquiry = self.get_object()
        index = request.data.get('index')
        if index is None:
            return Response({'detail': 'index is required'}, status=status.HTTP_400_BAD_REQUEST)

        products = inquiry.products or []
        try:
            index = int(index)
            line = products[index]
        except (ValueError, TypeError, IndexError):
            return Response({'detail': 'invalid index'}, status=status.HTTP_400_BAD_REQUEST)
        if not isinstance(line, dict):
            return Response({'detail': 'invalid product line'}, status=status.HTTP_400_BAD_REQUEST)

        product_id = line.get('product_id')
        if not product_id:
            return Response({'detail': 'product line has no stock suggestion'}, status=status.HTTP_400_BAD_REQUEST)
        product = _visible_product_or_none(request.user, product_id)
        if not product:
            return Response({'detail': 'product not found'}, status=status.HTTP_400_BAD_REQUEST)
        if inquiry.company_id and product.company_id != inquiry.company_id:
            return Response({'detail': 'product does not belong to this inquiry company'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            from apps.trading.services.match_verification_service import verify_inquiry_match
            result = verify_inquiry_match(inquiry, line, product)
        except Exception:
            logger.exception(
                'InquiryViewSet.verify_match | failed | inquiry_id=%s | index=%s | product_id=%s',
                inquiry.pk,
                index,
                product_id,
            )
            return Response({'detail': 'match verification failed'}, status=status.HTTP_502_BAD_GATEWAY)

        return Response(result)

    @action(detail=True, methods=['get'], url_path='market-parties')
    def market_parties(self, request, pk=None):
        """Opposite-side market parties for each product in this inquiry.

        market_source=inventory uses mapped InquiryProduct rows.
        market_source=non_inventory uses NonInventoryProductMention rows for lines that
        were tracked as non-inventory products. Both modes are read-only and
        company-scoped, so this popup cannot create cross-tenant links.
        """
        inquiry = self.get_object()
        opposite_type = 'sell' if inquiry.inquiry_type == 'buy' else 'buy'
        action_label = 'selling' if opposite_type == 'sell' else 'asking'
        limit = min(max(int(request.query_params.get('limit') or 25), 1), 100)
        source = request.query_params.get('market_source') or 'inventory'
        if source not in {'inventory', 'non_inventory'}:
            return Response(
                {'detail': 'market_source must be "inventory" or "non_inventory".'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        method = request.query_params.get('market_method') or 'exact'
        if method not in {'exact', 'text', 'embedding'}:
            return Response(
                {'detail': 'market_method must be "exact", "text", or "embedding".'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        trace_by_index = {
            row.source_product_index: row
            for row in inquiry.tracked_products.select_related('product')
            if row.source_product_index is not None
        }
        non_inventory_by_index = {
            row.source_product_index: row
            for row in inquiry.non_inventory_mentions.select_related('non_inventory_product')
            if row.source_product_index is not None
        }

        def line_search_text(line):
            return str(
                line.get('canonical_name')
                or line.get('raw_text')
                or line.get('raw')
                or ''
            ).strip()

        def text_filter_for(fields, query_text):
            q = Q()
            if query_text:
                for field in fields:
                    q |= Q(**{f'{field}__icontains': query_text})
                tokens = [
                    token for token in query_text.replace('/', ' ').replace('-', ' ').split()
                    if len(token) >= 3
                ][:8]
                token_q = Q()
                for token in tokens:
                    per_token = Q()
                    for field in fields:
                        per_token |= Q(**{f'{field}__icontains': token})
                    token_q &= per_token
                q |= token_q
            return q

        def source_chat_name(message):
            if not message or not message.chat:
                return ''
            return message.chat.name or message.chat.wa_chat_id

        def inventory_party(row, distance=None):
            contact = row.contact
            message = row.source_message
            return {
                'source': 'inventory',
                'inquiry_product_id': row.pk,
                'non_inventory_mention_id': None,
                'inquiry_id': row.inquiry_id,
                'contact_id': row.contact_id,
                'contact_name': (
                    contact.display_name
                    or contact.push_name
                    or contact.phone_number
                    or contact.wa_contact_id
                ),
                'contact_phone': contact.phone_number or '',
                'account_id': row.account_id,
                'account_name': row.account.display_name if row.account else '',
                'quantity': row.quantity,
                'price': row.price,
                'currency': row.currency or '',
                'original_text': row.original_text or row.canonical_name,
                'first_seen_at': row.first_seen_at,
                'source_chat_id': message.chat_id if message else None,
                'source_message_id': message.id if message else None,
                'source_message_time': message.message_time if message else None,
                'source_chat_name': source_chat_name(message),
                'distance': round(float(distance), 4) if distance is not None else None,
            }

        def non_inventory_party(row, distance=None):
            contact = row.contact
            message = row.source_message
            return {
                'source': 'non_inventory',
                'inquiry_product_id': row.inquiry_product_id,
                'non_inventory_mention_id': row.pk,
                'inquiry_id': row.inquiry_id,
                'contact_id': row.contact_id,
                'contact_name': (
                    contact.display_name
                    or contact.push_name
                    or contact.phone_number
                    or contact.wa_contact_id
                ),
                'contact_phone': contact.phone_number or '',
                'account_id': row.account_id,
                'account_name': row.account.display_name if row.account else '',
                'quantity': row.quantity,
                'price': row.price,
                'currency': row.currency or '',
                'original_text': row.raw_text or row.canonical_name_from_ai,
                'first_seen_at': row.message_time or row.created_at,
                'source_chat_id': message.chat_id if message else None,
                'source_message_id': message.id if message else None,
                'source_message_time': message.message_time if message else None,
                'source_chat_name': source_chat_name(message),
                'distance': round(float(distance), 4) if distance is not None else None,
            }

        products = []
        for index, line in enumerate(inquiry.products or []):
            if not isinstance(line, dict):
                continue

            parties = []
            seen_contacts = set()
            product_id = None
            product_name = ''
            message_text = ''
            query_text = line_search_text(line)

            if source == 'inventory':
                trace = trace_by_index.get(index)
                inventory_product_id = line.get('product_id') or (trace.product_id if trace else None)
                product = None
                if inventory_product_id:
                    product = Product.objects.filter(pk=inventory_product_id, company=inquiry.company).first()
                if method == 'exact' and not product:
                    message_text = 'No inventory mapping available for this product line.'
                else:
                    if product:
                        product_id = product.pk
                        product_name = f'{product.brand} {product.name}'.strip()

                    if method == 'exact':
                        rows = (
                            InquiryProduct.objects
                            .filter(
                                company=inquiry.company,
                                product=product,
                                inquiry_type=opposite_type,
                                contact__isnull=False,
                            )
                            .exclude(inquiry=inquiry)
                            .select_related('account', 'contact', 'source_message', 'source_message__chat')
                            .order_by('-first_seen_at', '-id')
                        )
                        if inquiry.contact_id:
                            rows = rows.exclude(contact_id=inquiry.contact_id)
                        row_distances = {}
                    elif method == 'text':
                        rows = (
                            InquiryProduct.objects
                            .filter(
                                company=inquiry.company,
                                inquiry_type=opposite_type,
                                contact__isnull=False,
                            )
                            .exclude(inquiry=inquiry)
                            .filter(text_filter_for(
                                ['canonical_name', 'normalized_name', 'original_text', 'product__name', 'product__brand'],
                                query_text,
                            ))
                            .select_related('account', 'contact', 'source_message', 'source_message__chat')
                            .order_by('-first_seen_at', '-id')
                        )
                        if inquiry.contact_id:
                            rows = rows.exclude(contact_id=inquiry.contact_id)
                        row_distances = {}
                    else:
                        try:
                            from pgvector import Vector
                            from apps.ai_providers.manager import ai_manager
                            query_vec_text = Vector(
                                ai_manager.embed(query_text, company=inquiry.company)
                            ).to_text()
                            with _db_conn.cursor() as cursor:
                                cursor.execute(
                                    """
                                    WITH scored AS (
                                        SELECT ip.id AS inquiry_product_id, (pe.embedding <=> %(qv)s::vector) AS distance
                                        FROM trading_inquiry_product ip
                                        JOIN product_embedding pe ON pe.product_id = ip.product_id
                                        WHERE ip.company_id = %(company_id)s
                                          AND ip.inquiry_type = %(opposite_type)s
                                          AND ip.contact_id IS NOT NULL
                                          AND ip.inquiry_id <> %(inquiry_id)s
                                          AND (%(contact_id)s IS NULL OR ip.contact_id <> %(contact_id)s)
                                          AND ip.product_id IS NOT NULL
                                          AND pe.embedding IS NOT NULL

                                        UNION ALL

                                        SELECT ip.id AS inquiry_product_id, (pae.embedding <=> %(qv)s::vector) AS distance
                                        FROM trading_inquiry_product ip
                                        JOIN trading_product_alias pa ON pa.product_id = ip.product_id
                                        JOIN product_alias_embedding pae ON pae.alias_id = pa.id
                                        WHERE ip.company_id = %(company_id)s
                                          AND ip.inquiry_type = %(opposite_type)s
                                          AND ip.contact_id IS NOT NULL
                                          AND ip.inquiry_id <> %(inquiry_id)s
                                          AND (%(contact_id)s IS NULL OR ip.contact_id <> %(contact_id)s)
                                          AND ip.product_id IS NOT NULL
                                          AND pae.embedding IS NOT NULL

                                        UNION ALL

                                        SELECT ip.id AS inquiry_product_id, (ip.embedding <=> %(qv)s::vector) AS distance
                                        FROM trading_inquiry_product ip
                                        WHERE ip.company_id = %(company_id)s
                                          AND ip.inquiry_type = %(opposite_type)s
                                          AND ip.contact_id IS NOT NULL
                                          AND ip.inquiry_id <> %(inquiry_id)s
                                          AND (%(contact_id)s IS NULL OR ip.contact_id <> %(contact_id)s)
                                          AND ip.product_id IS NULL
                                          AND ip.embedding IS NOT NULL
                                    )
                                    SELECT inquiry_product_id, MIN(distance) AS best_distance
                                    FROM scored
                                    GROUP BY inquiry_product_id
                                    ORDER BY best_distance ASC
                                    LIMIT %(limit)s
                                    """,
                                    {
                                        'qv': query_vec_text,
                                        'company_id': inquiry.company_id,
                                        'opposite_type': opposite_type,
                                        'inquiry_id': inquiry.pk,
                                        'contact_id': inquiry.contact_id,
                                        'limit': limit * 4,
                                    },
                                )
                                distance_rows = cursor.fetchall()
                        except Exception as exc:
                            logger.exception(
                                'market_parties inventory embedding failed | inquiry_id=%s | index=%s',
                                inquiry.pk,
                                index,
                            )
                            return Response(
                                {'detail': f'Embedding search unavailable: {exc}'},
                                status=status.HTTP_503_SERVICE_UNAVAILABLE,
                            )
                        row_distances = {row_id: distance for row_id, distance in distance_rows}
                        ordered_ids = [row_id for row_id, _ in distance_rows]
                        rows_by_id = InquiryProduct.objects.filter(
                            pk__in=ordered_ids,
                        ).select_related('account', 'contact', 'source_message', 'source_message__chat')
                        rows_map = {row.pk: row for row in rows_by_id}
                        rows = [rows_map[row_id] for row_id in ordered_ids if row_id in rows_map]

                    for row in rows:
                        if row.contact_id in seen_contacts:
                            continue
                        seen_contacts.add(row.contact_id)
                        parties.append(inventory_party(row, row_distances.get(row.pk)))
                        if len(parties) >= limit:
                            break
                    message_text = '' if parties else f'No parties found {action_label} this product by {method} search.'
            else:
                current_mention = non_inventory_by_index.get(index)
                non_inventory_product = current_mention.non_inventory_product if current_mention else None
                if method == 'exact' and not non_inventory_product:
                    message_text = 'No non-inventory tracking available for this product line.'
                else:
                    if non_inventory_product:
                        product_id = non_inventory_product.pk
                        product_name = non_inventory_product.canonical_name

                    if method == 'exact':
                        rows = (
                            NonInventoryProductMention.objects
                            .filter(
                                company=inquiry.company,
                                non_inventory_product=non_inventory_product,
                                inquiry_type=opposite_type,
                                contact__isnull=False,
                            )
                            .exclude(inquiry=inquiry)
                            .select_related('account', 'contact', 'source_message', 'source_message__chat')
                            .order_by('-message_time', '-id')
                        )
                        if inquiry.contact_id:
                            rows = rows.exclude(contact_id=inquiry.contact_id)
                        row_distances = {}
                    elif method == 'text':
                        rows = (
                            NonInventoryProductMention.objects
                            .filter(
                                company=inquiry.company,
                                inquiry_type=opposite_type,
                                contact__isnull=False,
                            )
                            .exclude(inquiry=inquiry)
                            .filter(text_filter_for(
                                [
                                    'raw_text',
                                    'canonical_name_from_ai',
                                    'normalized_name_from_ai',
                                    'brand_from_ai',
                                    'non_inventory_product__canonical_name',
                                    'non_inventory_product__normalized_name',
                                    'non_inventory_product__brand',
                                ],
                                query_text,
                            ))
                            .select_related('account', 'contact', 'source_message', 'source_message__chat')
                            .order_by('-message_time', '-id')
                        )
                        if inquiry.contact_id:
                            rows = rows.exclude(contact_id=inquiry.contact_id)
                        row_distances = {}
                    else:
                        try:
                            from pgvector import Vector
                            from apps.ai_providers.manager import ai_manager
                            query_vec_text = Vector(
                                ai_manager.embed(query_text, company=inquiry.company)
                            ).to_text()
                            with _db_conn.cursor() as cursor:
                                cursor.execute(
                                    """
                                    SELECT id, (embedding <=> %(qv)s::vector) AS distance
                                    FROM trading_non_inventory_product
                                    WHERE company_id = %(company_id)s
                                      AND embedding IS NOT NULL
                                    ORDER BY distance ASC
                                    LIMIT %(limit)s
                                    """,
                                    {
                                        'qv': query_vec_text,
                                        'company_id': inquiry.company_id,
                                        'limit': limit * 4,
                                    },
                                )
                                non_inventory_distance_rows = cursor.fetchall()
                        except Exception as exc:
                            logger.exception(
                                'market_parties non_inventory embedding failed | inquiry_id=%s | index=%s',
                                inquiry.pk,
                                index,
                            )
                            return Response(
                                {'detail': f'Embedding search unavailable: {exc}'},
                                status=status.HTTP_503_SERVICE_UNAVAILABLE,
                            )
                        product_distances = {
                            row_id: distance for row_id, distance in non_inventory_distance_rows
                        }
                        product_ids = [row_id for row_id, _ in non_inventory_distance_rows]
                        rows = (
                            NonInventoryProductMention.objects
                            .filter(
                                company=inquiry.company,
                                non_inventory_product_id__in=product_ids,
                                inquiry_type=opposite_type,
                                contact__isnull=False,
                            )
                            .exclude(inquiry=inquiry)
                            .select_related('account', 'contact', 'source_message', 'source_message__chat')
                            .order_by('-message_time', '-id')
                        )
                        if inquiry.contact_id:
                            rows = rows.exclude(contact_id=inquiry.contact_id)
                        row_distances = {
                            row.pk: product_distances.get(row.non_inventory_product_id)
                            for row in rows
                        }

                    for row in rows:
                        if row.contact_id in seen_contacts:
                            continue
                        seen_contacts.add(row.contact_id)
                        parties.append(non_inventory_party(row, row_distances.get(row.pk)))
                        if len(parties) >= limit:
                            break
                    message_text = '' if parties else f'No non-inventory parties found {action_label} this product by {method} search.'

            products.append({
                'index': index,
                'canonical_name': line.get('canonical_name') or '',
                'product_id': product_id,
                'product_name': product_name,
                'source': source,
                'method': method,
                'opposite_type': opposite_type,
                'action_label': action_label,
                'parties': parties,
                'message': message_text,
            })

        return Response({
            'inquiry': InquiryDetailSerializer(inquiry).data,
            'opposite_type': opposite_type,
            'action_label': action_label,
            'source': source,
            'method': method,
            'products': products,
        })

    @action(detail=False, methods=['post'], url_path='close-stale')
    def close_stale(self, request):
        """Bulk-close inquiries that have sat 'open' longer than a given age — the
        dashboard's "Close inquiries older than N hrs" housekeeping sweep. Only ever
        touches status=open records; anything already actioned (quoted, no_stock,
        closed, etc.) is left alone, so this can't undo someone else's status choice.
        """
        try:
            hours = float(request.data.get('hours'))
            if hours <= 0:
                raise ValueError
        except (TypeError, ValueError):
            return Response({'detail': 'hours must be a positive number'}, status=status.HTTP_400_BAD_REQUEST)

        cutoff = now() - timedelta(hours=hours)
        qs = _visible_inquiry_queryset(
            request.user,
            Inquiry.objects.filter(status=InquiryStatus.OPEN, first_seen_at__lte=cutoff),
        )

        account_id = request.data.get('account')
        if account_id:
            visible_account = _visible_account_or_none(request.user, account_id)
            qs = qs.filter(account=visible_account) if visible_account else qs.none()

        closed_count = inquiry_status.close_open_inquiries(qs, user=request.user)
        return Response({'closed': closed_count})

    @action(detail=False, methods=['get'], url_path='stats')
    def stats(self, request):
        start, end = _resolve_date_range(request)
        account_id = request.query_params.get('account')

        qs = _visible_inquiry_queryset(
            request.user,
            Inquiry.objects.filter(first_seen_at__gte=start, first_seen_at__lt=end),
        )
        if account_id:
            visible_account = _visible_account_or_none(request.user, account_id)
            qs = qs.filter(account=visible_account) if visible_account else qs.none()

        missed_cutoff = now() - timedelta(minutes=60)

        totals = qs.aggregate(
            wtb_total  = Count('id', filter=Q(inquiry_type='buy')),
            wts_total  = Count('id', filter=Q(inquiry_type='sell')),
            open_count = Count('id', filter=Q(status=InquiryStatus.OPEN)),
            closed     = Count('id', filter=Q(status=InquiryStatus.CLOSED)),
            deal_done  = Count('id', filter=Q(status=InquiryStatus.DEAL_DONE)),
            missed     = Count('id', filter=Q(
                status=InquiryStatus.OPEN, first_seen_at__lte=missed_cutoff,
            )),
        )

        by_source = {
            src: {
                'wtb': qs.filter(source_type=src, inquiry_type='buy').count(),
                'wts': qs.filter(source_type=src, inquiry_type='sell').count(),
            }
            for src in ('direct', 'group', 'community')
        }

        # Hourly timeline for a single-day range; daily buckets for anything longer —
        # 24 hourly bars for a multi-week range would be either meaningless (all lumped
        # into "today") or absurdly wide (one bar per hour of every day), so the
        # granularity adapts to the selected range instead.
        timeline = []
        timeline_granularity = 'hourly' if (end - start) <= timedelta(days=1) else 'daily'
        if timeline_granularity == 'hourly':
            for hour in range(24):
                slot_start = start + timedelta(hours=hour)
                slot_end   = slot_start + timedelta(hours=1)
                if slot_start > now():
                    break
                row = qs.filter(first_seen_at__gte=slot_start, first_seen_at__lt=slot_end).aggregate(
                    wtb=Count('id', filter=Q(inquiry_type='buy')),
                    wts=Count('id', filter=Q(inquiry_type='sell')),
                )
                timeline.append({'hour': slot_start.strftime('%H:%M'), **row})
        else:
            day_start = start
            while day_start < end and day_start <= now():
                day_end = day_start + timedelta(days=1)
                row = qs.filter(first_seen_at__gte=day_start, first_seen_at__lt=day_end).aggregate(
                    wtb=Count('id', filter=Q(inquiry_type='buy')),
                    wts=Count('id', filter=Q(inquiry_type='sell')),
                )
                timeline.append({'hour': day_start.strftime('%b %d'), **row})
                day_start = day_end

        # Average response time (minutes) for closed/deal-done inquiries
        closed_qs = qs.filter(
            status__in=[InquiryStatus.CLOSED, InquiryStatus.DEAL_DONE],
            closed_at__isnull=False,
        )
        avg_response = None
        if closed_qs.exists():
            from django.db.models import Avg, ExpressionWrapper, DurationField, F as Fld
            avg_dur = closed_qs.aggregate(
                avg=Avg(ExpressionWrapper(
                    Fld('closed_at') - Fld('first_seen_at'),
                    output_field=DurationField(),
                ))
            )['avg']
            if avg_dur:
                avg_response = round(avg_dur.total_seconds() / 60, 1)

        deal_qs = qs.filter(status=InquiryStatus.DEAL_DONE, closed_at__isnull=False)
        avg_deal = None
        if deal_qs.exists():
            from django.db.models import Avg, ExpressionWrapper, DurationField, F as Fld
            avg_dur = deal_qs.aggregate(
                avg=Avg(ExpressionWrapper(
                    Fld('closed_at') - Fld('first_seen_at'),
                    output_field=DurationField(),
                ))
            )['avg']
            if avg_dur:
                avg_deal = round(avg_dur.total_seconds() / 60, 1)

        return Response({
            'today': {
                'wtb_total': totals['wtb_total'],
                'wts_total': totals['wts_total'],
                'open':      totals['open_count'],
                'closed':    totals['closed'],
                'deal_done': totals['deal_done'],
                'missed':    totals['missed'],
            },
            'by_source':            by_source,
            'avg_response_minutes': avg_response,
            'avg_deal_minutes':     avg_deal,
            'timeline':             timeline,
            'timeline_granularity': timeline_granularity,
            'range': {
                'date_from': start.date().isoformat(),
                'date_to':   (end - timedelta(days=1)).date().isoformat(),
            },
        })

    @action(detail=False, methods=['get'], url_path='open-feed')
    def open_feed(self, request):
        """
        Return today's inquiries for the live dashboard feed, optionally filtered by
        status/type/account. Supports explicit page/page_size paging and sort ordering.
        Legacy `limit` is still accepted as page 1/page_size for older clients.
        """
        account_id = request.query_params.get('account')
        status_val = request.query_params.get('status', InquiryStatus.OPEN)
        type_val   = request.query_params.get('type')
        sort_val   = request.query_params.get('sort', 'latest')
        contact_id = request.query_params.get('contact')
        match_val  = request.query_params.get('match', MATCH_FILTER_ALL)

        try:
            page = int(request.query_params.get('page', 1))
            page_size = int(request.query_params.get('page_size', request.query_params.get('limit', 50)))
        except (TypeError, ValueError):
            raise ValidationError({'detail': 'page and page_size must be numeric.'})

        if page < 1:
            raise ValidationError({'detail': 'page must be 1 or greater.'})
        if page_size < 1:
            raise ValidationError({'detail': 'page_size must be 1 or greater.'})
        page_size = min(page_size, 200)

        sort_map = {
            'latest': '-first_seen_at',
            'oldest': 'first_seen_at',
            'recently_updated': '-updated_at',
            'least_recently_updated': 'updated_at',
            'contact_name': 'contact__display_name',
        }
        if sort_val not in sort_map:
            raise ValidationError({'detail': f'Unsupported sort value: {sort_val}'})
        if match_val not in MATCH_FILTERS:
            raise ValidationError({'detail': f'Unsupported match value: {match_val}'})

        start, end = _resolve_date_range(request)
        company = default_company_for_user(request.user)
        base = Inquiry.objects.filter(first_seen_at__gte=start, first_seen_at__lt=end)
        if type_val in ('buy', 'sell'):
            base = base.filter(inquiry_type=type_val)
        if contact_id:
            base = base.filter(contact_id=contact_id)
        base = filter_inquiries_by_match(base, match_val)

        own = _visible_inquiry_queryset(request.user, base)
        if status_val and status_val != 'all':
            own = own.filter(status=status_val)
        if account_id:
            visible_account = _visible_account_or_none(request.user, account_id)
            own = own.filter(account=visible_account) if visible_account else own.none()

        # Inquiries other users shared with this one. The account filter only lists the
        # viewer's own accounts, so it does not apply to them; status is the viewer's own.
        shared = inquiry_sharing.shared_inquiry_queryset(request.user, company, base)
        if status_val and status_val != 'all':
            shared = shared.annotate(viewer_status=Coalesce(
                Subquery(SharedInquiryAction.objects.filter(
                    inquiry=OuterRef('pk'), user=request.user,
                ).values('status')[:1]),
                Value(InquiryStatus.OPEN),
            )).filter(viewer_status=status_val)

        # Built on base so the date range bounds the scan; the two subqueries only decide
        # membership within it.
        qs = base.filter(
            Q(pk__in=own.values('pk')) | Q(pk__in=shared.values('pk')),
        ).select_related('account', 'contact').order_by(sort_map[sort_val], '-id')
        count = qs.count()
        offset = (page - 1) * page_size
        page_rows = list(qs[offset:offset + page_size])
        shared_ids = set(shared.filter(pk__in=[row.pk for row in page_rows]).values_list('pk', flat=True))
        inquiry_sharing.attach_viewer_context(page_rows, request.user, company, shared_ids)
        inquiry_status.attach_last_change([row for row in page_rows if row.pk not in shared_ids])
        return Response({
            'count': count,
            'page': page,
            'page_size': page_size,
            'total_pages': (count + page_size - 1) // page_size if count else 1,
            'sort': sort_val,
            'date_from': start.date().isoformat(),
            'date_to': (end - timedelta(days=1)).date().isoformat(),
            'results': InquirySerializer(page_rows, many=True).data,
        })

    @action(detail=False, methods=['get'], url_path='classification-activity')
    def classification_activity(self, request):
        """Summary of recent classification results — useful for diagnosing the pipeline."""
        from apps.trading.models import MessageClassification, InquiryMessage
        account_id = request.query_params.get('account')
        start, end = _resolve_date_range(request)

        qs = MessageClassification.objects.filter(classified_at__gte=start, classified_at__lt=end)
        qs = scope_queryset_to_visible_accounts(qs, request.user, account_field='message__account')
        if account_id:
            visible_account = _visible_account_or_none(request.user, account_id)
            qs = qs.filter(message__account=visible_account) if visible_account else qs.none()

        total      = qs.count()
        as_inquiry = qs.filter(is_inquiry=True).count()
        no_type    = qs.filter(is_inquiry=True, inquiry_type='').count()

        # Count how many inquiry-classified messages have no linked Inquiry record yet
        inquiry_mc_ids = list(
            qs.filter(is_inquiry=True).exclude(inquiry_type='')
            .values_list('message_id', flat=True)
        )
        linked_ids = set(
            InquiryMessage.objects.filter(message_id__in=inquiry_mc_ids)
            .values_list('message_id', flat=True)
        )
        pending = len([mid for mid in inquiry_mc_ids if mid not in linked_ids])

        # Last 10 classified with key fields
        recent = []
        for mc in qs.select_related('message').order_by('-classified_at')[:10]:
            recent.append({
                'id':            mc.pk,
                'message_id':    mc.message_id,
                'tags':          mc.tags,
                'is_inquiry':    mc.is_inquiry,
                'inquiry_type':  mc.inquiry_type,
                'summary':       mc.ai_summary,
                'classified_at': mc.classified_at.isoformat(),
            })

        return Response({
            'today': {
                'total':        total,
                'as_inquiry':   as_inquiry,
                'pending':      pending,
                'type_missing': no_type,
            },
            'recent': recent,
        })

    @action(detail=False, methods=['post'], url_path='retry-inquiries')
    def retry_inquiries(self, request):
        """
        Re-run process_inquiry for all MessageClassification records marked is_inquiry=True
        that have no linked Inquiry record. Fixes the gap when process_inquiry failed silently.
        """
        import traceback
        from apps.trading.models import MessageClassification, InquiryMessage
        from apps.trading.services.inquiry_service import process_inquiry

        account_id = request.data.get('account')

        # Find all inquiry classifications
        mc_qs = MessageClassification.objects.filter(
            is_inquiry=True,
        ).exclude(inquiry_type='').select_related(
            'message', 'message__account', 'message__chat', 'message__contact',
        )
        mc_qs = scope_queryset_to_visible_accounts(mc_qs, request.user, account_field='message__account')
        if account_id:
            visible_account = _visible_account_or_none(request.user, account_id)
            mc_qs = mc_qs.filter(message__account=visible_account) if visible_account else mc_qs.none()

        # Exclude those already linked to an Inquiry
        linked_message_ids = set(
            InquiryMessage.objects.filter(
                message_id__in=mc_qs.values_list('message_id', flat=True)
            ).values_list('message_id', flat=True)
        )

        created = errors = 0
        first_error = None
        for mc in mc_qs:
            if mc.message_id in linked_message_ids:
                continue
            try:
                process_inquiry(mc.message, mc)
                created += 1
            except Exception as exc:
                tb = traceback.format_exc()
                logger.exception(
                    'retry_inquiries | process_inquiry failed | mc_id=%s | message_id=%s',
                    mc.pk, mc.message_id,
                )
                if first_error is None:
                    first_error = f'{type(exc).__name__}: {exc}\n\n{tb}'
                errors += 1

        return Response({'created': created, 'errors': errors, 'first_error': first_error})

    @action(detail=False, methods=['post'], url_path='backfill-classify')
    def backfill_classify(self, request):
        """
        Classify recent inbound messages that have no classification yet.
        Restricted to messages < 24 h old — same policy as the live pipeline.
        Runs in background threads — returns immediately with a count of messages queued.
        """
        import threading
        from django.utils.timezone import now, timedelta
        from apps.whatsapp_bridge.models import WhatsAppMessage
        from apps.trading.models import MessageClassification

        limit      = min(int(request.data.get('limit', 10)), 50)
        account_id = request.data.get('account')
        cutoff     = now() - timedelta(hours=24)

        already_done = set(
            MessageClassification.objects.values_list('message_id', flat=True)
        )

        qs = (
            WhatsAppMessage.objects
            .filter(direction='inbound', message_time__gte=cutoff)
            .exclude(message_text='')
            .select_related('account', 'chat', 'contact')
            .order_by('-message_time')
        )
        qs = scope_queryset_to_visible_accounts(qs, request.user, account_field='account')
        if account_id:
            visible_account = _visible_account_or_none(request.user, account_id)
            qs = qs.filter(account=visible_account) if visible_account else qs.none()

        queued = 0
        for msg in qs[:200]:
            if msg.pk in already_done or queued >= limit:
                break
            # Spawn one thread per message — same pattern as ingestion pipeline
            def _run(m=msg):
                from django.db import connection
                try:
                    from apps.trading.services.classification_service import classify_message
                    classify_message(m)
                except Exception:
                    logger.exception('backfill_classify | failed | message_id=%s', m.pk)
                finally:
                    connection.close()
            threading.Thread(target=_run, daemon=True).start()
            queued += 1

        return Response({'queued': queued})


class InquiryProductPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100

    def paginate_queryset(self, queryset, request, view=None):
        self.summary = queryset.aggregate(
            mapped=Count('id', filter=Q(product__isnull=False)),
            pending=Count('id', filter=Q(decision_status='pending')),
            unmatched=Count('id', filter=Q(match_status='unmatched')),
        )
        return super().paginate_queryset(queryset, request, view)

    def get_paginated_response(self, data):
        return Response({
            'count': self.page.paginator.count,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'summary': self.summary,
            'results': data,
        })


class InquiryProductViewSet(viewsets.GenericViewSet, mixins.ListModelMixin, mixins.RetrieveModelMixin):
    serializer_class = InquiryProductSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    pagination_class = InquiryProductPagination
    ordering_map = {
        'created_newest': ('-created_at', '-id'),
        'created_oldest': ('created_at', 'id'),
        'seen_newest': ('-first_seen_at', '-id'),
        'seen_oldest': ('first_seen_at', 'id'),
        'name_asc': ('canonical_name', 'id'),
        'name_desc': ('-canonical_name', '-id'),
        'decision': ('decision_status', '-created_at', '-id'),
        'match': ('match_status', '-created_at', '-id'),
    }

    def permission_code_for(self, request):
        return (
            'trading.board.view'
            if request.method in permissions.SAFE_METHODS
            else 'trading.inquiries.update'
        )

    def get_queryset(self):
        qs = (
            InquiryProduct.objects
            .select_related(
                'company',
                'inquiry',
                'source_message',
                'source_message__chat',
                'account',
                'contact',
                'company_contact',
                'product',
            )
        )
        qs = _visible_inquiry_product_queryset(self.request.user, qs)
        p = self.request.query_params

        if account_id := p.get('account'):
            visible_account = _visible_account_or_none(self.request.user, account_id)
            qs = qs.filter(account=visible_account) if visible_account else qs.none()
        if inquiry_type := p.get('type'):
            qs = qs.filter(inquiry_type=inquiry_type)
        if decision_status := p.get('decision_status'):
            qs = qs.filter(decision_status=decision_status)
        if match_status := p.get('match_status'):
            qs = qs.filter(match_status=match_status)
        if embedding_status := p.get('embedding_status'):
            qs = qs.filter(embedding_status=embedding_status)
        if product_state := p.get('product_state'):
            if product_state == 'mapped':
                qs = qs.filter(product__isnull=False)
            elif product_state == 'unmapped':
                qs = qs.filter(product__isnull=True)
        if date := p.get('date'):
            try:
                from datetime import date as dt
                d = dt.fromisoformat(date)
                qs = qs.filter(first_seen_at__date=d)
            except ValueError:
                pass
        search = (p.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(canonical_name__icontains=search)
                | Q(normalized_name__icontains=search)
                | Q(original_text__icontains=search)
                | Q(product__name__icontains=search)
                | Q(product__brand__icontains=search)
                | Q(contact__display_name__icontains=search)
                | Q(contact__phone_number__icontains=search)
                | Q(source_message__message_text__icontains=search)
            )
        ordering = p.get('ordering') or 'created_newest'
        qs = qs.order_by(*self.ordering_map.get(ordering, self.ordering_map['created_newest']))
        return qs

    @action(detail=False, methods=['get'], url_path='search-embeddings')
    def search_embeddings(self, request):
        """Embedding-based search over extracted inquiry product lines.

        Mapped rows reuse inventory Product/ProductAlias embeddings. Unmapped rows use
        InquiryProduct.embedding because there is no inventory product yet.
        """
        from pgvector import Vector
        from apps.ai_providers.manager import ai_manager

        query = request.query_params.get('q', '').strip()
        if not query:
            return Response({'results': []})

        try:
            top_k = int(request.query_params.get('top_k', 10))
        except (TypeError, ValueError):
            top_k = 10
        top_k = max(1, min(top_k, 50))

        visible_ids = list(self.get_queryset().values_list('id', flat=True))
        if not visible_ids:
            return Response({'results': []})

        try:
            query_vec = ai_manager.embed(
                query, company=default_company_for_user(request.user),
            )
            query_vec_text = Vector(query_vec).to_text()
            with _db_conn.cursor() as cursor:
                cursor.execute(
                    """
                    WITH scored AS (
                        SELECT ip.id AS inquiry_product_id, (pe.embedding <=> %(qv)s::vector) AS distance
                        FROM trading_inquiry_product ip
                        JOIN product_embedding pe ON pe.product_id = ip.product_id
                        JOIN trading_product p ON p.id = ip.product_id
                        WHERE ip.id = ANY(%(ids)s)
                          AND ip.product_id IS NOT NULL
                          AND pe.embedding IS NOT NULL
                          AND p.is_active = TRUE

                        UNION ALL

                        SELECT ip.id AS inquiry_product_id, (pae.embedding <=> %(qv)s::vector) AS distance
                        FROM trading_inquiry_product ip
                        JOIN trading_product_alias pa ON pa.product_id = ip.product_id
                        JOIN product_alias_embedding pae ON pae.alias_id = pa.id
                        JOIN trading_product p ON p.id = ip.product_id
                        WHERE ip.id = ANY(%(ids)s)
                          AND ip.product_id IS NOT NULL
                          AND pae.embedding IS NOT NULL
                          AND p.is_active = TRUE

                        UNION ALL

                        SELECT ip.id AS inquiry_product_id, (ip.embedding <=> %(qv)s::vector) AS distance
                        FROM trading_inquiry_product ip
                        WHERE ip.id = ANY(%(ids)s)
                          AND ip.product_id IS NULL
                          AND ip.embedding IS NOT NULL
                    )
                    SELECT inquiry_product_id, MIN(distance) AS best_distance
                    FROM scored
                    GROUP BY inquiry_product_id
                    ORDER BY best_distance ASC
                    LIMIT %(top_k)s
                    """,
                    {'qv': query_vec_text, 'ids': visible_ids, 'top_k': top_k},
                )
                rows = cursor.fetchall()
        except Exception as exc:
            logger.warning('inquiry_product_search_embeddings | query=%r failed: %s', query, exc)
            return Response({'detail': 'Embedding search unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        products_by_id = InquiryProduct.objects.filter(
            pk__in=[row_id for row_id, _ in rows],
        ).select_related(
            'company',
            'inquiry',
            'source_message',
            'source_message__chat',
            'account',
            'contact',
            'company_contact',
            'product',
        ).in_bulk()
        results = [
            {
                'inquiry_product': InquiryProductSerializer(products_by_id[row_id]).data,
                'distance': round(float(distance), 4),
            }
            for row_id, distance in rows
            if row_id in products_by_id
        ]
        return Response({'results': results})

    @action(detail=False, methods=['post'], url_path='backfill-embeddings')
    def backfill_embeddings(self, request):
        """Repair InquiryProduct embedding state for visible rows.

        Mapped rows are marked skipped because search uses inventory embeddings.
        Unmapped rows receive their own InquiryProduct embedding.
        """
        from apps.message_intelligence.services.embedding_service import embed_inquiry_products_batch
        from apps.trading.models import InquiryProductEmbeddingStatus

        try:
            limit = int(request.data.get('limit', 250))
        except (TypeError, ValueError):
            return Response({'detail': 'limit must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
        if limit <= 0 or limit > 1000:
            return Response({'detail': 'limit must be between 1 and 1000'}, status=status.HTTP_400_BAD_REQUEST)

        qs = self.get_queryset()
        mapped_updated = qs.filter(product__isnull=False).exclude(
            embedding_status=InquiryProductEmbeddingStatus.SKIPPED,
        ).update(
            embedding=None,
            embedding_model='',
            embedding_metadata={'source': 'inventory_product_embedding'},
            embedding_status=InquiryProductEmbeddingStatus.SKIPPED,
            embedding_error='',
        )

        unmapped_ids = list(
            qs.filter(product__isnull=True)
            .exclude(embedding_status=InquiryProductEmbeddingStatus.EMBEDDED)
            .order_by('-created_at')
            .values_list('id', flat=True)[:limit]
        )
        result = embed_inquiry_products_batch(unmapped_ids) if unmapped_ids else {
            'total': 0,
            'embedded': 0,
            'skipped': 0,
            'errors': 0,
        }
        return Response({
            'mapped_marked_inventory_backed': mapped_updated,
            'unmapped': result,
        })


class NonInventoryProductPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


class NonInventoryProductViewSet(viewsets.GenericViewSet, mixins.ListModelMixin, mixins.RetrieveModelMixin):
    serializer_class = NonInventoryProductSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = 'trading.products.view'
    write_permission = 'trading.products.manage'
    pagination_class = NonInventoryProductPagination
    ordering_map = {
        'last_seen_newest': ('-last_seen_at', '-id'),
        'last_seen_oldest': ('last_seen_at', 'id'),
        'first_seen_newest': ('-first_seen_at', '-id'),
        'first_seen_oldest': ('first_seen_at', 'id'),
        'mentions_desc': ('-mention_count', '-last_seen_at', '-id'),
        'mentions_asc': ('mention_count', '-last_seen_at', '-id'),
        'name_asc': ('canonical_name', 'id'),
        'name_desc': ('-canonical_name', '-id'),
    }

    def get_queryset(self):
        from apps.trading.models import NonInventoryProductMention

        latest_mentions_qs = (
            NonInventoryProductMention.objects
            .select_related('account', 'contact', 'source_message', 'source_message__chat')
            .order_by('-message_time', '-id')
        )
        qs = (
            NonInventoryProduct.objects
            .select_related('company', 'promoted_product', 'merged_into')
            .prefetch_related(Prefetch('mentions', queryset=latest_mentions_qs, to_attr='prefetched_mentions'))
        )
        qs = scope_queryset_to_visible_companies(qs, self.request.user, company_field='company')
        p = self.request.query_params

        if status_val := p.get('status'):
            qs = qs.filter(status=status_val)
        if brand := (p.get('brand') or '').strip():
            qs = qs.filter(brand__icontains=brand)
        if direction := p.get('type'):
            if direction == 'buy':
                qs = qs.filter(buy_mention_count__gt=0)
            elif direction == 'sell':
                qs = qs.filter(sell_mention_count__gt=0)
        if date := p.get('date'):
            try:
                from datetime import date as dt
                d = dt.fromisoformat(date)
                qs = qs.filter(last_seen_at__date=d)
            except ValueError:
                pass
        search = (p.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(canonical_name__icontains=search)
                | Q(normalized_name__icontains=search)
                | Q(normalized_key__icontains=search)
                | Q(brand__icontains=search)
                | Q(mentions__raw_text__icontains=search)
                | Q(mentions__canonical_name_from_ai__icontains=search)
                | Q(mentions__source_message__message_text__icontains=search)
            ).distinct()
        ordering = p.get('ordering') or 'last_seen_newest'
        return qs.order_by(*self.ordering_map.get(ordering, self.ordering_map['last_seen_newest']))

    @action(detail=False, methods=['get'], url_path='embedding-status')
    def embedding_status(self, request):
        qs = self.get_queryset().order_by()
        embedding_counts = {
            row['embedding_status']: row['count']
            for row in qs.values('embedding_status').annotate(count=Count('id'))
        }
        status_counts = {
            row['status']: row['count']
            for row in qs.values('status').annotate(count=Count('id'))
        }
        total = sum(embedding_counts.values())
        embedded = embedding_counts.get('embedded', 0)
        return Response({
            'total': total,
            'embedded': embedded,
            'pending': embedding_counts.get('pending', 0),
            'error': embedding_counts.get('error', 0),
            'skipped': embedding_counts.get('skipped', 0),
            'pending_work': max(0, total - embedded),
            'tracking': status_counts.get('tracking', 0),
            'promoted': status_counts.get('promoted_to_inventory', 0),
            'dismissed': status_counts.get('dismissed', 0),
            'merged': status_counts.get('merged', 0),
        })

    @action(detail=False, methods=['get'], url_path='search-embeddings')
    def search_embeddings(self, request):
        """Embedding search over tracked non-inventory products."""
        from pgvector import Vector
        from apps.ai_providers.manager import ai_manager

        query = request.query_params.get('q', '').strip()
        if not query:
            return Response({'results': []})

        try:
            top_k = int(request.query_params.get('top_k', 10))
        except (TypeError, ValueError):
            top_k = 10
        top_k = max(1, min(top_k, 50))

        visible_ids = list(self.get_queryset().values_list('id', flat=True))
        if not visible_ids:
            return Response({'results': []})

        try:
            query_vec = ai_manager.embed(
                query, company=default_company_for_user(request.user),
            )
            query_vec_text = Vector(query_vec).to_text()
            with _db_conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, (embedding <=> %(qv)s::vector) AS distance
                    FROM trading_non_inventory_product
                    WHERE id = ANY(%(ids)s)
                      AND embedding IS NOT NULL
                    ORDER BY distance ASC
                    LIMIT %(top_k)s
                    """,
                    {'qv': query_vec_text, 'ids': visible_ids, 'top_k': top_k},
                )
                rows = cursor.fetchall()
        except Exception as exc:
            logger.warning('non_inventory_product_search_embeddings | query=%r failed: %s', query, exc)
            return Response({'detail': 'Embedding search unavailable'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        products_by_id = self.get_queryset().filter(pk__in=[row_id for row_id, _ in rows]).in_bulk()
        results = [
            {
                'non_inventory_product': NonInventoryProductSerializer(products_by_id[row_id]).data,
                'distance': round(float(distance), 4),
            }
            for row_id, distance in rows
            if row_id in products_by_id
        ]
        return Response({'results': results})

    @action(detail=False, methods=['post'], url_path='backfill-embeddings')
    def backfill_embeddings(self, request):
        """Generate missing/error embeddings for visible non-inventory products."""
        from apps.message_intelligence.services.embedding_service import embed_non_inventory_products_batch
        from apps.trading.models import NonInventoryProductEmbeddingStatus

        try:
            limit = int(request.data.get('limit', 250))
        except (TypeError, ValueError):
            return Response({'detail': 'limit must be an integer'}, status=status.HTTP_400_BAD_REQUEST)
        if limit <= 0 or limit > 1000:
            return Response({'detail': 'limit must be between 1 and 1000'}, status=status.HTTP_400_BAD_REQUEST)

        ids = list(
            self.get_queryset()
            .exclude(embedding_status=NonInventoryProductEmbeddingStatus.EMBEDDED)
            .order_by('-last_seen_at', '-id')
            .values_list('id', flat=True)[:limit]
        )
        result = embed_non_inventory_products_batch(ids) if ids else {
            'total': 0,
            'embedded': 0,
            'skipped': 0,
            'errors': 0,
        }
        counts = {
            row['embedding_status']: row['count']
            for row in self.get_queryset().values('embedding_status').annotate(count=Count('id'))
        }
        total = sum(counts.values())
        result['status'] = {
            'total': total,
            'embedded': counts.get('embedded', 0),
            'pending': counts.get('pending', 0),
            'error': counts.get('error', 0),
            'skipped': counts.get('skipped', 0),
            'pending_work': max(0, total - counts.get('embedded', 0)),
        }
        return Response(result)

    @action(detail=True, methods=['post'], url_path='create-inventory-product')
    def create_inventory_product(self, request, pk=None):
        """Promote a tracked non-inventory item into the inventory product master."""
        from apps.trading.models import NonInventoryProductStatus

        source = self.get_object()
        if source.promoted_product_id:
            return Response(
                {'detail': 'This non-inventory product is already linked to an inventory product.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        name = (request.data.get('name') or source.canonical_name or '').strip()
        if not name:
            return Response({'detail': 'Product name is required.'}, status=status.HTTP_400_BAD_REQUEST)

        product_payload = {
            'name': name,
            'brand': (request.data.get('brand') or source.brand or '').strip(),
            'category': (request.data.get('category') or '').strip(),
            'sku': (request.data.get('sku') or '').strip(),
            'is_active': True,
            'tracking': request.data.get('tracking', True) is not False,
            'qty': request.data.get('qty') if request.data.get('qty') not in ('', None) else 0,
            'cost_price': request.data.get('cost_price') if request.data.get('cost_price') not in ('', None) else None,
            'sale_price': request.data.get('sale_price') if request.data.get('sale_price') not in ('', None) else None,
            'currency': (request.data.get('currency') or 'USD').strip() or 'USD',
        }
        serializer = ProductSerializer(data=product_payload)
        serializer.is_valid(raise_exception=True)

        with transaction.atomic():
            product = serializer.save(company=source.company)
            attribute_rows = []
            if isinstance(source.attributes, dict):
                for key, value in source.attributes.items():
                    key_text = str(key).strip()
                    if not key_text or value in (None, ''):
                        continue
                    value_text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                    attribute_rows.append(ProductAttribute(product=product, key=key_text, value=str(value_text)))
            if attribute_rows:
                ProductAttribute.objects.bulk_create(attribute_rows)

            source.promoted_product = product
            source.status = NonInventoryProductStatus.PROMOTED
            source.save(update_fields=['promoted_product', 'status', 'updated_at'])

        invalidate_product_cache()
        _embed_product_in_background(product.pk)
        return Response({
            'product': ProductSerializer(product).data,
            'non_inventory_product': NonInventoryProductSerializer(source).data,
        }, status=status.HTTP_201_CREATED)


class MessageClassificationViewSet(viewsets.GenericViewSet, mixins.ListModelMixin):
    serializer_class   = MessageClassificationSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]

    def permission_code_for(self, request):
        return 'trading.board.view'

    def get_queryset(self):
        qs = MessageClassification.objects.order_by('-classified_at')
        qs = scope_queryset_to_visible_accounts(qs, self.request.user, account_field='message__account')
        if message_id := self.request.query_params.get('message'):
            qs = qs.filter(message_id=message_id)
        return qs


class PromptConfigViewSet(viewsets.GenericViewSet):
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = ANY_MEMBER
    write_permission = 'settings.company.manage'

    def _prompt_defaults(self):
        return {
            PromptConfig.KEY_PRODUCT_EXTRACTION:     (PRODUCT_EXTRACTION_DEFAULT,     'Product Extraction (bulk import)'),
            PromptConfig.KEY_INQUIRY_CLASSIFICATION: (INQUIRY_CLASSIFICATION_DEFAULT, 'Inquiry Classification (live messages)'),
            PromptConfig.KEY_INQUIRY_CLASSIFICATION_V1: (INQUIRY_CLASSIFICATION_DEFAULT, 'Inquiry Classification V1 (live messages)'),
            PromptConfig.KEY_INQUIRY_GATE_V2: (INQUIRY_GATE_V2_DEFAULT, 'Inquiry GatePass V2'),
            PromptConfig.KEY_INQUIRY_EXTRACTION_V2:  (INQUIRY_EXTRACTION_V2_DEFAULT,  'Inquiry Extraction V2 (pass 1)'),
            PromptConfig.KEY_INQUIRY_MATCH_DECISION_V2: (INQUIRY_MATCH_DECISION_V2_DEFAULT, 'Inquiry Match Decision V2 (pass 2)'),
            PromptConfig.KEY_INVENTORY_UPDATE:       (INVENTORY_UPDATE_DEFAULT,       'Inventory Update (bulk qty + price)'),
            PromptConfig.KEY_PRICE_LIST_FORMAT:      (PRICE_LIST_FORMAT_DEFAULT,      'Price List Formatting (WhatsApp send)'),
            PromptConfig.KEY_QTY_COST_UPDATE:        (QTY_COST_UPDATE_DEFAULT,        'Qty & Cost Update (Product Price Update page)'),
            PromptConfig.KEY_SALE_PRICE_UPDATE:      (SALE_PRICE_UPDATE_DEFAULT,      'Sale Price Update (Product Price Update page)'),
            PromptConfig.KEY_MATCH_VERIFICATION:     (MATCH_VERIFICATION_DEFAULT,     'Inquiry Match Verification (manual review)'),
        }

    def _serialize_prompt(self, obj, key, label, default_body):
        agent = obj.agent_config if obj else None
        kiwi_router = obj.kiwi_router if obj else None
        return {
            'key':        key,
            'label':      label,
            'body':       obj.body if obj else default_body,
            'is_default': obj is None,
            'updated_at': obj.updated_at.isoformat() if obj else None,
            'agent_config': agent.pk if agent else None,
            'agent_display_name': agent.display_name if agent else '',
            'agent_provider': agent.provider if agent else '',
            'agent_model': agent.model if agent else '',
            'kiwi_router': kiwi_router.pk if kiwi_router else None,
            'kiwi_router_name': kiwi_router.name if kiwi_router else '',
            'uses_kiwi_router': bool(kiwi_router),
        }

    def list(self, request):
        """Return all prompt configs with their current body (or default if not saved yet)."""
        defaults = self._prompt_defaults()
        company = default_company_for_user(request.user)
        saved = {
            p.key: p
            for p in PromptConfig.objects.select_related('agent_config', 'kiwi_router').filter(company=company)
        }
        result = []
        for key, (default_body, label) in defaults.items():
            obj = saved.get(key)
            result.append(self._serialize_prompt(obj, key, label, default_body))
        return Response(result)

    @action(detail=False, methods=['get'], url_path='agent-options')
    def agent_options(self, request):
        from apps.ai_providers.models import AIProviderConfig as APC

        company = default_company_for_user(request.user)
        configs = APC.objects.filter(
            company=company, capability=APC.CAPABILITY_AGENT,
        ).order_by('-is_active', 'display_name')
        return Response([
            {
                'id': config.pk,
                'display_name': config.display_name,
                'provider': config.provider,
                'model': config.model,
                'is_active': config.is_active,
            }
            for config in configs
        ])

    @action(detail=False, methods=['get'], url_path='kiwi-router-options')
    def kiwi_router_options(self, request):
        from apps.ai_providers.models import KiwiRouter

        routers = KiwiRouter.objects.filter(
            company=default_company_for_user(request.user),
            capability='agent', is_active=True,
        ).order_by('name')
        return Response([
            {'id': router.pk, 'name': router.name, 'member_count': router.members.count()}
            for router in routers
        ])

    @action(detail=False, methods=['get', 'patch'], url_path='active-agent')
    def active_agent(self, request):
        """GET active agent config info + pricing. PATCH to update pricing."""
        from apps.ai_providers.models import AIProviderConfig as APC

        try:
            config = APC.objects.get(
                company=default_company_for_user(request.user),
                capability=APC.CAPABILITY_AGENT,
                is_active=True,
            )
        except APC.DoesNotExist:
            return Response({'error': 'No active agent provider configured.'}, status=status.HTTP_404_NOT_FOUND)

        if request.method == 'PATCH':
            extra = config.extra_config or {}
            for field in ('input_price_per_1m', 'output_price_per_1m'):
                val = request.data.get(field)
                if val is not None:
                    try:
                        extra[field] = float(val)
                    except (TypeError, ValueError):
                        return Response({'error': f'Invalid value for {field}'}, status=status.HTTP_400_BAD_REQUEST)
            config.extra_config = extra
            config.save(update_fields=['extra_config', 'updated_at'])

        extra = config.extra_config or {}
        return Response({
            'id':                   config.pk,
            'display_name':         config.display_name,
            'provider':             config.provider,
            'model':                config.model,
            'input_price_per_1m':   extra.get('input_price_per_1m'),
            'output_price_per_1m':  extra.get('output_price_per_1m'),
        })

    def partial_update(self, request, pk=None):
        """Save (upsert) a prompt by key."""
        key  = pk
        defaults_map = self._prompt_defaults()
        if key not in defaults_map:
            return Response({'error': f'Unknown prompt key: {key}'}, status=status.HTTP_400_BAD_REQUEST)

        default_body, label = defaults_map[key]
        company = default_company_for_user(request.user)
        existing = PromptConfig.objects.filter(company=company, key=key).first()
        body_input = request.data.get('body')
        body = (body_input if body_input is not None else (existing.body if existing else default_body)).strip()
        if not body:
            return Response({'error': 'body is required'}, status=status.HTTP_400_BAD_REQUEST)

        agent_config = existing.agent_config if existing else None
        kiwi_router = existing.kiwi_router if existing else None
        if 'kiwi_router' in request.data and request.data.get('kiwi_router') not in ('', None):
            from apps.ai_providers.models import KiwiRouter
            kiwi_router = KiwiRouter.objects.filter(
                pk=request.data.get('kiwi_router'), company=company,
                capability='agent', is_active=True,
            ).first()
            if not kiwi_router:
                return Response({'error': 'Selected KiwiRouter is invalid or inactive.'}, status=status.HTTP_400_BAD_REQUEST)
            agent_config = None
        elif 'kiwi_router' in request.data:
            kiwi_router = None
        if 'agent_config' in request.data and request.data.get('agent_config') not in ('', None):
            from apps.ai_providers.models import AIProviderConfig as APC
            agent_config = APC.objects.filter(
                pk=request.data.get('agent_config'),
                company=company,
                capability=APC.CAPABILITY_AGENT,
            ).first()
            if not agent_config:
                return Response({'error': 'Selected AI agent is invalid.'}, status=status.HTTP_400_BAD_REQUEST)
            kiwi_router = None
        elif 'agent_config' in request.data:
            agent_config = None

        obj, _ = PromptConfig.objects.update_or_create(
            company=company,
            key=key,
            defaults={
                'body': body,
                'label': label,
                'agent_config': agent_config,
                'kiwi_router': kiwi_router,
            },
        )
        return Response(self._serialize_prompt(obj, key, label, default_body))

    def destroy(self, request, pk=None):
        """Reset a prompt to its default by deleting the saved override."""
        PromptConfig.objects.filter(company=default_company_for_user(request.user), key=pk).delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AgentCallLogViewSet(viewsets.GenericViewSet, mixins.ListModelMixin):
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = 'settings.company.view'
    write_permission = 'settings.company.manage'

    def get_queryset(self):
        qs = AgentCallLog.objects.filter(
            company=default_company_for_user(self.request.user),
        )
        p  = self.request.query_params
        if purpose := p.get('purpose'):
            qs = qs.filter(purpose=purpose)
        if success := p.get('success'):
            qs = qs.filter(success=success == 'true')
        return qs[:200]

    def list(self, request, *args, **kwargs):
        from apps.ai_providers.manager import ai_manager
        qs = self.get_queryset()

        # Resolve pricing for cost calculation
        input_price = output_price = None
        try:
            config = ai_manager.active_config(
                'agent', company=default_company_for_user(request.user),
            )
            if config:
                extra = config.extra_config or {}
                input_price  = extra.get('input_price_per_1m')
                output_price = extra.get('output_price_per_1m')
        except Exception:
            pass

        rows = []
        for log in qs:
            input_cost = output_cost = None
            if input_price is not None:
                input_cost = round((log.input_tokens / 1_000_000) * input_price, 8)
            if output_price is not None:
                output_cost = round((log.output_tokens / 1_000_000) * output_price, 8)

            rows.append({
                'id':           log.pk,
                'purpose':      log.purpose,
                'provider':     log.provider,
                'model':        log.model,
                'input_tokens':  log.input_tokens,
                'output_tokens': log.output_tokens,
                'input_cost':   input_cost,
                'output_cost':  output_cost,
                'duration_ms':  log.duration_ms,
                'success':      log.success,
                'error':        log.error,
                'classification_version': log.classification_version,
                'wa_message_id': log.wa_message_id,
                'created_at':   log.created_at.isoformat(),
                'messages':     log.messages,
                'response':     log.response,
            })
        return Response(rows)


class AiParsingLogPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100
    page_query_param = 'page'


class AiParsingLogViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AiParsingLogSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = 'settings.company.view'
    write_permission = 'settings.company.manage'
    pagination_class = AiParsingLogPagination

    def get_queryset(self):
        qs = AiParsingLog.objects.select_related('account', 'chat', 'message').order_by('-created_at')
        qs = scope_queryset_to_visible_accounts(qs, self.request.user, account_field='account')
        p = self.request.query_params
        if account_id := p.get('account'):
            visible_account = _visible_account_or_none(self.request.user, account_id)
            qs = qs.filter(account=visible_account) if visible_account else qs.none()
        if status_ := p.get('status'):
            qs = qs.filter(status=status_)
        if reason := p.get('skip_reason'):
            qs = qs.filter(skip_reason=reason)
        return qs


class AiParseV2LogViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = AiParseV2LogSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = 'settings.company.view'
    write_permission = 'settings.company.manage'
    pagination_class = AiParsingLogPagination

    def get_queryset(self):
        qs = (
            AiParseV2Log.objects
            .select_related('account', 'chat', 'message', 'classification')
            .order_by('-created_at')
        )
        qs = scope_queryset_to_visible_accounts(qs, self.request.user, account_field='account')
        p = self.request.query_params
        if account_id := p.get('account'):
            visible_account = _visible_account_or_none(self.request.user, account_id)
            qs = qs.filter(account=visible_account) if visible_account else qs.none()
        if status_ := p.get('status'):
            qs = qs.filter(status=status_)
        return qs


class V2MatchTrainingViewSet(viewsets.ViewSet):
    """Human-in-the-loop calibration tool for the V2 pass-2 distance thresholds
    (pass2_candidate_max_distance / exact_auto_match_max_distance — see
    trading_settings_service.get_v2_matching_settings). Samples past inquiry
    lines, re-runs candidate retrieval fresh against today's product/alias
    embeddings (not the stale distance stored on the original AiParseV2Log —
    alias coverage changes over time, and calibration should reflect current
    retrieval quality), and records a human verdict per line so the threshold
    values can be checked against ground truth instead of the guessed defaults
    they shipped with."""
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = ANY_MEMBER
    write_permission = 'trading.matches.manage'

    @staticmethod
    def _historical_stock_by_product(log, line_index):
        """Qty/stock_status as they were when this line was ORIGINALLY classified —
        pulled from the JSON candidate_pool baked into the stored pass-2 prompt,
        since live Product.qty has no history of its own and changes over time.
        Only covers products that were actually retrieved back then; a product
        that only shows up in today's fresh retrieval (e.g. because aliases have
        since improved) has no historical record and is reported as such."""
        import json

        for batch in (log.pass2_request or {}).get('batches', []):
            messages = batch.get('messages') or []
            user_message = next((m for m in messages if m.get('role') == 'user'), None)
            if not user_message:
                continue
            try:
                parsed = json.loads(user_message.get('content') or '{}')
            except (ValueError, TypeError):
                continue
            line = next((p for p in parsed.get('products', []) if p.get('line_index') == line_index), None)
            if not line:
                continue
            return {
                c['product_id']: {'qty': c.get('qty'), 'stock_status': c.get('stock_status')}
                for c in parsed.get('candidate_pool', [])
                if c.get('product_id') is not None
            }
        return {}

    @action(detail=False, methods=['get'], url_path='next')
    def next_sample(self, request):
        import random
        from apps.trading.models import AiParseV2Log, V2MatchTrainingSample
        from apps.trading.services.classification_service import _find_v2_candidates

        company = default_company_for_user(request.user)
        if not company:
            return Response({'detail': 'No active company selected.'}, status=status.HTTP_400_BAD_REQUEST)

        pool = request.query_params.get('pool') or 'random'
        if pool not in {'random', 'rejected', 'passed'}:
            return Response({'detail': "pool must be 'random', 'rejected', or 'passed'."}, status=status.HTTP_400_BAD_REQUEST)

        reviewed_pairs = set(
            V2MatchTrainingSample.objects.filter(company=company).values_list('message_id', 'line_index')
        )

        candidate_logs = list(
            AiParseV2Log.objects
            .filter(
                account__communication_account__company=company,
                status=AiParseV2Log.STATUS_COMPLETE,
                classification__isnull=False,
            )
            .select_related('message', 'classification')
            .order_by('?')[:300]
        )
        random.shuffle(candidate_logs)

        def matches_pool(log):
            if pool == 'random':
                return True
            req = log.pass2_request or {}
            rejected = bool(req.get('rejected_by_threshold'))
            if pool == 'rejected':
                return rejected
            return not rejected and not req.get('no_candidate_line_indexes')

        for log in candidate_logs:
            if not matches_pool(log):
                continue
            products = list(log.classification.products or [])
            for line_index, product in enumerate(products):
                if (log.message_id, line_index) in reviewed_pairs:
                    continue
                query_text = (product.get('canonical_name') or product.get('raw_text') or '').strip()
                if not query_text:
                    continue

                candidates = _find_v2_candidates(
                    query_text, company,
                    top_k=8,
                    brand=product.get('brand') or '',
                    attributes=product.get('attributes') or {},
                )
                historical_stock = self._historical_stock_by_product(log, line_index)
                return Response({
                    'message_id': log.message_id,
                    'line_index': line_index,
                    'message_text': log.message.message_text,
                    'query_text': query_text,
                    'ai_product_id': product.get('product_id'),
                    'ai_match_type': product.get('match_type'),
                    'ai_match_reason': product.get('match_reason'),
                    'candidates': [
                        {
                            'product_id': c['product_id'],
                            'name': c['name'],
                            'brand': c['brand'],
                            'distance': c['distance'],
                            'qty_at_review': historical_stock.get(c['product_id'], {}).get('qty'),
                            'stock_status_at_review': historical_stock.get(c['product_id'], {}).get('stock_status'),
                            'seen_in_original_candidates': c['product_id'] in historical_stock,
                        }
                        for c in candidates
                    ],
                })

        return Response({'done': True, 'detail': 'No more unreviewed samples in this pool right now.'})

    @action(detail=False, methods=['post'], url_path='submit')
    def submit_sample(self, request):
        from apps.trading.models import V2MatchTrainingSample
        from apps.whatsapp_bridge.models import WhatsAppMessage

        company = default_company_for_user(request.user)
        if not company:
            return Response({'detail': 'No active company selected.'}, status=status.HTTP_400_BAD_REQUEST)

        message_id = request.data.get('message_id')
        line_index = request.data.get('line_index')
        if message_id is None or line_index is None:
            return Response({'detail': 'message_id and line_index are required.'}, status=status.HTTP_400_BAD_REQUEST)

        message = WhatsAppMessage.objects.filter(pk=message_id).first()
        if not message:
            return Response({'detail': 'Message not found.'}, status=status.HTTP_404_NOT_FOUND)

        candidates = request.data.get('candidates') or []
        correct_product_id = request.data.get('correct_product_id')

        distances = [c['distance'] for c in candidates if c.get('distance') is not None]
        best_distance = min(distances) if distances else None
        correct_distance = next(
            (c['distance'] for c in candidates if c.get('product_id') == correct_product_id),
            None,
        ) if correct_product_id is not None else None

        sample, _created = V2MatchTrainingSample.objects.update_or_create(
            message=message, line_index=line_index,
            defaults={
                'company': company,
                'query_text': request.data.get('query_text') or '',
                'candidates': candidates,
                'ai_product_id': request.data.get('ai_product_id'),
                'ai_match_type': request.data.get('ai_match_type') or '',
                'correct_product_id': correct_product_id,
                'best_distance': best_distance,
                'correct_distance': correct_distance,
                'reviewed_by': request.user,
            },
        )
        return Response({'id': sample.pk}, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path='stats')
    def stats(self, request):
        from apps.trading.models import V2MatchTrainingSample
        from apps.trading.services.trading_settings_service import get_v2_matching_settings

        company = default_company_for_user(request.user)
        if not company:
            return Response({'detail': 'No active company selected.'}, status=status.HTTP_400_BAD_REQUEST)

        samples = V2MatchTrainingSample.objects.filter(company=company).order_by('created_at')
        rows = []
        for s in samples:
            candidates = s.candidates or []
            top_candidate = min(
                (c for c in candidates if c.get('distance') is not None),
                key=lambda c: c['distance'],
                default=None,
            )
            rows.append({
                'distance': s.best_distance,
                'correct_distance': s.correct_distance,
                # The calibration-relevant signal: was the single NEAREST candidate
                # actually the correct one? (Not just "was a correct one somewhere
                # in the list" — the thresholds gate on the nearest distance only.)
                'top_candidate_correct': (
                    top_candidate is not None
                    and s.correct_product_id is not None
                    and top_candidate.get('product_id') == s.correct_product_id
                ),
                'ai_product_id': s.ai_product_id,
                'correct_product_id': s.correct_product_id,
                'ai_was_right': s.ai_product_id == s.correct_product_id,
            })
        return Response({
            'total': len(rows),
            'settings': get_v2_matching_settings(company),
            'samples': rows,
        })


class BuyingInquiryPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


class BuyingInquiryViewSet(viewsets.ModelViewSet):
    serializer_class = BuyingInquirySerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    pagination_class = BuyingInquiryPagination

    def permission_code_for(self, request):
        if request.method in permissions.SAFE_METHODS:
            return 'campaigns.campaigns.view'
        if request.method == 'POST' and self.action in {'create', 'duplicate'}:
            return 'campaigns.campaigns.create'
        if self.action == 'destroy':
            return 'campaigns.campaigns.delete'
        return 'campaigns.campaigns.update'

    def get_queryset(self):
        qs = (
            BuyingInquiry.objects
            .select_related('company', 'created_by', 'image_asset')
            .prefetch_related(
                'products__product',
                'suppliers__contact__account',
                'suppliers__source_product',
                'groups__group__account',
            )
            .order_by('-created_at', '-id')
        )
        qs = _visible_buying_inquiry_queryset(self.request.user, qs)
        if self.action == 'list':
            qs = qs.filter(audience_type=self.request.query_params.get('audience_type') or CampaignAudience.CONTACTS)
        if status_ := self.request.query_params.get('status'):
            qs = qs.filter(status=status_)
        search = (self.request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(products__product__name__icontains=search)
                | Q(products__product__brand__icontains=search)
                | Q(suppliers__contact__display_name__icontains=search)
                | Q(suppliers__contact__push_name__icontains=search)
                | Q(suppliers__contact__phone_number__icontains=search)
            ).distinct()
        return qs

    def perform_create(self, serializer):
        from apps.whatsapp_bridge.models import WhatsAppContact
        account = _visible_account_or_none(self.request.user, self.request.data.get('account'))
        if not account:
            raise ValidationError({'account': 'A visible account is required to create a buying inquiry.'})
        inquiry = serializer.save(account=account)
        # Auto-populate a supplier card for every contact currently tagged 'supplier' or
        # 'both' on this account — the user can add/remove individual suppliers afterward.
        suppliers = WhatsAppContact.objects.filter(account=inquiry.account, role_tags__role='supplier').distinct()
        SupplierQuote.objects.bulk_create([
            SupplierQuote(buying_inquiry=inquiry, supplier=s) for s in suppliers
        ])

    @action(detail=True, methods=['post'], url_path='add-supplier')
    def add_supplier(self, request, pk=None):
        from apps.whatsapp_bridge.models import WhatsAppContact
        inquiry = self.get_object()
        supplier_id = request.data.get('supplier_id')
        if not supplier_id:
            return Response({'error': 'supplier_id is required'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            supplier = WhatsAppContact.objects.get(pk=supplier_id, account=inquiry.account)
        except WhatsAppContact.DoesNotExist:
            return Response({'error': 'Supplier not found for this account'}, status=status.HTTP_404_NOT_FOUND)
        quote, _ = SupplierQuote.objects.get_or_create(buying_inquiry=inquiry, supplier=supplier)
        return Response(SupplierQuoteSerializer(quote).data, status=status.HTTP_201_CREATED)

    def _visible_product(self, product_id):
        product = _visible_product_or_none(self.request.user, product_id)
        if not product:
            raise ValidationError({'product_id': 'A visible product is required.'})
        return product

    def _visible_contact(self, contact_id, company):
        from apps.whatsapp_bridge.models import WhatsAppContact
        if not contact_id:
            raise ValidationError({'contact_id': 'contact_id is required.'})
        contact = scope_queryset_to_visible_accounts(
            WhatsAppContact.objects.select_related('account').filter(pk=contact_id),
            self.request.user,
            account_field='account',
        ).first()
        if not contact:
            raise ValidationError({'contact_id': 'A visible contact is required.'})
        if company_for_whatsapp_account(contact.account) != company:
            raise ValidationError({'contact_id': 'Contact belongs to a different company.'})
        return contact

    def _add_product_row(self, inquiry, product):
        if product.company_id != inquiry.company_id:
            raise ValidationError({'product_id': 'Product belongs to a different company.'})
        row, _ = BuyingInquiryProduct.objects.get_or_create(
            inquiry=inquiry,
            product=product,
            defaults={
                'quantity': product.qty,
                'target_price': product.sale_price,
                'currency': product.currency or '',
            },
        )
        return row

    def create(self, request, *args, **kwargs):
        company = default_company_for_user(request.user)
        if not company:
            return Response({'detail': 'No active company selected.'}, status=status.HTTP_400_BAD_REQUEST)
        name = (request.data.get('name') or '').strip()
        if not name:
            return Response({'name': 'Name is required.'}, status=status.HTTP_400_BAD_REQUEST)
        product_ids = request.data.get('product_ids') or []
        if not isinstance(product_ids, list):
            return Response({'product_ids': 'product_ids must be a list.'}, status=status.HTTP_400_BAD_REQUEST)
        requested_status = request.data.get('status') or BuyingInquiryStatus.OPEN
        if requested_status not in BuyingInquiryStatus.values:
            return Response({'status': 'Invalid buying inquiry status.'}, status=status.HTTP_400_BAD_REQUEST)
        message_mode = _campaign_message_mode(request.data.get('message_mode'))
        direct_message = (request.data.get('direct_message') or '').strip()
        if message_mode == CampaignMessageMode.DIRECT and not direct_message:
            return Response({'direct_message': 'Direct message is required.'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            inquiry = BuyingInquiry.objects.create(
                company=company,
                name=name,
                audience_type=_campaign_audience(request.data.get('audience_type')),
                message_mode=message_mode,
                direct_message=direct_message,
                status=requested_status,
                header_template=request.data.get('header_template') or BuyingInquiry._meta.get_field('header_template').default,
                product_line_template=request.data.get('product_line_template') or BuyingInquiry._meta.get_field('product_line_template').default,
                footer_template=request.data.get('footer_template') or BuyingInquiry._meta.get_field('footer_template').default,
                created_by=request.user,
                closed_at=now() if requested_status == BuyingInquiryStatus.CLOSED else None,
            )
            for product_id in product_ids:
                self._add_product_row(inquiry, self._visible_product(product_id))

        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response(self.get_serializer(inquiry).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='add-group')
    def add_group(self, request, pk=None):
        inquiry = self.get_object()
        if inquiry.audience_type != CampaignAudience.GROUPS:
            raise ValidationError({'detail': 'This buying inquiry targets contacts, not groups.'})
        group = _sendable_campaign_group(request.user, inquiry.company, request.data.get('group_id'))
        row, created = BuyingInquiryGroup.objects.get_or_create(inquiry=inquiry, group=group)
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response(
            {'created': created, 'inquiry': self.get_serializer(inquiry).data},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'], url_path='remove-group')
    def remove_group(self, request, pk=None):
        inquiry = self.get_object()
        removed, _ = inquiry.groups.filter(pk=request.data.get('recipient_id')).delete()
        return Response({'removed': removed})

    @action(detail=True, methods=['post'], url_path='mark-group-sent')
    def mark_group_sent(self, request, pk=None):
        inquiry = self.get_object()
        row = inquiry.groups.filter(pk=request.data.get('recipient_id')).first()
        if not row:
            return Response({'detail': 'Group recipient not found.'}, status=status.HTTP_404_NOT_FOUND)
        row.sent_count = F('sent_count') + 1
        row.last_sent_at = now()
        row.save(update_fields=['sent_count', 'last_sent_at', 'updated_at'])
        row.refresh_from_db()
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response(self.get_serializer(inquiry).data)

    @action(detail=True, methods=['post'], url_path='mark-group-chatlens-click')
    def mark_group_chatlens_click(self, request, pk=None):
        inquiry = self.get_object()
        row = inquiry.groups.filter(pk=request.data.get('recipient_id')).first()
        if not row:
            return Response({'detail': 'Group recipient not found.'}, status=status.HTTP_404_NOT_FOUND)
        row.chatlens_click_count = F('chatlens_click_count') + 1
        row.last_chatlens_clicked_at = now()
        row.save(update_fields=['chatlens_click_count', 'last_chatlens_clicked_at', 'updated_at'])
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response(self.get_serializer(inquiry).data)

    def partial_update(self, request, *args, **kwargs):
        inquiry = self.get_object()
        allowed = {
            'name', 'status', 'message_mode', 'direct_message',
            'header_template', 'product_line_template', 'footer_template',
        }
        update_fields = ['updated_at']
        if 'status' in request.data and request.data['status'] not in BuyingInquiryStatus.values:
            return Response({'status': 'Invalid buying inquiry status.'}, status=status.HTTP_400_BAD_REQUEST)
        requested_message_mode = None
        if 'message_mode' in request.data:
            requested_message_mode = _campaign_message_mode(request.data['message_mode'])
        for field in allowed:
            if field in request.data:
                value = request.data[field]
                if field == 'message_mode':
                    value = requested_message_mode
                elif field == 'direct_message':
                    value = (value or '').strip()
                setattr(inquiry, field, value)
                update_fields.append(field)
        if 'image_asset' in request.data:
            inquiry.image_asset = _campaign_image_asset(request, inquiry.company)
            update_fields.append('image_asset')
        if 'currency_settings' in request.data:
            inquiry.currency_settings = _campaign_currency_settings(request.data['currency_settings'], inquiry.currency_settings)
            update_fields.append('currency_settings')
        if inquiry.message_mode == CampaignMessageMode.DIRECT and not inquiry.direct_message:
            return Response({'direct_message': 'Direct message is required.'}, status=status.HTTP_400_BAD_REQUEST)
        if 'status' in request.data:
            if inquiry.status == BuyingInquiryStatus.CLOSED and inquiry.closed_at is None:
                inquiry.closed_at = now()
                update_fields.append('closed_at')
            elif inquiry.status == BuyingInquiryStatus.OPEN and inquiry.closed_at is not None:
                inquiry.closed_at = None
                update_fields.append('closed_at')
        inquiry.save(update_fields=sorted(set(update_fields)))
        return Response(self.get_serializer(self.get_queryset().get(pk=inquiry.pk)).data)

    @action(detail=True, methods=['post'], url_path='add-product')
    def add_product(self, request, pk=None):
        inquiry = self.get_object()
        row = self._add_product_row(inquiry, self._visible_product(request.data.get('product_id')))
        return Response({'product': row.pk, 'inquiry': self.get_serializer(self.get_queryset().get(pk=inquiry.pk)).data})

    @action(detail=True, methods=['post'], url_path='remove-product')
    def remove_product(self, request, pk=None):
        inquiry = self.get_object()
        product = self._visible_product(request.data.get('product_id'))
        deleted, _ = inquiry.products.filter(product=product).delete()
        return Response({'removed': deleted})

    @action(detail=True, methods=['post'], url_path='duplicate')
    def duplicate(self, request, pk=None):
        source = self.get_object()
        copy = _duplicate_campaign(
            source, request.user,
            extra_fields=('product_name', 'quantity', 'notes'),
            product_model=BuyingInquiryProduct, parent_field='inquiry',
            product_fields=('quantity', 'target_price', 'currency'),
            status=BuyingInquiryStatus.OPEN,
        )
        return Response(self.get_serializer(self.get_queryset().get(pk=copy.pk)).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='auto-add-suppliers')
    def auto_add_suppliers(self, request, pk=None):
        inquiry = self.get_object()
        product = self._visible_product(request.data.get('product_id'))
        if product.company_id != inquiry.company_id:
            raise ValidationError({'product_id': 'Product belongs to a different company.'})

        rows = (
            InquiryProduct.objects
            .filter(company=inquiry.company, product=product, inquiry_type='sell', contact__isnull=False)
            .select_related('contact', 'contact__account')
            .order_by('-first_seen_at', '-id')
        )
        seen_contact_ids = set()
        added = 0
        skipped = 0
        for row in rows:
            if row.contact_id in seen_contact_ids:
                continue
            seen_contact_ids.add(row.contact_id)
            supplier, created = BuyingInquirySupplier.objects.get_or_create(
                inquiry=inquiry,
                contact=row.contact,
                defaults={
                    'source': BuyingInquirySupplierSource.AUTO,
                    'source_product': product,
                    'source_inquiry_product': row,
                },
            )
            if created:
                added += 1
            else:
                skipped += 1

        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({'added': added, 'skipped': skipped, 'inquiry': self.get_serializer(inquiry).data})

    @action(detail=True, methods=['post'], url_path='auto-add-all-suppliers')
    def auto_add_all_suppliers(self, request, pk=None):
        inquiry = self.get_object()
        product_ids = list(inquiry.products.values_list('product_id', flat=True))
        if not product_ids:
            return Response({'product_ids': 'Inquiry has no products to match suppliers against.'}, status=status.HTTP_400_BAD_REQUEST)

        rows = (
            InquiryProduct.objects
            .filter(company=inquiry.company, product_id__in=product_ids, inquiry_type='sell', contact__isnull=False)
            .select_related('contact', 'contact__account')
            .order_by('-first_seen_at', '-id')
        )
        seen_contact_ids = set()
        added = 0
        skipped = 0
        for row in rows:
            if row.contact_id in seen_contact_ids:
                continue
            seen_contact_ids.add(row.contact_id)
            supplier, created = BuyingInquirySupplier.objects.get_or_create(
                inquiry=inquiry,
                contact=row.contact,
                defaults={
                    'source': BuyingInquirySupplierSource.AUTO,
                    'source_product_id': row.product_id,
                    'source_inquiry_product': row,
                },
            )
            if created:
                added += 1
            else:
                skipped += 1

        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({'added': added, 'skipped': skipped, 'inquiry': self.get_serializer(inquiry).data})

    @action(detail=True, methods=['post'], url_path='auto-add-all-suppliers-embedding')
    def auto_add_all_suppliers_embedding(self, request, pk=None):
        """Same discovery as auto-add-all-suppliers, but instead of requiring an exact
        product_id match, ranks 'sell' InquiryProduct rows by cosine distance against
        each inquiry product's own stored embedding (product name + every alias, plus
        raw text embeddings for rows the AI never mapped to an inventory product) —
        same three-way UNION this app already uses for the Market Parties embedding
        search (InquiryProductViewSet.market_parties), just anchored on a known
        product's embedding instead of re-embedding free text."""
        inquiry = self.get_object()
        product_ids = list(inquiry.products.values_list('product_id', flat=True))
        if not product_ids:
            return Response({'product_ids': 'Inquiry has no products to match suppliers against.'}, status=status.HTTP_400_BAD_REQUEST)

        per_product_limit = 15
        matched_row_ids = []
        try:
            with _db_conn.cursor() as cursor:
                for anchor_id in product_ids:
                    cursor.execute(
                        """
                        WITH scored AS (
                            SELECT ip.id AS inquiry_product_id,
                                   (pe.embedding <=> (SELECT embedding FROM product_embedding WHERE product_id = %(anchor_id)s)) AS distance
                            FROM trading_inquiry_product ip
                            JOIN product_embedding pe ON pe.product_id = ip.product_id
                            WHERE ip.company_id = %(company_id)s
                              AND ip.inquiry_type = 'sell'
                              AND ip.contact_id IS NOT NULL
                              AND ip.product_id IS NOT NULL
                              AND pe.embedding IS NOT NULL

                            UNION ALL

                            SELECT ip.id AS inquiry_product_id,
                                   (pae.embedding <=> (SELECT embedding FROM product_embedding WHERE product_id = %(anchor_id)s)) AS distance
                            FROM trading_inquiry_product ip
                            JOIN trading_product_alias pa ON pa.product_id = ip.product_id
                            JOIN product_alias_embedding pae ON pae.alias_id = pa.id
                            WHERE ip.company_id = %(company_id)s
                              AND ip.inquiry_type = 'sell'
                              AND ip.contact_id IS NOT NULL
                              AND ip.product_id IS NOT NULL
                              AND pae.embedding IS NOT NULL

                            UNION ALL

                            SELECT ip.id AS inquiry_product_id,
                                   (ip.embedding <=> (SELECT embedding FROM product_embedding WHERE product_id = %(anchor_id)s)) AS distance
                            FROM trading_inquiry_product ip
                            WHERE ip.company_id = %(company_id)s
                              AND ip.inquiry_type = 'sell'
                              AND ip.contact_id IS NOT NULL
                              AND ip.product_id IS NULL
                              AND ip.embedding IS NOT NULL
                        )
                        SELECT inquiry_product_id, MIN(distance) AS best_distance
                        FROM scored
                        WHERE distance IS NOT NULL
                        GROUP BY inquiry_product_id
                        ORDER BY best_distance ASC
                        LIMIT %(limit)s
                        """,
                        {'anchor_id': anchor_id, 'company_id': inquiry.company_id, 'limit': per_product_limit},
                    )
                    matched_row_ids.extend(row_id for row_id, _ in cursor.fetchall())
        except Exception as exc:
            logger.exception('auto_add_all_suppliers_embedding | inquiry_id=%s failed', inquiry.pk)
            return Response({'detail': f'Embedding search unavailable: {exc}'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        rows_by_id = {
            row.pk: row
            for row in InquiryProduct.objects.filter(pk__in=matched_row_ids).select_related('contact')
        }
        seen_contact_ids = set()
        added = 0
        skipped = 0
        for row_id in matched_row_ids:
            row = rows_by_id.get(row_id)
            if not row or not row.contact_id or row.contact_id in seen_contact_ids:
                continue
            seen_contact_ids.add(row.contact_id)
            supplier, created = BuyingInquirySupplier.objects.get_or_create(
                inquiry=inquiry,
                contact=row.contact,
                defaults={
                    'source': BuyingInquirySupplierSource.AUTO,
                    'source_product_id': row.product_id,
                    'source_inquiry_product': row,
                },
            )
            if created:
                added += 1
            else:
                skipped += 1

        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({'added': added, 'skipped': skipped, 'inquiry': self.get_serializer(inquiry).data})

    @action(detail=True, methods=['post'], url_path='add-all-tagged-suppliers')
    def add_all_tagged_suppliers(self, request, pk=None):
        """Adds every contact tagged 'supplier' on the inquiry's company — including
        contacts also tagged 'customer' (i.e. 'both'), since a 'both' contact still
        carries the 'supplier' role_tags row (see ContactRoleTag /
        apps/whatsapp_bridge/migrations/0024). No inquiry-product matching at all —
        pure role-tag membership, same source BuyingInquiryViewSet.perform_create
        already draws from for the initial SupplierQuote auto-populate."""
        inquiry = self.get_object()
        added, skipped = self._add_tagged_suppliers(inquiry, strict=False)
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({'added': added, 'skipped': skipped, 'inquiry': self.get_serializer(inquiry).data})

    @action(detail=True, methods=['post'], url_path='add-all-tagged-suppliers-strict')
    def add_all_tagged_suppliers_strict(self, request, pk=None):
        """Same as add-all-tagged-suppliers, but excludes contacts also tagged
        'customer' — supplier-only, not 'both'."""
        inquiry = self.get_object()
        added, skipped = self._add_tagged_suppliers(inquiry, strict=True)
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({'added': added, 'skipped': skipped, 'inquiry': self.get_serializer(inquiry).data})

    def _add_tagged_suppliers(self, inquiry, strict):
        from apps.whatsapp_bridge.models import WhatsAppContact

        contacts = WhatsAppContact.objects.filter(
            account__communication_account__company=inquiry.company,
            role_tags__role='supplier',
        )
        if strict:
            contacts = contacts.exclude(role_tags__role='customer')
        contact_ids = list(contacts.values_list('id', flat=True).distinct())
        return self._bulk_add_suppliers(inquiry, contact_ids)

    @action(detail=True, methods=['post'], url_path='add-all-previously-contacted-suppliers')
    def add_all_previously_contacted_suppliers(self, request, pk=None):
        """Adds every contact who was actually sent a previous buying inquiry — 'sent'
        meaning the WA button was clicked (sent_count > 0, see mark_sent), not just
        added to a list — from any other buying inquiry on this company. A track
        record of suppliers who were genuinely reached before, independent of
        product/tag matching."""
        inquiry = self.get_object()
        contact_ids = list(
            BuyingInquirySupplier.objects
            .filter(inquiry__company=inquiry.company, sent_count__gt=0)
            .exclude(inquiry=inquiry)
            .values_list('contact_id', flat=True)
            .distinct()
        )
        added, skipped = self._bulk_add_suppliers(inquiry, contact_ids)
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({'added': added, 'skipped': skipped, 'inquiry': self.get_serializer(inquiry).data})

    def _bulk_add_suppliers(self, inquiry, contact_ids, source=BuyingInquirySupplierSource.AUTO):
        existing_contact_ids = set(inquiry.suppliers.values_list('contact_id', flat=True))
        new_contact_ids = [cid for cid in contact_ids if cid not in existing_contact_ids]

        BuyingInquirySupplier.objects.bulk_create(
            [
                BuyingInquirySupplier(inquiry=inquiry, contact_id=cid, source=source)
                for cid in new_contact_ids
            ],
            ignore_conflicts=True,
        )
        added = len(new_contact_ids)
        skipped = len(contact_ids) - added
        return added, skipped

    @action(detail=True, methods=['post'], url_path='add-list')
    def add_list(self, request, pk=None):
        """Copy a saved customer or group list into this inquiry's recipients."""
        inquiry = self.get_object()
        campaign_list = campaign_list_for(inquiry, request.data.get('list_id'))
        ids, unavailable = usable_member_ids(campaign_list, request.user)
        added, skipped = self._add_recipient_ids(inquiry, ids)
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({
            'added': added, 'skipped': skipped, 'unavailable': unavailable,
            'inquiry': self.get_serializer(inquiry).data,
        })

    def _add_recipient_ids(self, inquiry, ids):
        if inquiry.audience_type == CampaignAudience.GROUPS:
            return add_campaign_groups(BuyingInquiryGroup, 'inquiry', inquiry, ids)
        return self._bulk_add_suppliers(inquiry, ids, source=BuyingInquirySupplierSource.MANUAL)

    @action(detail=True, methods=['get'], url_path='image')
    def image(self, request, pk=None):
        """The campaign's image file, for previews; same company scoping as the campaign."""
        return _campaign_image_response(self.get_object())

    @action(detail=True, methods=['post'], url_path='add-product-list')
    def add_product_list(self, request, pk=None):
        """Add a saved product list's products to this campaign; with `replace` true the
        campaign's current products are removed first, so it holds exactly the list."""
        inquiry = self.get_object()
        product_list = product_list_for(inquiry, request.data.get('list_id'))
        replace = replace_flag(request.data)
        ids, unavailable = usable_member_ids(product_list, request.user)
        with transaction.atomic():
            removed, added, skipped = apply_product_list(inquiry, ids, self._add_product_row, replace)
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({
            'removed': removed, 'added': added, 'skipped': skipped, 'unavailable': unavailable,
            'inquiry': self.get_serializer(inquiry).data,
        })

    @action(detail=True, methods=['post'], url_path='remove-all-products')
    def remove_all_products(self, request, pk=None):
        inquiry = self.get_object()
        removed, _ = inquiry.products.all().delete()
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({'removed': removed, 'inquiry': self.get_serializer(inquiry).data})

    @action(detail=True, methods=['post'], url_path='remove-all-suppliers')
    def remove_all_suppliers(self, request, pk=None):
        inquiry = self.get_object()
        removed, _ = inquiry.suppliers.all().delete()
        inquiry = self.get_queryset().get(pk=inquiry.pk)
        return Response({'removed': removed, 'inquiry': self.get_serializer(inquiry).data})

    @action(detail=True, methods=['post'], url_path='add-supplier')
    def add_supplier(self, request, pk=None):
        inquiry = self.get_object()
        contact = self._visible_contact(request.data.get('contact_id') or request.data.get('supplier_id'), inquiry.company)
        supplier, created = BuyingInquirySupplier.objects.get_or_create(
            inquiry=inquiry,
            contact=contact,
            defaults={'source': BuyingInquirySupplierSource.MANUAL},
        )
        status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(BuyingInquirySupplierSerializer(supplier).data, status=status_code)

    @action(detail=True, methods=['post'], url_path='remove-supplier')
    def remove_supplier(self, request, pk=None):
        inquiry = self.get_object()
        supplier_id = request.data.get('supplier_id')
        if not supplier_id:
            return Response({'supplier_id': 'supplier_id is required.'}, status=status.HTTP_400_BAD_REQUEST)
        deleted, _ = inquiry.suppliers.filter(pk=supplier_id).delete()
        if not deleted:
            return Response({'detail': 'Supplier row not found for this inquiry.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({'removed': deleted})

    @action(detail=True, methods=['post'], url_path='mark-sent')
    def mark_sent(self, request, pk=None):
        inquiry = self.get_object()
        supplier_id = request.data.get('supplier_id')
        try:
            supplier = inquiry.suppliers.select_related('contact', 'contact__account', 'source_product').get(pk=supplier_id)
        except BuyingInquirySupplier.DoesNotExist:
            return Response({'detail': 'Supplier row not found for this inquiry.'}, status=status.HTTP_404_NOT_FOUND)
        supplier.sent_count = F('sent_count') + 1
        supplier.last_sent_at = now()
        supplier.save(update_fields=['sent_count', 'last_sent_at', 'updated_at'])
        supplier.refresh_from_db()
        return Response(BuyingInquirySupplierSerializer(supplier).data)

    @action(detail=True, methods=['post'], url_path='mark-supplier-chatlens-click')
    def mark_supplier_chatlens_click(self, request, pk=None):
        inquiry = self.get_object()
        supplier_id = request.data.get('supplier_id')
        try:
            supplier = inquiry.suppliers.select_related(
                'contact', 'contact__account', 'source_product',
            ).get(pk=supplier_id)
        except BuyingInquirySupplier.DoesNotExist:
            return Response(
                {'detail': 'Supplier row not found for this inquiry.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        supplier.chatlens_click_count = F('chatlens_click_count') + 1
        supplier.last_chatlens_clicked_at = now()
        supplier.save(update_fields=['chatlens_click_count', 'last_chatlens_clicked_at', 'updated_at'])
        supplier.refresh_from_db()
        return Response(BuyingInquirySupplierSerializer(supplier).data)

    @action(detail=True, methods=['post'], url_path='close')
    def close(self, request, pk=None):
        inquiry = self.get_object()
        inquiry.status = BuyingInquiryStatus.CLOSED
        inquiry.closed_at = now()
        inquiry.save(update_fields=['status', 'closed_at', 'updated_at'])
        return Response(self.get_serializer(self.get_queryset().get(pk=inquiry.pk)).data)


class SellingOfferPagination(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


class SellingOfferViewSet(viewsets.ModelViewSet):
    serializer_class = SellingOfferSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]

    def permission_code_for(self, request):
        if request.method in permissions.SAFE_METHODS:
            return 'campaigns.campaigns.view'
        if request.method == 'POST' and self.action in {'create', 'create_full_price_list', 'duplicate'}:
            return 'campaigns.campaigns.create'
        if self.action == 'destroy':
            return 'campaigns.campaigns.delete'
        return 'campaigns.campaigns.update'

    _FORMAT_POSITIONS = {'prefix', 'suffix'}

    @staticmethod
    def _template_value(data, field, default):
        if field not in data:
            return default
        value = data.get(field)
        return '' if value is None else str(value)

    @classmethod
    def _format_position(cls, value):
        return value if value in cls._FORMAT_POSITIONS else 'prefix'
    pagination_class = SellingOfferPagination

    def get_queryset(self):
        qs = (
            SellingOffer.objects
            .select_related('company', 'created_by', 'image_asset')
            .prefetch_related(
                'products__product',
                'products__product__attribute_set',
                'customers__contact__account',
                'customers__source_product',
                'groups__group__account',
            )
            .order_by('-created_at', '-id')
        )
        qs = _visible_selling_offer_queryset(self.request.user, qs)
        if self.action == 'list':
            qs = qs.filter(audience_type=self.request.query_params.get('audience_type') or CampaignAudience.CONTACTS)
        if status_ := self.request.query_params.get('status'):
            qs = qs.filter(status=status_)
        search = (self.request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(products__product__name__icontains=search)
                | Q(products__product__brand__icontains=search)
                | Q(customers__contact__display_name__icontains=search)
                | Q(customers__contact__push_name__icontains=search)
                | Q(customers__contact__phone_number__icontains=search)
            ).distinct()
        return qs

    def _visible_product(self, product_id):
        product = _visible_product_or_none(self.request.user, product_id)
        if not product:
            raise ValidationError({'product_id': 'A visible product is required.'})
        return product

    def _visible_contact(self, contact_id, company):
        from apps.whatsapp_bridge.models import WhatsAppContact
        if not contact_id:
            raise ValidationError({'contact_id': 'contact_id is required.'})
        contact = scope_queryset_to_visible_accounts(
            WhatsAppContact.objects.select_related('account').filter(pk=contact_id),
            self.request.user,
            account_field='account',
        ).first()
        if not contact:
            raise ValidationError({'contact_id': 'A visible contact is required.'})
        if company_for_whatsapp_account(contact.account) != company:
            raise ValidationError({'contact_id': 'Contact belongs to a different company.'})
        return contact

    def _add_product_row(self, offer, product):
        if product.company_id != offer.company_id:
            raise ValidationError({'product_id': 'Product belongs to a different company.'})
        row, _ = SellingOfferProduct.objects.get_or_create(
            offer=offer,
            product=product,
            defaults={
                'quantity': product.qty,
                'price': product.sale_price,
                'currency': product.currency or '',
            },
        )
        return row

    def _create_offer_from_request(self, request, company, product_ids=None):
        name = (request.data.get('name') or '').strip()
        if not name:
            raise ValidationError({'name': 'Name is required.'})
        requested_status = request.data.get('status') or SellingOfferStatus.OPEN
        if requested_status not in SellingOfferStatus.values:
            raise ValidationError({'status': 'Invalid selling offer status.'})
        message_mode = _campaign_message_mode(request.data.get('message_mode'))
        direct_message = (request.data.get('direct_message') or '').strip()
        if message_mode == CampaignMessageMode.DIRECT and not direct_message:
            raise ValidationError({'direct_message': 'Direct message is required.'})
        offer = SellingOffer.objects.create(
            company=company,
            name=name,
            audience_type=_campaign_audience(request.data.get('audience_type')),
            message_mode=message_mode,
            direct_message=direct_message,
            status=requested_status,
            header_template=self._template_value(request.data, 'header_template', SellingOffer._meta.get_field('header_template').default),
            product_line_template=self._template_value(request.data, 'product_line_template', SellingOffer._meta.get_field('product_line_template').default),
            footer_template=self._template_value(request.data, 'footer_template', SellingOffer._meta.get_field('footer_template').default),
            send_flag=bool(request.data.get('send_flag', False)),
            flag_position=self._format_position(request.data.get('flag_position')),
            send_color=bool(request.data.get('send_color', False)),
            color_position=self._format_position(request.data.get('color_position')),
            created_by=request.user,
            closed_at=now() if requested_status == SellingOfferStatus.CLOSED else None,
        )
        if product_ids is not None:
            for product_id in product_ids:
                self._add_product_row(offer, self._visible_product(product_id))
        return offer

    @action(detail=True, methods=['post'], url_path='add-group')
    def add_group(self, request, pk=None):
        offer = self.get_object()
        if offer.audience_type != CampaignAudience.GROUPS:
            raise ValidationError({'detail': 'This selling offer targets contacts, not groups.'})
        group = _sendable_campaign_group(request.user, offer.company, request.data.get('group_id'))
        row, created = SellingOfferGroup.objects.get_or_create(offer=offer, group=group)
        offer = self.get_queryset().get(pk=offer.pk)
        return Response(
            {'created': created, 'offer': self.get_serializer(offer).data},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=True, methods=['post'], url_path='remove-group')
    def remove_group(self, request, pk=None):
        offer = self.get_object()
        removed, _ = offer.groups.filter(pk=request.data.get('recipient_id')).delete()
        return Response({'removed': removed})

    @action(detail=True, methods=['post'], url_path='mark-group-sent')
    def mark_group_sent(self, request, pk=None):
        offer = self.get_object()
        row = offer.groups.filter(pk=request.data.get('recipient_id')).first()
        if not row:
            return Response({'detail': 'Group recipient not found.'}, status=status.HTTP_404_NOT_FOUND)
        row.sent_count = F('sent_count') + 1
        row.last_sent_at = now()
        row.save(update_fields=['sent_count', 'last_sent_at', 'updated_at'])
        row.refresh_from_db()
        offer = self.get_queryset().get(pk=offer.pk)
        return Response(self.get_serializer(offer).data)

    @action(detail=True, methods=['post'], url_path='mark-group-chatlens-click')
    def mark_group_chatlens_click(self, request, pk=None):
        offer = self.get_object()
        row = offer.groups.filter(pk=request.data.get('recipient_id')).first()
        if not row:
            return Response({'detail': 'Group recipient not found.'}, status=status.HTTP_404_NOT_FOUND)
        row.chatlens_click_count = F('chatlens_click_count') + 1
        row.last_chatlens_clicked_at = now()
        row.save(update_fields=['chatlens_click_count', 'last_chatlens_clicked_at', 'updated_at'])
        offer = self.get_queryset().get(pk=offer.pk)
        return Response(self.get_serializer(offer).data)

    def create(self, request, *args, **kwargs):
        company = default_company_for_user(request.user)
        if not company:
            return Response({'detail': 'No active company selected.'}, status=status.HTTP_400_BAD_REQUEST)
        product_ids = request.data.get('product_ids') or []
        if not isinstance(product_ids, list):
            return Response({'product_ids': 'product_ids must be a list.'}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            offer = self._create_offer_from_request(request, company, product_ids=product_ids)

        offer = self.get_queryset().get(pk=offer.pk)
        return Response(self.get_serializer(offer).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='create-full-price-list')
    def create_full_price_list(self, request):
        company = default_company_for_user(request.user)
        if not company:
            return Response({'detail': 'No active company selected.'}, status=status.HTTP_400_BAD_REQUEST)

        from apps.trading.models import FormattedPriceList

        price_list = FormattedPriceList.get_current(company=company)
        price_list_body = (price_list.body if price_list else '').strip()
        if not price_list_body:
            return Response(
                {'price_list': 'No formatted price list is available. Regenerate the price list first.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        products = list(
            Product.objects
            .filter(company=company, is_active=True, qty__gt=0, sale_price__isnull=False)
            .order_by('brand', 'category', 'name', 'id')
        )
        if not products:
            return Response({'product_ids': 'No in-stock priced inventory products found.'}, status=status.HTTP_400_BAD_REQUEST)

        wtb_rows = (
            InquiryProduct.objects
            .filter(company=company, inquiry_type='buy', contact__isnull=False)
            .select_related('contact', 'contact__account')
            .order_by('-first_seen_at', '-id')
        )

        with transaction.atomic():
            offer = self._create_offer_from_request(request, company)
            offer.header_template = price_list_body
            offer.product_line_template = ''
            offer.footer_template = ''
            offer.send_flag = False
            offer.send_color = False
            offer.save(update_fields=[
                'header_template', 'product_line_template', 'footer_template',
                'send_flag', 'send_color', 'updated_at',
            ])
            SellingOfferProduct.objects.bulk_create(
                [
                    SellingOfferProduct(
                        offer=offer,
                        product=product,
                        quantity=product.qty,
                        price=product.sale_price,
                        currency=product.currency or '',
                    )
                    for product in products
                ],
                ignore_conflicts=True,
            )
            seen_contact_ids = set()
            customer_rows = []
            for row in wtb_rows:
                if row.contact_id in seen_contact_ids:
                    continue
                seen_contact_ids.add(row.contact_id)
                customer_rows.append(SellingOfferCustomer(
                    offer=offer,
                    contact=row.contact,
                    source=SellingOfferCustomerSource.AUTO,
                    source_inquiry_product=row,
                ))
            SellingOfferCustomer.objects.bulk_create(customer_rows, ignore_conflicts=True)

        offer = self.get_queryset().get(pk=offer.pk)
        return Response({
            'product_count': len(products),
            'customer_count': len(seen_contact_ids),
            'offer': self.get_serializer(offer).data,
        }, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        offer = self.get_object()
        allowed = {
            'name', 'status', 'message_mode', 'direct_message',
            'header_template', 'product_line_template', 'footer_template',
            'send_flag', 'flag_position', 'send_color', 'color_position',
        }
        update_fields = ['updated_at']
        if 'status' in request.data and request.data['status'] not in SellingOfferStatus.values:
            return Response({'status': 'Invalid selling offer status.'}, status=status.HTTP_400_BAD_REQUEST)
        requested_message_mode = None
        if 'message_mode' in request.data:
            requested_message_mode = _campaign_message_mode(request.data['message_mode'])
        for field in allowed:
            if field in request.data:
                value = request.data[field]
                if field == 'message_mode':
                    value = requested_message_mode
                elif field in {'flag_position', 'color_position'}:
                    value = self._format_position(value)
                elif field in {'send_flag', 'send_color'}:
                    value = bool(value)
                elif field in {'header_template', 'product_line_template', 'footer_template'}:
                    value = '' if value is None else str(value)
                elif field == 'direct_message':
                    value = (value or '').strip()
                setattr(offer, field, value)
                update_fields.append(field)
        if 'image_asset' in request.data:
            offer.image_asset = _campaign_image_asset(request, offer.company)
            update_fields.append('image_asset')
        if 'currency_settings' in request.data:
            offer.currency_settings = _campaign_currency_settings(request.data['currency_settings'], offer.currency_settings)
            update_fields.append('currency_settings')
        if offer.message_mode == CampaignMessageMode.DIRECT and not offer.direct_message:
            return Response({'direct_message': 'Direct message is required.'}, status=status.HTTP_400_BAD_REQUEST)
        if 'status' in request.data:
            if offer.status == SellingOfferStatus.CLOSED and offer.closed_at is None:
                offer.closed_at = now()
                update_fields.append('closed_at')
            elif offer.status == SellingOfferStatus.OPEN and offer.closed_at is not None:
                offer.closed_at = None
                update_fields.append('closed_at')
        offer.save(update_fields=sorted(set(update_fields)))
        return Response(self.get_serializer(self.get_queryset().get(pk=offer.pk)).data)

    @action(detail=True, methods=['post'], url_path='duplicate')
    def duplicate(self, request, pk=None):
        source = self.get_object()
        copy = _duplicate_campaign(
            source, request.user,
            extra_fields=('send_flag', 'flag_position', 'send_color', 'color_position'),
            product_model=SellingOfferProduct, parent_field='offer',
            product_fields=('quantity', 'price', 'currency'),
            status=SellingOfferStatus.OPEN,
        )
        return Response(self.get_serializer(self.get_queryset().get(pk=copy.pk)).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='add-product')
    def add_product(self, request, pk=None):
        offer = self.get_object()
        row = self._add_product_row(offer, self._visible_product(request.data.get('product_id')))
        return Response({'product': row.pk, 'offer': self.get_serializer(self.get_queryset().get(pk=offer.pk)).data})

    @action(detail=True, methods=['post'], url_path='remove-product')
    def remove_product(self, request, pk=None):
        offer = self.get_object()
        product = self._visible_product(request.data.get('product_id'))
        deleted, _ = offer.products.filter(product=product).delete()
        return Response({'removed': deleted})

    @action(detail=True, methods=['post'], url_path='auto-add-customers')
    def auto_add_customers(self, request, pk=None):
        offer = self.get_object()
        product = self._visible_product(request.data.get('product_id'))
        if product.company_id != offer.company_id:
            raise ValidationError({'product_id': 'Product belongs to a different company.'})

        rows = (
            InquiryProduct.objects
            .filter(company=offer.company, product=product, inquiry_type='buy', contact__isnull=False)
            .select_related('contact', 'contact__account')
            .order_by('-first_seen_at', '-id')
        )
        seen_contact_ids = set()
        added = 0
        skipped = 0
        for row in rows:
            if row.contact_id in seen_contact_ids:
                continue
            seen_contact_ids.add(row.contact_id)
            customer, created = SellingOfferCustomer.objects.get_or_create(
                offer=offer,
                contact=row.contact,
                defaults={
                    'source': SellingOfferCustomerSource.AUTO,
                    'source_product': product,
                    'source_inquiry_product': row,
                },
            )
            if created:
                added += 1
            else:
                skipped += 1

        offer = self.get_queryset().get(pk=offer.pk)
        return Response({'added': added, 'skipped': skipped, 'offer': self.get_serializer(offer).data})

    @action(detail=True, methods=['post'], url_path='auto-add-all-customers')
    def auto_add_all_customers(self, request, pk=None):
        offer = self.get_object()
        product_ids = list(offer.products.values_list('product_id', flat=True))
        if not product_ids:
            return Response(
                {'product_ids': 'Offer has no products to match customers against.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        rows = (
            InquiryProduct.objects
            .filter(company=offer.company, product_id__in=product_ids, inquiry_type='buy', contact__isnull=False)
            .select_related('contact')
            .order_by('-first_seen_at', '-id')
        )
        contact_rows = {}
        for row in rows:
            contact_rows.setdefault(row.contact_id, row)
        added, skipped = self._bulk_add_customers(offer, contact_rows.keys(), contact_rows)
        offer = self.get_queryset().get(pk=offer.pk)
        return Response({'added': added, 'skipped': skipped, 'offer': self.get_serializer(offer).data})

    @action(detail=True, methods=['post'], url_path='auto-add-all-customers-embedding')
    def auto_add_all_customers_embedding(self, request, pk=None):
        offer = self.get_object()
        product_ids = list(offer.products.values_list('product_id', flat=True))
        if not product_ids:
            return Response(
                {'product_ids': 'Offer has no products to match customers against.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        matched_row_ids = []
        try:
            with _db_conn.cursor() as cursor:
                for anchor_id in product_ids:
                    cursor.execute(
                        """
                        WITH scored AS (
                            SELECT ip.id AS inquiry_product_id,
                                   (pe.embedding <=> (SELECT embedding FROM product_embedding WHERE product_id = %(anchor_id)s)) AS distance
                            FROM trading_inquiry_product ip
                            JOIN product_embedding pe ON pe.product_id = ip.product_id
                            WHERE ip.company_id = %(company_id)s AND ip.inquiry_type = 'buy'
                              AND ip.contact_id IS NOT NULL AND ip.product_id IS NOT NULL AND pe.embedding IS NOT NULL
                            UNION ALL
                            SELECT ip.id, (pae.embedding <=> (SELECT embedding FROM product_embedding WHERE product_id = %(anchor_id)s))
                            FROM trading_inquiry_product ip
                            JOIN trading_product_alias pa ON pa.product_id = ip.product_id
                            JOIN product_alias_embedding pae ON pae.alias_id = pa.id
                            WHERE ip.company_id = %(company_id)s AND ip.inquiry_type = 'buy'
                              AND ip.contact_id IS NOT NULL AND ip.product_id IS NOT NULL AND pae.embedding IS NOT NULL
                            UNION ALL
                            SELECT ip.id, (ip.embedding <=> (SELECT embedding FROM product_embedding WHERE product_id = %(anchor_id)s))
                            FROM trading_inquiry_product ip
                            WHERE ip.company_id = %(company_id)s AND ip.inquiry_type = 'buy'
                              AND ip.contact_id IS NOT NULL AND ip.product_id IS NULL AND ip.embedding IS NOT NULL
                        )
                        SELECT inquiry_product_id, MIN(distance) AS best_distance
                        FROM scored WHERE distance IS NOT NULL
                        GROUP BY inquiry_product_id ORDER BY best_distance ASC LIMIT 15
                        """,
                        {'anchor_id': anchor_id, 'company_id': offer.company_id},
                    )
                    matched_row_ids.extend(row_id for row_id, _ in cursor.fetchall())
        except Exception as exc:
            logger.exception('auto_add_all_customers_embedding | offer_id=%s failed', offer.pk)
            return Response({'detail': f'Embedding search unavailable: {exc}'}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        rows_by_id = {
            row.pk: row
            for row in InquiryProduct.objects.filter(pk__in=matched_row_ids).select_related('contact')
        }
        contact_rows = {}
        for row_id in matched_row_ids:
            row = rows_by_id.get(row_id)
            if row and row.contact_id:
                contact_rows.setdefault(row.contact_id, row)
        added, skipped = self._bulk_add_customers(offer, contact_rows.keys(), contact_rows)
        offer = self.get_queryset().get(pk=offer.pk)
        return Response({'added': added, 'skipped': skipped, 'offer': self.get_serializer(offer).data})

    @action(detail=True, methods=['post'], url_path='add-all-tagged-customers')
    def add_all_tagged_customers(self, request, pk=None):
        return self._add_tagged_customers_response(self.get_object(), strict=False)

    @action(detail=True, methods=['post'], url_path='add-all-tagged-customers-strict')
    def add_all_tagged_customers_strict(self, request, pk=None):
        return self._add_tagged_customers_response(self.get_object(), strict=True)

    def _add_tagged_customers_response(self, offer, strict):
        from apps.whatsapp_bridge.models import WhatsAppContact

        contacts = WhatsAppContact.objects.filter(
            account__communication_account__company=offer.company,
            role_tags__role='customer',
        )
        if strict:
            contacts = contacts.exclude(role_tags__role='supplier')
        contact_ids = list(contacts.values_list('id', flat=True).distinct())
        added, skipped = self._bulk_add_customers(offer, contact_ids)
        offer = self.get_queryset().get(pk=offer.pk)
        return Response({'added': added, 'skipped': skipped, 'offer': self.get_serializer(offer).data})

    @action(detail=True, methods=['post'], url_path='add-all-previously-contacted-customers')
    def add_all_previously_contacted_customers(self, request, pk=None):
        offer = self.get_object()
        contact_ids = list(
            SellingOfferCustomer.objects
            .filter(offer__company=offer.company, sent_count__gt=0)
            .exclude(offer=offer)
            .values_list('contact_id', flat=True)
            .distinct()
        )
        added, skipped = self._bulk_add_customers(offer, contact_ids)
        offer = self.get_queryset().get(pk=offer.pk)
        return Response({'added': added, 'skipped': skipped, 'offer': self.get_serializer(offer).data})

    def _bulk_add_customers(self, offer, contact_ids, source_rows=None, source=SellingOfferCustomerSource.AUTO):
        contact_ids = list(contact_ids)
        existing_ids = set(offer.customers.values_list('contact_id', flat=True))
        new_ids = [contact_id for contact_id in contact_ids if contact_id not in existing_ids]
        source_rows = source_rows or {}
        SellingOfferCustomer.objects.bulk_create(
            [
                SellingOfferCustomer(
                    offer=offer,
                    contact_id=contact_id,
                    source=source,
                    source_product_id=getattr(source_rows.get(contact_id), 'product_id', None),
                    source_inquiry_product=source_rows.get(contact_id),
                )
                for contact_id in new_ids
            ],
            ignore_conflicts=True,
        )
        return len(new_ids), len(contact_ids) - len(new_ids)

    @action(detail=True, methods=['post'], url_path='add-list')
    def add_list(self, request, pk=None):
        """Copy a saved customer or group list into this offer's recipients."""
        offer = self.get_object()
        campaign_list = campaign_list_for(offer, request.data.get('list_id'))
        ids, unavailable = usable_member_ids(campaign_list, request.user)
        added, skipped = self._add_recipient_ids(offer, ids)
        offer = self.get_queryset().get(pk=offer.pk)
        return Response({
            'added': added, 'skipped': skipped, 'unavailable': unavailable,
            'offer': self.get_serializer(offer).data,
        })

    def _add_recipient_ids(self, offer, ids):
        if offer.audience_type == CampaignAudience.GROUPS:
            return add_campaign_groups(SellingOfferGroup, 'offer', offer, ids)
        return self._bulk_add_customers(offer, ids, source=SellingOfferCustomerSource.MANUAL)

    @action(detail=True, methods=['get'], url_path='image')
    def image(self, request, pk=None):
        """The campaign's image file, for previews; same company scoping as the campaign."""
        return _campaign_image_response(self.get_object())

    @action(detail=True, methods=['post'], url_path='add-product-list')
    def add_product_list(self, request, pk=None):
        """Add a saved product list's products to this campaign; with `replace` true the
        campaign's current products are removed first, so it holds exactly the list."""
        offer = self.get_object()
        product_list = product_list_for(offer, request.data.get('list_id'))
        replace = replace_flag(request.data)
        ids, unavailable = usable_member_ids(product_list, request.user)
        with transaction.atomic():
            removed, added, skipped = apply_product_list(offer, ids, self._add_product_row, replace)
        offer = self.get_queryset().get(pk=offer.pk)
        return Response({
            'removed': removed, 'added': added, 'skipped': skipped, 'unavailable': unavailable,
            'offer': self.get_serializer(offer).data,
        })

    @action(detail=True, methods=['post'], url_path='remove-all-products')
    def remove_all_products(self, request, pk=None):
        offer = self.get_object()
        removed, _ = offer.products.all().delete()
        offer = self.get_queryset().get(pk=offer.pk)
        return Response({'removed': removed, 'offer': self.get_serializer(offer).data})

    @action(detail=True, methods=['post'], url_path='remove-all-customers')
    def remove_all_customers(self, request, pk=None):
        offer = self.get_object()
        removed, _ = offer.customers.all().delete()
        offer = self.get_queryset().get(pk=offer.pk)
        return Response({'removed': removed, 'offer': self.get_serializer(offer).data})

    @action(detail=True, methods=['post'], url_path='add-customer')
    def add_customer(self, request, pk=None):
        offer = self.get_object()
        contact = self._visible_contact(request.data.get('contact_id'), offer.company)
        customer, created = SellingOfferCustomer.objects.get_or_create(
            offer=offer,
            contact=contact,
            defaults={'source': SellingOfferCustomerSource.MANUAL},
        )
        status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
        return Response(SellingOfferCustomerSerializer(customer).data, status=status_code)

    @action(detail=True, methods=['post'], url_path='remove-customer')
    def remove_customer(self, request, pk=None):
        offer = self.get_object()
        customer_id = request.data.get('customer_id')
        if not customer_id:
            return Response({'customer_id': 'customer_id is required.'}, status=status.HTTP_400_BAD_REQUEST)
        deleted, _ = offer.customers.filter(pk=customer_id).delete()
        if not deleted:
            return Response({'detail': 'Customer row not found for this offer.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({'removed': deleted})

    @action(detail=True, methods=['post'], url_path='mark-sent')
    def mark_sent(self, request, pk=None):
        offer = self.get_object()
        customer_id = request.data.get('customer_id')
        try:
            customer = offer.customers.select_related('contact', 'contact__account', 'source_product').get(pk=customer_id)
        except SellingOfferCustomer.DoesNotExist:
            return Response({'detail': 'Customer row not found for this offer.'}, status=status.HTTP_404_NOT_FOUND)
        customer.sent_count = F('sent_count') + 1
        customer.last_sent_at = now()
        customer.save(update_fields=['sent_count', 'last_sent_at', 'updated_at'])
        customer.refresh_from_db()
        return Response(SellingOfferCustomerSerializer(customer).data)

    @action(detail=True, methods=['post'], url_path='mark-customer-chatlens-click')
    def mark_customer_chatlens_click(self, request, pk=None):
        offer = self.get_object()
        customer_id = request.data.get('customer_id')
        try:
            customer = offer.customers.select_related(
                'contact', 'contact__account', 'source_product',
            ).get(pk=customer_id)
        except SellingOfferCustomer.DoesNotExist:
            return Response(
                {'detail': 'Customer row not found for this offer.'},
                status=status.HTTP_404_NOT_FOUND,
            )
        customer.chatlens_click_count = F('chatlens_click_count') + 1
        customer.last_chatlens_clicked_at = now()
        customer.save(update_fields=['chatlens_click_count', 'last_chatlens_clicked_at', 'updated_at'])
        customer.refresh_from_db()
        return Response(SellingOfferCustomerSerializer(customer).data)

    @action(detail=True, methods=['post'], url_path='close')
    def close(self, request, pk=None):
        offer = self.get_object()
        offer.status = SellingOfferStatus.CLOSED
        offer.closed_at = now()
        offer.save(update_fields=['status', 'closed_at', 'updated_at'])
        return Response(self.get_serializer(self.get_queryset().get(pk=offer.pk)).data)


class SupplierQuoteViewSet(
    viewsets.GenericViewSet,
    mixins.UpdateModelMixin,
    mixins.DestroyModelMixin,
):
    serializer_class = SupplierQuoteSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = ANY_MEMBER
    write_permission = 'trading.products.manage'

    def get_queryset(self):
        return scope_queryset_to_visible_accounts(
            SupplierQuote.objects.select_related('supplier', 'buying_inquiry'),
            self.request.user,
            account_field='buying_inquiry__account',
        )

    @action(detail=True, methods=['post'], url_path='ask')
    def ask(self, request, pk=None):
        quote = self.get_object()
        quote.status = 'asked'
        quote.asked_at = now()
        quote.save(update_fields=['status', 'asked_at', 'updated_at'])
        return Response(SupplierQuoteSerializer(quote).data)


class ReportViewSet(viewsets.ViewSet):
    """Cross-cutting reporting endpoints — not tied to one model's CRUD surface the
    way ProductViewSet/InquiryViewSet are, so it lives on its own instead of being
    bolted onto whichever viewset happens to own the most of the numbers."""
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]

    def permission_code_for(self, request):
        return 'reports.company.view'

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        """
        Headline counts for the Reports > Summary page: messages received, inquiries
        created, WTB/WTS split, how many inquiries matched something in our own
        catalog, and how many only got a 'near' (not exact) match. Filtered by the
        same account + date_from/date_to params as every other report/stats endpoint.

        'Related to own stock' means at least one line item in the inquiry's
        `products` resolved to a real product_id — i.e. we actually carry that SKU —
        regardless of that product's *current* qty (qty could have changed since the
        inquiry was raised; the AI only ever offers qty>0 products as matches at
        classification time, so a resolved product_id already reflects "in stock
        then"). 'Near matches' means at least one line item was flagged match_type
        'near' (a plausible but not confident match) rather than 'exact'. Both are
        also broken out by WTB/WTS (total_wtb_own_stock, total_wts_own_stock,
        total_wtb_near_match, total_wts_near_match).
        """
        from apps.whatsapp_bridge.models import WhatsAppMessage

        start, end = _resolve_date_range(request)
        account_id = request.query_params.get('account')

        messages_qs = WhatsAppMessage.objects.filter(
            direction='inbound', message_time__gte=start, message_time__lt=end,
        )
        inquiries_qs = Inquiry.objects.filter(first_seen_at__gte=start, first_seen_at__lt=end)
        messages_qs = scope_queryset_to_visible_accounts(messages_qs, request.user, account_field='account')
        inquiries_qs = _visible_inquiry_queryset(request.user, inquiries_qs)
        if account_id:
            visible_account = _visible_account_or_none(request.user, account_id)
            if visible_account:
                messages_qs = messages_qs.filter(account=visible_account)
                inquiries_qs = inquiries_qs.filter(account=visible_account)
            else:
                messages_qs = messages_qs.none()
                inquiries_qs = inquiries_qs.none()

        # 'Own stock': some line item in `products` resolved to a product_id (not JSON null);
        # 'near': some line item has match_type 'near'. Tested inside Postgres with a JSON
        # path, so a long range is one aggregate query instead of loading every inquiry.
        has_stock = Q(_has_stock=True)
        has_near = Q(_has_near=True)
        buy, sell = Q(inquiry_type='buy'), Q(inquiry_type='sell')
        totals = inquiries_qs.annotate(
            _has_stock=_json_path_exists('products', '$[*] ? (@.product_id != null)'),
            _has_near=_json_path_exists('products', '$[*] ? (@.match_type == "near")'),
        ).aggregate(
            wtb_total=Count('id', filter=buy),
            wts_total=Count('id', filter=sell),
            own_stock=Count('id', filter=has_stock),
            own_stock_wtb=Count('id', filter=has_stock & buy),
            own_stock_wts=Count('id', filter=has_stock & sell),
            near=Count('id', filter=has_near),
            near_wtb=Count('id', filter=has_near & buy),
            near_wts=Count('id', filter=has_near & sell),
        )

        status_counts = {
            row['status']: row['c']
            for row in inquiries_qs.values('status').annotate(c=Count('id'))
        }
        status_breakdown = [
            {'status': value, 'label': label, 'count': status_counts.get(value, 0)}
            for value, label in InquiryStatus.choices
        ]

        return Response({
            'total_messages_received':  messages_qs.count(),
            'total_inquiries_created':  inquiries_qs.count(),
            'total_wtb':                totals['wtb_total'],
            'total_wts':                totals['wts_total'],
            'total_own_stock_matches':  totals['own_stock'],
            'total_near_matches':       totals['near'],
            'total_wtb_own_stock':      totals['own_stock_wtb'],
            'total_wts_own_stock':      totals['own_stock_wts'],
            'total_wtb_near_match':     totals['near_wtb'],
            'total_wts_near_match':     totals['near_wts'],
            'status_breakdown':         status_breakdown,
            'range': {
                'date_from': start.date().isoformat(),
                'date_to':   (end - timedelta(days=1)).date().isoformat(),
            },
        })

    @action(detail=False, methods=['get'], url_path='inventory-product-mentions')
    def inventory_product_mentions(self, request):
        """Item-wise WTB/WTS mention counts for inventory products.

        Counts are based on InquiryProduct trace rows, not raw Inquiry.products JSON,
        so the report only reflects product mentions that have been saved/traced.
        """
        start, end = _resolve_date_range(request)
        search = (request.query_params.get('search') or '').strip()
        limit = min(max(int(request.query_params.get('limit') or 100), 1), 500)

        qs = (
            InquiryProduct.objects
            .filter(
                product__isnull=False,
                first_seen_at__gte=start,
                first_seen_at__lt=end,
            )
            .select_related('product')
        )
        qs = _visible_inquiry_product_queryset(request.user, qs)
        if search:
            qs = qs.filter(
                Q(product__name__icontains=search)
                | Q(product__brand__icontains=search)
                | Q(canonical_name__icontains=search)
            )

        grouped = (
            qs.values(
                'product_id',
                'product__brand',
                'product__name',
                'product__sku',
                'product__qty',
                'product__sale_price',
                'product__currency',
            )
            .annotate(
                wtb_count=Count('id', filter=Q(inquiry_type='buy')),
                wts_count=Count('id', filter=Q(inquiry_type='sell')),
                total_count=Count('id'),
                first_seen=Min('first_seen_at'),
                last_seen=Max('first_seen_at'),
            )
            .order_by('-total_count', '-last_seen', 'product__name')[:limit]
        )

        rows = [
            {
                'product_id': row['product_id'],
                'brand': row['product__brand'] or '',
                'name': row['product__name'] or '',
                'sku': row['product__sku'] or '',
                'qty': row['product__qty'],
                'sale_price': row['product__sale_price'],
                'currency': row['product__currency'] or '',
                'wtb_count': row['wtb_count'],
                'wts_count': row['wts_count'],
                'total_count': row['total_count'],
                'first_seen': row['first_seen'],
                'last_seen': row['last_seen'],
            }
            for row in grouped
        ]
        totals = qs.aggregate(
            total_mentions=Count('id'),
            total_wtb=Count('id', filter=Q(inquiry_type='buy')),
            total_wts=Count('id', filter=Q(inquiry_type='sell')),
            products=Count('product_id', distinct=True),
        )
        return Response({
            'results': rows,
            'summary': totals,
            'range': {
                'date_from': start.date().isoformat(),
                'date_to': (end - timedelta(days=1)).date().isoformat(),
            },
        })

    @action(detail=False, methods=['get'], url_path='selling-offers')
    def selling_offers(self, request):
        """Date-range report for manually created selling offers.

        Counts are based on the selling-offer workflow tables: one offer is one
        selling inquiry, products are offer product rows, and "sent" means the WA
        button was pressed at least once for an offer customer row.
        """
        start, end = _resolve_date_range(request)
        search = (request.query_params.get('search') or '').strip()
        limit = min(max(int(request.query_params.get('limit') or 250), 1), 500)

        offers_qs = SellingOffer.objects.filter(
            created_at__gte=start,
            created_at__lt=end,
            audience_type=CampaignAudience.CONTACTS,
        )
        offers_qs = _visible_selling_offer_queryset(request.user, offers_qs)
        if search:
            offers_qs = offers_qs.filter(
                Q(name__icontains=search)
                | Q(products__product__name__icontains=search)
                | Q(products__product__brand__icontains=search)
                | Q(customers__contact__display_name__icontains=search)
                | Q(customers__contact__phone_number__icontains=search)
            ).distinct()

        offer_ids = list(offers_qs.values_list('id', flat=True))
        products_qs = SellingOfferProduct.objects.filter(offer_id__in=offer_ids)
        customers_qs = SellingOfferCustomer.objects.filter(offer_id__in=offer_ids)

        offer_status_counts = {
            row['status']: row['count']
            for row in offers_qs.values('status').annotate(count=Count('id'))
        }
        customer_totals = customers_qs.aggregate(
            targeted=Count('id'),
            notified=Count('id', filter=Q(sent_count__gt=0)),
            wa_presses=Sum('sent_count'),
        )
        product_totals = products_qs.aggregate(
            product_rows=Count('id'),
            distinct_products=Count('product_id', distinct=True),
        )

        product_counts = {
            row['offer_id']: row['product_count']
            for row in products_qs.values('offer_id').annotate(product_count=Count('id'))
        }
        customer_counts = {
            row['offer_id']: row
            for row in customers_qs.values('offer_id').annotate(
                customer_count=Count('id'),
                notified_count=Count('id', filter=Q(sent_count__gt=0)),
                wa_press_count=Sum('sent_count'),
            )
        }
        offer_rows = list(
            offers_qs
            .order_by('-created_at', '-id')
            .values('id', 'name', 'status', 'created_at', 'closed_at')[:limit]
        )
        for row in offer_rows:
            customer_stats = customer_counts.get(row['id']) or {}
            row['product_count'] = product_counts.get(row['id'], 0)
            row['customer_count'] = customer_stats.get('customer_count') or 0
            row['notified_count'] = customer_stats.get('notified_count') or 0
            row['wa_press_count'] = customer_stats.get('wa_press_count') or 0

        product_rows = [
            {
                'product_id': row['product_id'],
                'brand': row['product__brand'] or '',
                'name': row['product__name'] or '',
                'sku': row['product__sku'] or '',
                'offer_count': row['offer_count'],
                'customers_sent_to': row['customers_sent_to'] or 0,
            }
            for row in (
                products_qs
                .values('product_id', 'product__brand', 'product__name', 'product__sku')
                .annotate(
                    offer_count=Count('offer_id', distinct=True),
                    customers_sent_to=Count(
                        'offer__customers__contact_id',
                        filter=Q(offer__customers__sent_count__gt=0),
                        distinct=True,
                    ),
                )
                .order_by('-offer_count', '-customers_sent_to', 'product__brand', 'product__name')[:limit]
            )
        ]

        return Response({
            'results': offer_rows,
            'products': product_rows,
            'summary': {
                'offers_created': len(offer_ids),
                'open_offers': offer_status_counts.get(SellingOfferStatus.OPEN, 0),
                'closed_offers': offer_status_counts.get(SellingOfferStatus.CLOSED, 0),
                'product_rows': product_totals['product_rows'] or 0,
                'distinct_products': product_totals['distinct_products'] or 0,
                'customers_targeted': customer_totals['targeted'] or 0,
                'customers_notified': customer_totals['notified'] or 0,
                'wa_presses': customer_totals['wa_presses'] or 0,
            },
            'range': {
                'date_from': start.date().isoformat(),
                'date_to': (end - timedelta(days=1)).date().isoformat(),
            },
        })


class InquirySharingViewSet(viewsets.ViewSet):
    """The current user's "share all my inquiries" setting: which colleagues see every
    inquiry that arrives on the WhatsApp accounts they own, from the moment it is
    switched on. Recipients' actions are kept separately (SharedInquiryAction)."""
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]

    def permission_code_for(self, request):
        return (
            'trading.inquiries.update'
            if request.method not in permissions.SAFE_METHODS
            else 'trading.board.view'
        )

    def list(self, request):
        company = default_company_for_user(request.user)
        return Response(inquiry_sharing.sharing_settings(request.user, company))

    @action(detail=False, methods=['put'], url_path='recipients')
    def recipients(self, request):
        company = default_company_for_user(request.user)
        try:
            data = inquiry_sharing.set_sharing_recipients(
                request.user, company, request.data.get('recipient_ids'),
            )
        except inquiry_sharing.SharingError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(data)


class TradingSettingsViewSet(viewsets.ViewSet):
    """Hot-settable plain-text/toggle UI settings for the trading desk — not AI
    prompts (see PromptConfig for those, which are LLM system prompts), just small
    values the frontend reads when composing something itself. Backed by the
    generic chatlens_core.SystemSettings key/value store rather than a dedicated
    model, since it's exactly the "misc named setting" case that table exists for."""
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = ANY_MEMBER
    write_permission = 'settings.company.manage'

    WTS_REPLY_KEY = 'trading_wts_reply_settings'
    WTS_REPLY_DEFAULTS = {
        'heading':          'WTS',
        'send_flag':        True,
        'flag_position':    'prefix',
        'send_color':       True,
        'color_position':   'prefix',
        'send_currency':    True,
        'currency_position': 'prefix',
        'currency':         'AED',
        'send_secondary_currency': False,
        'secondary_currency': 'USD',
        'secondary_currency_rate': 0.27,
        'sort_by':          'original',
        'heading_blank_lines': 0,
    }
    _POSITIONS = {'prefix', 'suffix'}
    _SORT_OPTIONS = {'original', 'color', 'storage', 'region', 'flag'}
    _MAX_HEADING_BLANK_LINES = 3

    @action(detail=False, methods=['get', 'put'], url_path='wts-reply')
    def wts_reply(self, request):
        """heading: text prefixed to the WhatsApp price-reply composed from the
        Trading dashboard. send_flag/send_color: whether each product's Flag/Color
        attribute (§ ProductAttribute) gets folded into that reply as an emoji, and
        flag_position/color_position (prefix|suffix) where relative to the product
        name. send_currency/currency/currency_position: whether a currency label is
        attached to the price, which one, and on which side. send_secondary_currency/
        secondary_currency/secondary_currency_rate: an optional second, converted
        amount shown alongside the primary price (converted = price * rate). sort_by:
        'original' (the order items appear in the inquiry) or one of
        color/storage/region/flag to group/order lines by that ProductAttribute.
        heading_blank_lines: extra blank lines between the heading and the first
        item, 0-3."""
        import json
        from apps.chatlens_core.models import SystemSettings

        if request.method == 'GET':
            obj = SystemSettings.objects.filter(
                company=default_company_for_user(request.user),
                key=self.WTS_REPLY_KEY,
            ).first()
            saved = {}
            if obj and obj.value:
                try:
                    saved = json.loads(obj.value)
                except (json.JSONDecodeError, TypeError):
                    saved = {}
            return Response({**self.WTS_REPLY_DEFAULTS, **saved})

        def position(field):
            val = request.data.get(field)
            return val if val in self._POSITIONS else self.WTS_REPLY_DEFAULTS[field]

        def positive_float(value, default):
            try:
                f = float(value)
                return f if f > 0 else default
            except (TypeError, ValueError):
                return default

        def clamped_int(value, default, lo, hi):
            try:
                n = int(value)
            except (TypeError, ValueError):
                return default
            return max(lo, min(hi, n))

        heading = (request.data.get('heading') or '').strip() or self.WTS_REPLY_DEFAULTS['heading']
        currency = (request.data.get('currency') or '').strip() or self.WTS_REPLY_DEFAULTS['currency']
        secondary_currency = (request.data.get('secondary_currency') or '').strip() or self.WTS_REPLY_DEFAULTS['secondary_currency']
        payload = {
            'heading':           heading,
            'send_flag':         bool(request.data.get('send_flag', True)),
            'flag_position':     position('flag_position'),
            'send_color':        bool(request.data.get('send_color', True)),
            'color_position':    position('color_position'),
            'send_currency':     bool(request.data.get('send_currency', True)),
            'currency_position': position('currency_position'),
            'currency':          currency,
            'send_secondary_currency': bool(request.data.get('send_secondary_currency', False)),
            'secondary_currency': secondary_currency,
            'secondary_currency_rate': positive_float(
                request.data.get('secondary_currency_rate'),
                self.WTS_REPLY_DEFAULTS['secondary_currency_rate'],
            ),
            'sort_by': request.data.get('sort_by') if request.data.get('sort_by') in self._SORT_OPTIONS else self.WTS_REPLY_DEFAULTS['sort_by'],
            'heading_blank_lines': clamped_int(
                request.data.get('heading_blank_lines'),
                self.WTS_REPLY_DEFAULTS['heading_blank_lines'],
                0, self._MAX_HEADING_BLANK_LINES,
            ),
        }
        SystemSettings.objects.update_or_create(
            company=default_company_for_user(request.user),
            key=self.WTS_REPLY_KEY,
            defaults={
                'value': json.dumps(payload),
                'description': 'WhatsApp price-reply composition settings for the Trading dashboard (heading text, Flag/Color attribute prefix/suffix, primary + optional secondary currency label).',
            },
        )
        return Response(payload)

    @action(detail=False, methods=['get', 'put'], url_path='campaign-currency')
    def campaign_currency(self, request):
        """The company's campaign price display: primary currency, label style and
        converted currencies with hand-entered rates (services.campaign_currency)."""
        company = default_company_for_user(request.user)
        if request.method == 'GET':
            return Response(company_currency_settings(company))
        return Response(save_company_currency_settings(company, request.data))

    CARD_ANIMATION_KEY = 'trading_card_animation_settings'
    CARD_ANIMATION_DEFAULTS = {'slide_direction': 'left'}
    _SLIDE_DIRECTIONS = {'left', 'right', 'none'}

    @action(detail=False, methods=['get', 'put'], url_path='card-animation')
    def card_animation(self, request):
        """slide_direction: which way an inquiry card on the Trading board slides
        (and fades) when its status is changed — 'left', 'right', or 'none' to
        disable the animation entirely."""
        import json
        from apps.chatlens_core.models import SystemSettings

        if request.method == 'GET':
            obj = SystemSettings.objects.filter(
                company=default_company_for_user(request.user),
                key=self.CARD_ANIMATION_KEY,
            ).first()
            saved = {}
            if obj and obj.value:
                try:
                    saved = json.loads(obj.value)
                except (json.JSONDecodeError, TypeError):
                    saved = {}
            return Response({**self.CARD_ANIMATION_DEFAULTS, **saved})

        direction = request.data.get('slide_direction')
        if direction not in self._SLIDE_DIRECTIONS:
            direction = self.CARD_ANIMATION_DEFAULTS['slide_direction']
        payload = {'slide_direction': direction}
        SystemSettings.objects.update_or_create(
            company=default_company_for_user(request.user),
            key=self.CARD_ANIMATION_KEY,
            defaults={
                'value': json.dumps(payload),
                'description': 'Direction an inquiry card slides/fades when its status changes on the Trading board (left/right/none).',
            },
        )
        return Response(payload)

    @action(detail=False, methods=['get', 'put'], url_path='color-emoji')
    def color_emoji(self, request):
        """The emoji for each catalog Color value, used wherever outgoing text folds
        a product's Color in (Trading board replies, selling offers). PUT body:
        {"emoji": {"<Color value>": "<emoji>"}}; an empty emoji unmaps that value."""
        from apps.trading.services import color_emoji

        company = default_company_for_user(request.user)
        if request.method == 'GET':
            return Response(color_emoji.color_emoji_settings(company))
        try:
            return Response(color_emoji.save_color_emoji(company, request.data.get('emoji')))
        except color_emoji.ColorEmojiError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get', 'put'], url_path='inquiry-products')
    def inquiry_products(self, request):
        from apps.trading.services.trading_settings_service import (
            get_inquiry_product_save_settings,
            save_inquiry_product_save_settings,
        )

        company = default_company_for_user(request.user)
        if request.method == 'GET':
            return Response(get_inquiry_product_save_settings(company))

        try:
            payload = save_inquiry_product_save_settings(
                company,
                (request.data.get('mode') or '').strip(),
            )
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(payload)

    @action(detail=False, methods=['get', 'put'], url_path='v2-matching-thresholds')
    def v2_matching_thresholds(self, request):
        from apps.trading.services.trading_settings_service import (
            get_v2_matching_settings,
            save_v2_matching_settings,
        )

        company = default_company_for_user(request.user)
        if request.method == 'GET':
            return Response(get_v2_matching_settings(company))

        try:
            payload = save_v2_matching_settings(company, request.data)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(payload)

    @action(detail=False, methods=['get', 'put'], url_path='v2-matching')
    def v2_matching(self, request):
        return self.v2_matching_thresholds(request)


class ProductPriceUpdateViewSet(viewsets.ViewSet):
    """New, independent qty/cost and sale-price update pipeline for the "Product Price
    Update" page — deliberately separate from ProductViewSet.parse_inventory/
    bulk_update_inventory (the existing combined-textbox Update Inventory feature on
    the Products page) rather than a replacement for it, per explicit instruction.

    Two distinct two-list AI matching processes, each with its own prompt
    (PromptConfig.KEY_QTY_COST_UPDATE / KEY_SALE_PRICE_UPDATE): a supplier's qty/cost
    list matched against our own inventory, and a separate external sale-price list
    matched against our own inventory. Kept as two processes, not one combined
    textbox, because the two source lists come from different parties with different
    naming conventions — mixing them the way the older feature does makes the AI's
    matching job harder, not easier."""
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = 'trading.products.view'
    write_permission = 'trading.products.manage'

    def _parse(self, request, prompt_key, prompt_default):
        text = (request.data.get('text') or '').strip()
        if not text:
            return Response({'error': 'text is required'}, status=status.HTTP_400_BAD_REQUEST)

        from apps.trading.services.price_update_service import parse_against_inventory

        try:
            items = parse_against_inventory(
                text,
                prompt_key,
                prompt_default,
                company=default_company_for_user(request.user),
            )
            return Response({'items': items})
        except Exception as exc:
            logger.exception('ProductPriceUpdateViewSet | parse failed | prompt_key=%s', prompt_key)
            return Response({'error': str(exc)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _apply(self, request, fields, zero_unmatched_qty=False):
        """fields: iterable of (payload_key, product_attr) pairs to copy across,
        e.g. [('qty', 'qty'), ('cost_price', 'cost_price')]."""
        from apps.trading.services.price_update_service import apply_items_to_inventory

        items = request.data.get('items') or []
        result = apply_items_to_inventory(
            items,
            fields,
            zero_unmatched_qty=zero_unmatched_qty,
            company=default_company_for_user(request.user),
        )
        return Response(result)

    @action(detail=False, methods=['post'], url_path='parse-qty-cost')
    def parse_qty_cost(self, request):
        """Supplier qty/cost list → matched against our own inventory."""
        return self._parse(request, PromptConfig.KEY_QTY_COST_UPDATE, QTY_COST_UPDATE_DEFAULT)

    @action(detail=False, methods=['post'], url_path='apply-qty-cost')
    def apply_qty_cost(self, request):
        # The qty/cost list is a supplier's current stock — anything we hold that
        # they didn't list this time is no longer available from them, so it's
        # zeroed out rather than left showing stale (possibly nonzero) qty.
        return self._apply(request, [('qty', 'qty'), ('cost_price', 'cost_price')], zero_unmatched_qty=True)

    @action(detail=False, methods=['post'], url_path='preview-zero-qty')
    def preview_zero_qty(self, request):
        """Dry-run for the qty/cost apply's zero-out step — returns which active
        products would have qty set to 0 by this exact item list, without writing
        anything, so the frontend can confirm with the user before applying."""
        from apps.trading.services.price_update_service import preview_zero_candidates

        items = request.data.get('items') or []
        return Response(preview_zero_candidates(items, company=default_company_for_user(request.user)))

    @action(detail=False, methods=['post'], url_path='parse-sale-price')
    def parse_sale_price(self, request):
        """External sale-price list → matched against our own inventory."""
        return self._parse(request, PromptConfig.KEY_SALE_PRICE_UPDATE, SALE_PRICE_UPDATE_DEFAULT)

    @action(detail=False, methods=['post'], url_path='apply-sale-price')
    def apply_sale_price(self, request):
        return self._apply(request, [('sale_price', 'sale_price')])


class AutomationRuleViewSet(viewsets.ModelViewSet):
    """CRUD for the Product Price Update page's automated inventory rules.
    Each rule's `sources` list is
    replaced wholesale on every create/update — simpler and safer than diffing
    individual source rows for what's a small, human-edited list."""
    serializer_class = AutomationRuleSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = ANY_MEMBER
    write_permission = 'trading.automation.manage'
    queryset = AutomationRule.objects.none()

    def get_queryset(self):
        return _visible_rule_queryset(
            self.request.user,
            AutomationRule.objects.prefetch_related(
                'sources__contact__account', 'sources__group__account',
            ).order_by('-created_at'),
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rule = serializer.save()
        self._sync_sources(rule, request.data.get('sources') or [])
        return Response(AutomationRuleSerializer(rule).data, status=status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        rule = serializer.save()
        if 'sources' in request.data:
            self._sync_sources(rule, request.data.get('sources') or [])
        return Response(AutomationRuleSerializer(rule).data)

    def _sync_sources(self, rule, sources_data):
        from apps.whatsapp_bridge.models import WhatsAppContact, WhatsAppGroup

        valid_types = dict(AutomationRuleSource.SOURCE_TYPE_CHOICES)
        rule.sources.all().delete()
        objs = []
        for source in sources_data:
            source_type = source.get('source_type')
            if source_type not in valid_types:
                continue
            contact_id = source.get('contact_id')
            group_id = source.get('group_id')
            if source_type == AutomationRuleSource.SOURCE_CONTACT and not contact_id:
                continue
            if source_type == AutomationRuleSource.SOURCE_GROUP and not group_id:
                continue
            if source_type == AutomationRuleSource.SOURCE_CONTACT_IN_GROUP and not (contact_id and group_id):
                continue
            if contact_id and not scope_queryset_to_visible_accounts(
                WhatsAppContact.objects.filter(pk=contact_id), self.request.user,
            ).exists():
                raise ValidationError({'sources': f'Contact {contact_id} is not visible to this user.'})
            if group_id and not scope_queryset_to_visible_accounts(
                WhatsAppGroup.objects.filter(pk=group_id), self.request.user,
            ).exists():
                raise ValidationError({'sources': f'Group {group_id} is not visible to this user.'})
            objs.append(AutomationRuleSource(
                rule=rule, source_type=source_type,
                contact_id=contact_id if source_type != AutomationRuleSource.SOURCE_GROUP else None,
                group_id=group_id if source_type != AutomationRuleSource.SOURCE_CONTACT else None,
            ))
        AutomationRuleSource.objects.bulk_create(objs)

    @action(detail=True, methods=['post'], url_path='toggle')
    def toggle(self, request, pk=None):
        rule = self.get_object()
        rule.is_active = not rule.is_active
        rule.save(update_fields=['is_active', 'updated_at'])
        return Response(AutomationRuleSerializer(rule).data)


class InquiryForwardingRuleViewSet(viewsets.ModelViewSet):
    serializer_class = InquiryForwardingRuleSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = ANY_MEMBER
    write_permission = 'trading.automation.manage'
    queryset = InquiryForwardingRule.objects.none()

    def get_queryset(self):
        return scope_queryset_to_visible_companies(
            InquiryForwardingRule.objects.prefetch_related(
                'targets__contact__account', 'targets__group__account',
                'exclusions__contact__account', 'exclusions__group__account',
                'accounts',
            ),
            self.request.user,
        )

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        company = default_company_for_user(request.user)
        inquiry_type = request.data.get('inquiry_type')
        if InquiryForwardingRule.objects.filter(company=company, inquiry_type=inquiry_type).exists():
            raise ValidationError({'inquiry_type': 'This company already has a rule for this inquiry type.'})
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rule = serializer.save(company=company, created_by=request.user)
        self._sync_endpoints(rule, request.data)
        self._sync_accounts(rule, request.data)
        return Response(self.get_serializer(rule).data, status=status.HTTP_201_CREATED)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        rule = self.get_object()
        serializer = self.get_serializer(rule, data=request.data, partial=kwargs.pop('partial', False))
        serializer.is_valid(raise_exception=True)
        rule = serializer.save()
        self._sync_endpoints(rule, request.data)
        self._sync_accounts(rule, request.data)
        return Response(self.get_serializer(rule).data)

    def _sync_endpoints(self, rule, data):
        if 'targets' in data:
            rule.targets.all().delete()
            self._create_endpoints(rule, data.get('targets') or [], target=True)
        if 'exclusions' in data:
            rule.exclusions.all().delete()
            self._create_endpoints(rule, data.get('exclusions') or [], target=False)

    def _sync_accounts(self, rule, data):
        if 'account_ids' not in data:
            return
        ids = data.get('account_ids') or []
        accounts = list(visible_accounts_queryset(self.request.user).filter(pk__in=ids))
        if len(accounts) != len(set(ids)):
            raise ValidationError({'account_ids': 'One or more accounts are invalid.'})
        rule.accounts.set(accounts)

    def _create_endpoints(self, rule, rows, *, target):
        from apps.whatsapp_bridge.models import WhatsAppContact, WhatsAppGroup

        model = InquiryForwardingTarget if target else InquiryForwardingExclusion
        type_field = 'target_type' if target else 'exclusion_type'
        objects = []
        seen = set()
        for row in rows:
            kind = row.get('type')
            endpoint_key = (kind, row.get('contact_id') or row.get('group_id'))
            if endpoint_key in seen:
                continue
            seen.add(endpoint_key)
            contact = group = None
            if kind == model.CONTACT:
                contact = scope_queryset_to_visible_accounts(
                    WhatsAppContact.objects.select_related('account__communication_account'),
                    self.request.user,
                ).filter(pk=row.get('contact_id')).first()
                if not contact or company_for_whatsapp_account(contact.account) != rule.company:
                    raise ValidationError({'targets' if target else 'exclusions': 'Invalid company contact.'})
            elif kind == model.GROUP:
                groups = scope_queryset_to_visible_accounts(
                    WhatsAppGroup.objects.select_related('account__communication_account'),
                    self.request.user,
                )
                group = groups.filter(pk=row.get('group_id')).first()
                if not group or company_for_whatsapp_account(group.account) != rule.company:
                    raise ValidationError({'targets' if target else 'exclusions': 'Invalid company group.'})
                if target and not (
                    group.can_send and group.account_is_participant and not group.is_community
                    and not group.is_community_announcement and not group.announce
                ):
                    raise ValidationError({'targets': 'Group destinations must currently allow sending.'})
            else:
                raise ValidationError({'targets' if target else 'exclusions': 'Invalid endpoint type.'})
            objects.append(model(rule=rule, contact=contact, group=group, **{type_field: kind}))
        model.objects.bulk_create(objects)


class AutomatedPriceCapturePagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100
    page_query_param = 'page'


class AutomatedPriceCaptureViewSet(viewsets.GenericViewSet, mixins.ListModelMixin, mixins.RetrieveModelMixin):
    """Read/review surface for the "Recent detections" feed — a human confirms
    (apply, with optional edits to the parsed items) or dismisses (ignore) each
    queued capture. Auto-applied captures show up here too, already resolved,
    purely as an audit trail."""
    serializer_class = AutomatedPriceCaptureSerializer
    permission_classes = [IsAuthenticated, CompanyPermissionRequired]
    read_permission = 'trading.products.view'
    write_permission = 'trading.products.manage'
    pagination_class = AutomatedPriceCapturePagination

    def get_queryset(self):
        qs = (
            AutomatedPriceCapture.objects
            .select_related('rule', 'message', 'message__contact', 'message__chat')
            .order_by('-created_at')
        )
        qs = scope_queryset_to_visible_accounts(qs, self.request.user, account_field='message__account')
        status_ = self.request.query_params.get('status')
        if status_:
            qs = qs.filter(status=status_)
        return qs

    @action(detail=True, methods=['post'], url_path='apply')
    def apply(self, request, pk=None):
        capture = self.get_object()
        if capture.status != AutomatedPriceCapture.STATUS_QUEUED:
            return Response({'detail': 'This capture has already been processed.'}, status=status.HTTP_400_BAD_REQUEST)

        items = request.data.get('items')
        if items is not None:
            capture.items = items
            capture.save(update_fields=['items'])

        from apps.trading.services.price_update_automation import apply_capture
        apply_capture(capture)
        capture.refresh_from_db()
        return Response(AutomatedPriceCaptureSerializer(capture).data)

    @action(detail=True, methods=['post'], url_path='ignore')
    def ignore(self, request, pk=None):
        capture = self.get_object()
        if capture.status != AutomatedPriceCapture.STATUS_QUEUED:
            return Response({'detail': 'This capture has already been processed.'}, status=status.HTTP_400_BAD_REQUEST)
        capture.status = AutomatedPriceCapture.STATUS_IGNORED
        capture.save(update_fields=['status'])
        return Response(AutomatedPriceCaptureSerializer(capture).data)

    @action(detail=False, methods=['get'], url_path='summary')
    def summary(self, request):
        """Headline counts for the Automated Price Updates summary strip."""
        week_ago = now() - timedelta(days=7)
        visible_rules = _visible_rule_queryset(request.user)
        visible_rule_ids = visible_rules.values('pk')
        visible_captures = scope_queryset_to_visible_accounts(
            AutomatedPriceCapture.objects.all(),
            request.user,
            account_field='message__account',
        )
        return Response({
            'active_rules':       visible_rules.filter(is_active=True).count(),
            'watched_sources':    AutomationRuleSource.objects.filter(rule__in=visible_rule_ids).count(),
            'captured_this_week': visible_captures.filter(created_at__gte=week_ago).count(),
            'queued':             visible_captures.filter(status=AutomatedPriceCapture.STATUS_QUEUED).count(),
            'failed':             visible_captures.filter(
                status__in=[
                    AutomatedPriceCapture.STATUS_PARSE_FAILED,
                    AutomatedPriceCapture.STATUS_APPLY_FAILED,
                ]
            ).count(),
        })
