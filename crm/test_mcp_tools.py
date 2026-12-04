import asyncio

from django.test import TestCase

from .models import Customer

from mcp_server import tools
from mcp_server.proposals import ProposalStore


def row(**values):
    values.setdefault("name", "فروشگاه نمونه")
    return values


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class McpToolTests(TestCase):
    def setUp(self):
        tools.store = ProposalStore()

    def tearDown(self):
        tools.store = ProposalStore()

    def test_proposal_reports_rows_without_writing(self):
        result = tools._propose_sync(
            [row(phone="09121234567"), {"business_type": "بدون شناسه"}]
        )

        self.assertEqual(result["ready_count"], 1)
        self.assertEqual(result["invalid_count"], 1)
        self.assertIn("proposal_id", result)
        self.assertIn("content_hash", result)
        self.assertEqual(Customer.objects.count(), 0)

    def test_commit_creates_only_ready_rows(self):
        proposal = tools._propose_sync(
            [row(phone="09121234567"), {"business_type": "بدون شناسه"}]
        )

        result = tools._commit_sync(proposal["proposal_id"], proposal["content_hash"])

        self.assertEqual(result["created_count"], 1)
        self.assertFalse(result["already_committed"])
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Customer.objects.get().status, Customer.Status.NO_CONTACT)

    def test_commit_requires_a_known_proposal(self):
        result = tools._commit_sync("unknown", "0" * 64)

        self.assertEqual(result["error"], "proposal_not_found")
        self.assertEqual(Customer.objects.count(), 0)

    def test_commit_rejects_a_changed_hash(self):
        proposal = tools._propose_sync([row(phone="09121234567")])

        result = tools._commit_sync(proposal["proposal_id"], "0" * 64)

        self.assertEqual(result["error"], "content_changed")
        self.assertEqual(Customer.objects.count(), 0)

    def test_repeated_commit_is_idempotent(self):
        proposal = tools._propose_sync([row(phone="09121234567")])

        first = tools._commit_sync(proposal["proposal_id"], proposal["content_hash"])
        second = tools._commit_sync(proposal["proposal_id"], proposal["content_hash"])

        self.assertEqual(first["created_count"], 1)
        self.assertTrue(second["already_committed"])
        self.assertEqual(
            first["created"][0]["customer_number"],
            second["created"][0]["customer_number"],
        )
        self.assertEqual(Customer.objects.count(), 1)

    def test_expired_proposal_cannot_be_committed(self):
        tools.store = ProposalStore(ttl_seconds=0.0)
        proposal = tools._propose_sync([row(phone="09121234567")])

        result = tools._commit_sync(proposal["proposal_id"], proposal["content_hash"])

        self.assertEqual(result["error"], "proposal_not_found")
        self.assertEqual(Customer.objects.count(), 0)

    def test_committed_result_outlives_the_proposal_ttl(self):
        clock = FakeClock()
        tools.store = ProposalStore(
            ttl_seconds=10, committed_ttl_seconds=600, clock=clock
        )
        proposal = tools._propose_sync([row(phone="09121234567")])

        first = tools._commit_sync(proposal["proposal_id"], proposal["content_hash"])
        clock.now += 30
        second = tools._commit_sync(proposal["proposal_id"], proposal["content_hash"])

        self.assertTrue(second["already_committed"])
        self.assertEqual(second["created"], first["created"])
        self.assertEqual(second["proposal_id"], proposal["proposal_id"])
        self.assertEqual(Customer.objects.count(), 1)

    def test_uncommitted_proposal_expires_at_the_proposal_ttl(self):
        clock = FakeClock()
        tools.store = ProposalStore(
            ttl_seconds=10, committed_ttl_seconds=600, clock=clock
        )
        proposal = tools._propose_sync([row(phone="09121234567")])

        clock.now += 30
        result = tools._commit_sync(proposal["proposal_id"], proposal["content_hash"])

        self.assertEqual(result["error"], "proposal_not_found")

    def test_empty_batch_is_rejected(self):
        self.assertEqual(tools._propose_sync([])["error"], "batch_rejected")

    def test_search_matches_a_stored_number_in_another_form(self):
        customer = Customer.objects.create(name="موجود", phone="09121234567")

        result = tools._search_sync("+98 912 123 4567", 10)

        self.assertEqual(result["count"], 1)
        self.assertEqual(
            result["results"][0]["customer_number"], customer.customer_number
        )

    def test_async_tools_delegate_to_the_worker_thread(self):
        self.assertEqual(
            asyncio.run(tools.propose_customer_import([]))["error"], "batch_rejected"
        )
        self.assertEqual(asyncio.run(tools.search_customers(""))["count"], 0)

    def test_tools_are_registered_on_the_mcp_app(self):
        from mcp_server.app import build_app

        registered = asyncio.run(build_app().list_tools())

        self.assertEqual(
            sorted(tool.name for tool in registered),
            ["commit_customer_import", "propose_customer_import", "search_customers"],
        )
