import sys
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

if __name__=="__main__":
    unittest.main()
