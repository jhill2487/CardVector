import sys
from datetime import datetime, timezone, timedelta
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pokewallet_api_budget as budget


class BudgetTests(unittest.TestCase):
    def test_first_day_allocates_900_for_images(self):
        with patch.object(budget, "current", return_value=None):
            self.assertEqual(budget.choose_image_cap({}, 1753), 900)

    def test_after_900_image_day_next_day_allocates_1000_when_ready(self):
        previous = dict(image_requests=900, metadata_requests=60, image_cap=900)
        with patch.object(budget, "current", side_effect=[previous,None]):
            self.assertEqual(budget.choose_image_cap({}, 1753), 1000)

    def test_after_900_image_day_but_only_small_image_queue_metadata_replenishes(self):
        previous = dict(image_requests=900, metadata_requests=60, image_cap=900)
        with patch.object(budget, "current", side_effect=[previous,None]):
            self.assertEqual(budget.choose_image_cap({}, 200), 900)

    def test_current_day_cap_never_changes_mid_day(self):
        with patch.object(budget, "current", side_effect=[None,dict(image_cap=1000)]):
            self.assertEqual(budget.choose_image_cap({}, 0), 1000)

    def test_metadata_waits_for_image_target(self):
        with patch.object(budget,"current",return_value=dict(
                image_requests=899,metadata_requests=0,image_cap=900)):
            self.assertEqual(budget.metadata_allowance({}),0)

    def test_metadata_uses_remaining_100_request_allowance(self):
        with patch.object(budget,"current",return_value=dict(
                image_requests=900,metadata_requests=5,image_cap=900)):
            self.assertEqual(budget.metadata_allowance({}),95)

    def test_1000_image_day_prevents_metadata_calls(self):
        with patch.object(budget,"current",return_value=dict(
                image_requests=1000,metadata_requests=0,image_cap=1000)):
            self.assertEqual(budget.metadata_allowance({}),0)



    def test_metadata_only_does_not_wait_for_image_allocation(self):
        with patch.object(budget,"current",return_value=dict(
                image_requests=3,metadata_requests=2,image_cap=900)):
            self.assertEqual(budget.metadata_allowance({},metadata_only=True),100)

    def test_metadata_only_can_start_before_any_daily_ledger_exists(self):
        with patch.object(budget,"current",return_value=None):
            self.assertEqual(budget.metadata_allowance({},metadata_only=True),100)

    def test_metadata_only_still_enforces_daily_limit(self):
        with patch.object(budget,"current",return_value=dict(
                image_requests=3,metadata_requests=995,image_cap=900)):
            self.assertEqual(budget.metadata_allowance({},metadata_only=True),2)


    def test_hourly_remaining_reads_current_hour(self):
        with patch("import_pokewallet_set_images.request", return_value='[{"total_requests":84}]'):
            self.assertEqual(budget.hourly_remaining({}),16)

    def test_hourly_remaining_when_exhausted(self):
        with patch("import_pokewallet_set_images.request", return_value='[{"total_requests":100}]'):
            self.assertEqual(budget.hourly_remaining({}),0)

    def test_hourly_remaining_when_no_ledger_exists(self):
        with patch("import_pokewallet_set_images.request", return_value='[]'):
            self.assertEqual(budget.hourly_remaining({}),100)

    def test_provider_headers_must_be_complete_and_sane(self):
        headers={"X-RateLimit-Remaining-Day":"1","X-RateLimit-Remaining-Hour":"1"}
        self.assertEqual(budget.provider_remaining(headers),(1,1))
        self.assertEqual(budget.provider_remaining({"X-RateLimit-Remaining-Day":"1"}),(None,None))
        self.assertEqual(budget.provider_remaining({**headers,"X-RateLimit-Remaining-Hour":"101"}),(None,None))
        self.assertEqual(budget.provider_remaining({**headers,"X-RateLimit-Limit-Day":"900"}),(None,None))
        self.assertEqual(budget.provider_remaining({**headers,"X-RateLimit-Remaining-Hour":"١"}),(None,None))

    def test_verified_diff_uses_atomic_receipt_but_identical_needs_no_write(self):
        receipt={"remaining":0,"hour_remaining":0,"reserved_at":"2026-12-12T09:30:09Z"}
        with patch("import_pokewallet_set_images.request",return_value='{"applied":true}') as rpc:
            self.assertTrue(budget.report_provider({},receipt,0,0))
            self.assertFalse(budget.report_provider({},receipt,None,1))
            rpc.assert_not_called()
            self.assertTrue(budget.report_provider({},receipt,1,1))
            self.assertTrue(rpc.call_args.args[0].endswith("rpc/cv_report_pokewallet_quota"))
            self.assertEqual(rpc.call_args.kwargs["payload"]["p_reserved_at"],receipt["reserved_at"])
            self.assertEqual(rpc.call_args.kwargs["payload"]["p_day_remaining"],1)
        with patch("import_pokewallet_set_images.request",return_value='{"applied":false}'):
            self.assertFalse(budget.report_provider({},receipt,1,1))

    def test_429_retry_after_preferred_and_daily_default_is_next_utc_day(self):
        now=datetime(2026,12,12,9,32,tzinfo=timezone.utc)
        self.assertEqual(budget.provider_retry_time({"Retry-After":"92"},0,now),now+timedelta(seconds=92))
        self.assertEqual(budget.provider_retry_time({},0,now),datetime(2026,12,13,tzinfo=timezone.utc))
        self.assertEqual(budget.provider_retry_time({},None,now),datetime(2026,12,12,10,tzinfo=timezone.utc))

if __name__=="__main__":
    unittest.main()
