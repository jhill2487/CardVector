import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from pokewallet_metadata_reconciliation import catalog_counts, build_queue, prioritized_repair_key
from run_daily_pokewallet_import import make_state, step, ApiHTTPError


def item(sid, expected, language="eng"):
    return {"set_id":sid,"name":"Example "+sid,"language":language,"card_count":expected}


def card(i):
    return {"id":"pk_"+str(i),"card_info":{"name":"Pikachu","card_number":str(i),"product_type":"card"}}


class ReconciliationTests(unittest.TestCase):
    def test_catalog_scans_beyond_first_thousand_rows(self):
        rows=[{"set_id":"1"} for _ in range(1100)]+[{"set_id":"2"} for _ in range(50)]
        offsets=[]
        def page(offset, limit):
            offsets.append(offset)
            return rows[offset:offset+limit]
        self.assertEqual(catalog_counts(page),{"1":1100,"2":50})
        self.assertEqual(offsets,[0,1000])

    def test_missing_sets_and_partial_sets_are_queued_without_reimporting_complete(self):
        state=make_state()
        state.update({"sets":[item("1",3),item("2",5,"jap"),item("3",2),
                              item("4",0),item("5",4,"und")],"next_set":5,
                      "deferred_sets":{"3":{"last_404_day":"2026-12-06","set_index":2,"next_page":1,"next_offset":0}}})
        report=build_queue(state,{"1":3,"2":2}, "2026-12-06")
        self.assertEqual(report,{"sets_incomplete":1,"missing_printings":3})
        self.assertEqual(list(state["repair_sets"]),["2"])
        self.assertFalse(state["finished"])

    def test_repair_page_inserts_missing_without_duplicate_catalog_overwrite(self):
        state=make_state()
        state.update({"directory_enriched":True,"sets":[item("1",3)],"next_set":1,
                      "repair_sets":{"1":{"set_index":0,"next_page":1,"next_offset":0,
                                          "stored_at_scan":1,"next_attempt_day":"2026-12-06"}}})
        saved=[]
        def fetch(path):
            self.assertIn("/sets/1?page=1",path)
            return {"set":{"set_id":"1","total_cards":3},"cards":[card(1),card(2),card(3)]}
        result=step(state,fetch,lambda _,rows:saved.extend(rows),day="2026-12-06")
        self.assertEqual(result["requests"],1)
        self.assertEqual(len(saved),3)
        self.assertEqual(state["repair_sets"]["1"]["last_attempt_day"],"2026-12-06")
        self.assertEqual(step(state,fetch,lambda *_:None,day="2026-12-06")["requests"],0)

    def test_no_progress_backoff_then_retry(self):
        state=make_state()
        state.update({"directory_enriched":True,"sets":[item("1",100)],"next_set":1,
                      "repair_sets":{"1":{"set_index":0,"next_page":1,"next_offset":0,
                                          "last_attempt_day":"2026-12-06",
                                          "last_attempt_count":0}}})
        build_queue(state,{}, "2026-12-07")
        self.assertEqual(state["repair_sets"]["1"]["next_attempt_day"],"2026-12-09")
        def fail(_):
            self.fail("A set on cooldown must not call PokéWallet")
        self.assertEqual(step(state,fail,lambda *_:None,day="2026-12-07")["requests"],0)
        build_queue(state,{}, "2026-12-09")
        self.assertEqual(state["repair_sets"]["1"]["next_attempt_day"],"2026-12-09")

    def test_normalization_upgrade_resets_old_cooldown_once(self):
        state=make_state()
        state.update({"sets":[item("1",100)],"next_set":1,
                      "repair_sets":{"1":{"set_index":0,"next_page":1,"next_offset":0,
                                          "last_attempt_day":"2026-12-07",
                                          "last_attempt_count":0}}})
        result=build_queue(state,{}, "2026-12-07", reset_retries=True)
        self.assertEqual(result["sets_incomplete"],1)
        self.assertNotIn("last_attempt_day",state["repair_sets"]["1"])
        self.assertEqual(state["repair_sets"]["1"]["next_attempt_day"],"2026-12-07")

    def test_prioritize_confirmed_unnumbered_then_zero_count_sets(self):
        repairs={
            "888":{"stored_at_scan":12,"expected_at_scan":60,"next_attempt_day":"2026-12-07"},
            "23973":{"stored_at_scan":0,"expected_at_scan":121,"next_attempt_day":"2026-12-07"},
            "777":{"stored_at_scan":0,"expected_at_scan":300,"next_attempt_day":"2026-12-07"},
        }
        self.assertEqual(prioritized_repair_key(repairs,"2026-12-07"),"23973")
        repairs["23973"]["last_attempt_day"]="2026-12-07"
        self.assertEqual(prioritized_repair_key(repairs,"2026-12-07"),"777")
        repairs["777"]["next_attempt_day"]="2026-12-09"
        self.assertEqual(prioritized_repair_key(repairs,"2026-12-07"),"888")
        repairs["888"]["last_attempt_day"]="2026-12-07"
        self.assertIsNone(prioritized_repair_key(repairs,"2026-12-07"))

    def test_404_repair_is_not_retried_repeatedly_on_same_day(self):
        state=make_state()
        state.update({"directory_enriched":True,"sets":[item("1",100)],"next_set":1,
                      "repair_sets":{"1":{"set_index":0,"next_page":1,"next_offset":0,
                                          "stored_at_scan":0,"next_attempt_day":"2026-12-06"}}})
        calls=[]
        def missing(path):
            calls.append(path)
            raise ApiHTTPError(404)
        step(state,missing,lambda *_:None,day="2026-12-06")
        step(state,missing,lambda *_:None,day="2026-12-06")
        self.assertEqual(len(calls),1)


if __name__=="__main__":
    unittest.main()
