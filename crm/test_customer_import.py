from django.test import TestCase
from django.utils import timezone

from .models import Customer
from .services.customer_import import (
    DUPLICATE,
    INVALID,
    MAX_ROWS,
    READY,
    BatchRejected,
    PlannedRow,
    build_plan,
    commit_rows,
    existing_phone_index,
)


def row(**values):
    values.setdefault("name", "فروشگاه نمونه")
    return values


class ImportPlanTests(TestCase):
    def test_plan_never_writes_a_customer(self):
        plan = build_plan([row(phone="09121234567")])

        self.assertEqual(plan.ready_count, 1)
        self.assertEqual(Customer.objects.count(), 0)

    def test_existing_phone_in_any_slot_and_form_is_a_duplicate(self):
        cases = {
            "primary": {"phone": "09121234567"},
            "secondary": {"phone_secondary": "+989121234567"},
            "tertiary": {"phone_tertiary": "989121234567"},
        }
        for label, phones in cases.items():
            with self.subTest(slot=label):
                Customer.objects.all().delete()
                existing = Customer.objects.create(name="موجود", **phones)

                plan = build_plan([row(phone="۰۹۱۲۱۲۳۴۵۶۷")])

                self.assertEqual(plan.rows[0].status, DUPLICATE)
                self.assertEqual(
                    plan.rows[0].existing_customer_number, existing.customer_number
                )
                self.assertIn("قبلاً", plan.rows[0].reason)

    def test_duplicate_inside_the_same_batch_is_rejected(self):
        plan = build_plan(
            [row(phone="09121234567"), row(name="دوم", phone="+98 912 123 4567")]
        )

        self.assertEqual(plan.rows[0].status, READY)
        self.assertEqual(plan.rows[1].status, DUPLICATE)
        self.assertIn("همین فهرست", plan.rows[1].reason)

    def test_row_without_name_business_or_phone_is_invalid(self):
        plan = build_plan([{"business_type": "سوپرمارکت"}])

        self.assertEqual(plan.rows[0].status, INVALID)
        self.assertIn("خالی", plan.rows[0].reason)

    def test_trashed_customer_still_blocks_a_number(self):
        trashed = Customer.objects.create(
            name="حذف‌شده", phone="09121234567", trashed_at=timezone.now()
        )

        plan = build_plan([row(phone="09121234567")])

        self.assertEqual(plan.rows[0].status, DUPLICATE)
        self.assertEqual(
            plan.rows[0].existing_customer_number, trashed.customer_number
        )

    def test_archived_customer_still_blocks_a_number(self):
        archived = Customer.objects.create(
            name="بایگانی", phone="09121234567", archived_at=timezone.now()
        )

        plan = build_plan([row(phone="09121234567")])

        self.assertEqual(plan.rows[0].status, DUPLICATE)
        self.assertEqual(
            plan.rows[0].existing_customer_number, archived.customer_number
        )

    def test_source_accepts_persian_labels_codes_and_unknown_values(self):
        plan = build_plan(
            [
                row(phone="09120000001", source="دیوار"),
                row(phone="09120000002", source="in_person"),
                row(phone="09120000003", source="دایرکتوری نامشخص"),
                row(phone="09120000004"),
            ]
        )

        self.assertEqual(plan.rows[0].source, Customer.Source.DIVAR)
        self.assertEqual(plan.rows[1].source, Customer.Source.IN_PERSON)
        self.assertEqual(plan.rows[2].source, Customer.Source.OTHER)
        self.assertEqual(plan.rows[3].source, "")

    def test_source_url_is_kept_as_a_note(self):
        plan = build_plan([row(source_url="https://neshan.org/maps/places/x")])

        self.assertEqual(plan.rows[0].notes, "منبع: https://neshan.org/maps/places/x")

    def test_explicit_notes_and_address_survive_the_plan(self):
        plan = build_plan(
            [
                row(
                    phone="09120000003",
                    notes="سال تاسیس: ۱۴۰۲ | تخمین کارکنان: ۵ تا ۱۵ نفر",
                    address="تهران، خیابان ولیعصر، پلاک ۱",
                )
            ]
        )

        self.assertEqual(plan.rows[0].notes, "سال تاسیس: ۱۴۰۲ | تخمین کارکنان: ۵ تا ۱۵ نفر")
        self.assertEqual(plan.rows[0].address, "تهران، خیابان ولیعصر، پلاک ۱")

    def test_source_url_only_fills_an_empty_note(self):
        plan = build_plan(
            [row(phone="09120000004", notes="یادداشت دستی", source_url="https://x.example/y")]
        )

        self.assertEqual(plan.rows[0].notes, "یادداشت دستی")

    def test_empty_and_oversized_batches_are_rejected(self):
        with self.assertRaises(BatchRejected):
            build_plan([])
        with self.assertRaises(BatchRejected):
            build_plan([row(phone="09120000001")] * (MAX_ROWS + 1))

    def test_plan_reports_counts_per_status(self):
        Customer.objects.create(name="موجود", phone="09121234567")
        plan = build_plan(
            [
                row(phone="09120000002"),
                row(phone="09121234567"),
                {"business_type": "بدون شناسه"},
            ]
        )

        self.assertEqual(
            (plan.ready_count, plan.duplicate_count, plan.invalid_count), (1, 1, 1)
        )


class ImportCommitTests(TestCase):
    def test_commit_creates_rows_with_product_defaults(self):
        plan = build_plan(
            [
                row(
                    name="نانوایی",
                    business_name="نان سنگک",
                    business_type="نانوایی",
                    phone="09121234567",
                    source="دیوار",
                    source_url="https://balad.ir/place/1",
                )
            ]
        )

        result = commit_rows(plan.rows)

        self.assertEqual(result["created_count"], 1)
        customer = Customer.objects.get()
        self.assertEqual(customer.status, Customer.Status.NO_CONTACT)
        self.assertIsNone(customer.assignee)
        self.assertEqual(customer.category, Customer.Category.UNCATEGORIZED)
        self.assertEqual(customer.customer_number, "1")
        self.assertEqual(customer.source, Customer.Source.DIVAR)
        self.assertEqual(customer.notes, "منبع: https://balad.ir/place/1")

    def test_commit_skips_plan_rejections(self):
        Customer.objects.create(name="موجود", phone="09121234567")
        plan = build_plan([row(phone="09121234567"), row(phone="09120000002")])

        result = commit_rows(plan.rows)

        self.assertEqual(result["created_count"], 1)
        self.assertEqual(result["skipped_count"], 1)
        self.assertEqual(result["skipped"][0]["status"], DUPLICATE)

    def test_commit_rechecks_duplicates_at_save_time(self):
        plan = build_plan([row(phone="09121234567")])
        Customer.objects.create(name="در این فاصله", phone="09121234567")

        result = commit_rows(plan.rows)

        self.assertEqual(result["created_count"], 0)
        self.assertEqual(result["skipped"][0]["status"], DUPLICATE)
        self.assertEqual(Customer.objects.count(), 1)

    def test_one_failing_row_does_not_discard_the_others(self):
        good = PlannedRow(
            index=1, name="خوب", business_name="", business_type="", phone="09120000002",
            source="", notes="", status=READY,
        )
        bad = PlannedRow(
            index=2, name="خراب", business_name="", business_type="", phone="1" * 80,
            source="", notes="", status=READY,
        )

        result = commit_rows([good, bad])

        self.assertEqual(result["created_count"], 1)
        self.assertEqual(result["skipped"][0]["status"], INVALID)
        self.assertEqual(Customer.objects.count(), 1)

    def test_commit_assigns_distinct_numbers(self):
        plan = build_plan([row(phone="09120000002"), row(phone="09120000003")])

        result = commit_rows(plan.rows)

        numbers = {entry["customer_number"] for entry in result["created"]}
        self.assertEqual(len(numbers), 2)

    def test_existing_phone_index_covers_every_lifecycle_state(self):
        active = Customer.objects.create(name="فعال", phone="09121111111")
        archived = Customer.objects.create(name="بایگانی", phone="09122222222")
        archived.move_to_archive()
        trashed = Customer.objects.create(name="زباله‌دان", phone="09123333333")
        trashed.move_to_trash()

        index = existing_phone_index()

        self.assertEqual(index["989121111111"], active.customer_number)
        self.assertEqual(index["989122222222"], archived.customer_number)
        self.assertEqual(index["989123333333"], trashed.customer_number)

    def test_field_limits_are_reported_as_invalid(self):
        plan = build_plan([row(name="ن" * 300, phone="09121234567")])

        self.assertEqual(plan.rows[0].status, INVALID)
        self.assertIn("255", plan.rows[0].reason)
