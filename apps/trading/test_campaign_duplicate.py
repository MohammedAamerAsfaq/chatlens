from decimal import Decimal

from django.test import TestCase

from apps.trading.models import (
    BuyingInquiry,
    BuyingInquiryGroup,
    BuyingInquiryProduct,
    BuyingInquirySupplier,
    Product,
    SellingOffer,
    SellingOfferCustomer,
    SellingOfferGroup,
    SellingOfferProduct,
)
from apps.trading.test_campaign_lists import ListFixtures


class CampaignDuplicateTests(ListFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.lcd = Product.objects.create(
            company=self.company, name='Samsung A15 LCD', brand='samsung', category='LCD',
            cost_price='20.00', sale_price='25.00', currency='AED',
        )

    def test_group_selling_offer_copies_message_and_products_but_not_groups(self):
        offer = SellingOffer.objects.create(
            company=self.company, name='Weekly stock', audience_type='groups', message_mode='direct',
            direct_message='Fresh stock', header_template='H', product_line_template='L', footer_template='F',
            currency_settings={'currency': 'USD'}, send_flag=True, flag_position='suffix', status='closed',
            created_by=self.manager,
        )
        SellingOfferProduct.objects.create(offer=offer, product=self.lcd, quantity=5, price=Decimal('24.50'), currency='AED')
        SellingOfferGroup.objects.create(offer=offer, group=self.dealers, sent_count=3)
        SellingOfferCustomer.objects.create(offer=offer, contact=self.ali, sent_count=1)

        response = self.client.post(f'/api/selling-offers/{offer.pk}/duplicate/')

        self.assertEqual(response.status_code, 201, response.data)
        copy = SellingOffer.objects.get(pk=response.data['id'])
        self.assertNotEqual(copy.pk, offer.pk)
        self.assertEqual(copy.name, 'Weekly stock (Copy)')
        self.assertEqual(copy.status, 'open')
        self.assertEqual(copy.created_by, self.manager)
        for field in ('company_id', 'audience_type', 'message_mode', 'direct_message', 'header_template',
                      'product_line_template', 'footer_template', 'currency_settings', 'send_flag', 'flag_position'):
            self.assertEqual(getattr(copy, field), getattr(offer, field), field)
        self.assertEqual(
            list(copy.products.values_list('product_id', 'quantity', 'price', 'currency')),
            [(self.lcd.pk, 5, Decimal('24.50'), 'AED')],
        )
        self.assertFalse(copy.groups.exists())
        self.assertFalse(copy.customers.exists())
        self.assertEqual(offer.groups.count(), 1)

    def test_group_buying_inquiry_copy_keeps_group_audience_and_leaves_recipients_empty(self):
        inquiry = BuyingInquiry.objects.create(
            company=self.company, account=self.account, name='Need LCDs', audience_type='groups',
            created_by=self.manager,
        )
        BuyingInquiryProduct.objects.create(inquiry=inquiry, product=self.lcd, quantity=10, target_price=Decimal('18'))
        BuyingInquiryGroup.objects.create(inquiry=inquiry, group=self.dealers)
        BuyingInquirySupplier.objects.create(inquiry=inquiry, contact=self.bob)

        response = self.client.post(f'/api/buying-inquiries/{inquiry.pk}/duplicate/')

        self.assertEqual(response.status_code, 201, response.data)
        copy = BuyingInquiry.objects.get(pk=response.data['id'])
        self.assertEqual((copy.name, copy.audience_type, copy.account_id), ('Need LCDs (Copy)', 'groups', self.account.pk))
        self.assertEqual(list(copy.products.values_list('product_id', 'quantity')), [(self.lcd.pk, 10)])
        self.assertFalse(copy.groups.exists())
        self.assertFalse(copy.suppliers.exists())

    def test_viewer_cannot_duplicate(self):
        offer = SellingOffer.objects.create(company=self.company, name='Stock', created_by=self.manager)
        inquiry = BuyingInquiry.objects.create(company=self.company, name='Need', created_by=self.manager)
        self.client.force_authenticate(self.viewer)

        self.assertEqual(self.client.post(f'/api/selling-offers/{offer.pk}/duplicate/').status_code, 403)
        self.assertEqual(self.client.post(f'/api/buying-inquiries/{inquiry.pk}/duplicate/').status_code, 403)
        self.assertEqual(SellingOffer.objects.count(), 1)
        self.assertEqual(BuyingInquiry.objects.count(), 1)
