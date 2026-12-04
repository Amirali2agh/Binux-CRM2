from django.test import TestCase

from .models import Customer
from .services.customer_lookup import MAX_LIMIT, search_customers


class CustomerSearchTests(TestCase):
    def setUp(self):
        self.bakery = Customer.objects.create(
            name="نانوایی سنگک", business_name="نان سنگک", phone="09121234567",
            category=Customer.Category.COMPANY,
        )
        self.market = Customer.objects.create(
            name="سوپرمارکت", business_name="هایپر بازار", phone_secondary="09129999999",
        )

    def test_empty_query_matches_nothing(self):
        self.assertEqual(search_customers(""), [])
        self.assertEqual(search_customers("   "), [])

    def test_name_and_business_name_are_found(self):
        by_name = search_customers("نانوایی")
        by_business = search_customers("هایپر")

        self.assertEqual([row["customer_number"] for row in by_name], [self.bakery.customer_number])
        self.assertEqual([row["customer_number"] for row in by_business], [self.market.customer_number])

    def test_iranian_phone_forms_find_the_same_customer(self):
        for query in ("+989121234567", "989121234567", "9121234567", "۰۹۱۲۱۲۳۴۵۶۷"):
            with self.subTest(query=query):
                self.assertEqual(
                    [row["customer_number"] for row in search_customers(query)],
                    [self.bakery.customer_number],
                )

    def test_secondary_phone_is_searchable(self):
        result = search_customers("9129999999")

        self.assertEqual([row["customer_number"] for row in result], [self.market.customer_number])

    def test_customer_number_is_searchable(self):
        result = search_customers(str(self.bakery.customer_number))

        self.assertIn(self.bakery.customer_number, [row["customer_number"] for row in result])

    def test_limit_is_clamped(self):
        for index in range(30):
            Customer.objects.create(name=f"مشتری {index}", phone=f"0912000{index:04d}")

        self.assertEqual(len(search_customers("مشتری", limit=1000)), MAX_LIMIT)
        self.assertEqual(len(search_customers("مشتری", limit=0)), 1)

    def test_unknown_query_returns_nothing(self):
        self.assertEqual(search_customers("هیچ‌چیز"), [])
