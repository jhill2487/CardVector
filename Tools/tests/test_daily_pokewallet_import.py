import importlib.util
import unittest
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
spec=importlib.util.spec_from_file_location("daily",Path(__file__).resolve().parents[1]/"run_daily_pokewallet_import.py")
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

def card(n):
    return {"id":"pk_"+str(n),"card_info":{"name":"Pikachu","card_number":str(n),"product_type":"card"}}

class DailyTests(unittest.TestCase):
    def test_code_card_is_skipped_across_page_resume_and_reconciliation(self):
        state=mod.make_state()
        state.update({"directory_enriched":True,
                      "sets":[{"set_id":"30","name":"Example","language":"eng","card_count":3}]})
        code={"id":"pk_code","card_info":{"name":"Code Card Example","product_type":"card"}}
        # It can be placed after a partial page is checkpointed.
        def fetch(_):
            return {"set":{"set_id":"30","total_cards":3},"cards":[card(1),code,card(2)]}
        writes=[]
        def write(_,rows):
            writes.extend(r["provider_id"] for r in rows)
        mod.step(state,fetch,write,cap=1,day="2026-12-13")
        self.assertEqual(writes,["pk_1"])
        mod.step(state,fetch,write,cap=3,day="2026-12-13")
        self.assertEqual(writes,["pk_1","pk_2"])
        self.assertEqual(state["code_card_counts"],{"30":1})
        self.assertEqual(mod.build_queue(state,{"30":2},"2026-12-13")["missing_printings"],0)
        self.assertEqual(mod.build_queue(state,{"30":1},"2026-12-13")["missing_printings"],1)

    def test_404_preserves_mid_page_cursor_and_does_not_block_next_set(self):
        state=mod.make_state()
        state.update({"directory_enriched":True,"next_page":2,"next_offset":1,
                      "sets":[{"set_id":"24002","name":"Arceus LV.X Deck","language":"jap"},
                              {"set_id":"30","name":"White Flare","language":"eng"}]})
        calls=[]
        writes=[]
        def missing_then_next(path):
            calls.append(path)
            if "/sets/24002?" in path:
                raise mod.ApiHTTPError(404)
            return {"set":{"set_id":"30","total_cards":1},"cards":[card(1)]}
        def write(checkpoint,rows):
            writes.extend(r["provider_id"] for r in rows)
        first=mod.step(state,missing_then_next,write,max_requests=2,day="2026-12-02")
        self.assertEqual(first["requests"],2)
        self.assertEqual(first["sets_complete"],1)
        self.assertEqual(first["sets_deferred"],1)
        self.assertEqual(writes,["pk_1"])
        self.assertEqual(state["next_set"],2)
        self.assertFalse(state["finished"])
        same_day=mod.step(state,missing_then_next,write,max_requests=2,day="2026-12-02")
        self.assertEqual(same_day["requests"],0)
        self.assertEqual(len(calls),2)
        def restored(path):
            self.assertIn("/sets/24002?page=2&limit=200",path)
            return {"set":{"set_id":"24002","total_cards":202},"cards":[card(201),card(202)]}
        mod.step(state,restored,write,max_requests=2,day="2026-12-03")
        self.assertEqual(writes,["pk_1","pk_202"])
        self.assertEqual(state["deferred_sets"],{})
        self.assertTrue(state["finished"])

    def test_non_404_does_not_advance_or_defer_the_set(self):
        state=mod.make_state()
        state.update({"directory_enriched":True,"sets":[{"set_id":"30","name":"White Flare","language":"eng"}]})
        def failed(path):
            raise mod.ApiHTTPError(429)
        with self.assertRaisesRegex(mod.ApiHTTPError,"HTTP 429"):
            mod.step(state,failed,lambda *_:None,day="2026-12-02")
        self.assertEqual(state["next_set"],0)
        self.assertEqual(state["deferred_sets"],{})

    def test_exactly_750_and_continue_next_day_without_skips(self):
        state=mod.make_state()
        source=[card(n) for n in range(1,801)]
        writes=[]
        def fetch(path):
            if path=="/sets":
                return {"data":[{"set_id":"30","name":"Delta Reign","release_date":"12th November, 2026"}]}
            page=int(path.split("page=")[1].split("&")[0])
            start=(page-1)*mod.PAGE_SIZE
            return {"set":{"set_id":"30","total_cards":800},
                    "cards":source[start:start+mod.PAGE_SIZE]}
        def write(checkpoint,rows):
            writes.extend(r["provider_id"] for r in rows)
        first=mod.step(state,fetch,write,cap=750,max_requests=40,day="2026-11-11")
        self.assertEqual(first["today"],750)
        self.assertEqual((state["next_set"],state["next_page"],state["next_offset"]),(0,4,150))
        self.assertFalse(state["finished"])
        same_day=mod.step(state,fetch,write,cap=750,max_requests=40,day="2026-11-11")
        self.assertEqual(same_day["today"],0)
        second=mod.step(state,fetch,write,cap=750,max_requests=40,day="2026-11-12")
        self.assertEqual(second["today"],50)
        self.assertTrue(state["finished"])
        self.assertEqual(len(set(writes)),800)
        self.assertEqual(len(writes),800)
        self.assertEqual(state["cards_imported"],800)
        third=mod.step(state,fetch,write,cap=750,max_requests=40,day="2026-11-13")
        self.assertEqual(third["today"],0)

    def test_manual_topup_only_adds_remaining_250_and_preserves_cursor(self):
        state=mod.make_state()
        source=[card(n) for n in range(1,1101)]
        writes=[]
        def fetch(path):
            if path=="/sets":
                return {"data":[{"set_id":"30","name":"White Flare","language":"eng","release_date":"13th November, 2026"}]}
            page=int(path.split("page=")[1].split("&")[0])
            return {"set":{"set_id":"30","total_cards":len(source)},
                    "cards":source[(page-1)*mod.PAGE_SIZE:page*mod.PAGE_SIZE]}
        def write(checkpoint,rows):
            writes.extend(row["provider_id"] for row in rows)
        first=mod.step(state,fetch,write,cap=750,max_requests=40,day="2026-11-13")
        self.assertEqual(first["today"],750)
        self.assertEqual(state["next_offset"],150)
        topup=mod.step(state,fetch,write,cap=mod.MANUAL_TOPUP_CAP,
                       daily_ceiling=mod.MANUAL_DAILY_CEILING,day="2026-11-13")
        self.assertEqual(topup["today"],250)
        self.assertEqual(state["daily_imported"],1000)
        self.assertEqual((state["next_page"],state["next_offset"]),(6,0))
        self.assertEqual(len(set(writes)),1000)
        repeat=mod.step(state,fetch,write,cap=mod.MANUAL_TOPUP_CAP,
                        daily_ceiling=mod.MANUAL_DAILY_CEILING,day="2026-11-13")
        self.assertEqual(repeat["today"],0)
        self.assertEqual(len(writes),1000)
        next_day=mod.step(state,fetch,write,cap=750,day="2026-11-14")
        self.assertEqual(next_day["today"],100)
        self.assertTrue(state["finished"])

    def test_sealed_products_do_not_count_against_750(self):
        state=mod.make_state()
        rows=[{"id":"pack","card_info":{"product_type":"sealed"}}]+[card(n) for n in range(1,10)]
        def fetch(path):
            if path=="/sets":return {"data":[{"set_id":"1","name":"Chaos Rising","release_date":"28th March, 2025"}]}
            return {"set":{"set_id":"1","total_cards":len(rows)},"cards":rows}
        imported=[]
        result=mod.step(state,fetch,lambda s,rs:imported.extend(rs),cap=750,max_requests=10)
        self.assertEqual(result["today"],9)
        self.assertTrue(result["finished"])
        self.assertEqual(len(imported),9)

    def test_unnumbered_physical_cards_are_imported_as_null_without_affecting_numbered(self):
        state=mod.make_state()
        state.update({"directory_enriched":True,"sets":[{"set_id":"23721",
                      "name":"Expansion Pack","language":"jap","card_count":2}]})
        rows=[
            {"id":"pk_unnumbered","card_info":{"name":"Japanese Pikachu","product_type":"card"}},
            {"id":"pk_numbered","card_info":{"name":"Charizard","card_number":"004/102",
                                                "product_type":"card"}},
            {"id":"pk_sealed","card_info":{"name":"Booster Box","product_type":"sealed"}},
            {"id":"","card_info":{"name":"Unidentified card","product_type":"card"}}
        ]
        saved=[]
        def fetch(path):
            return {"set":{"set_id":"23721","language":"jap","total_cards":4},"cards":rows}
        result=mod.step(state,fetch,lambda _,data:saved.extend(data),day="2026-12-07")
        self.assertEqual(result["today"],2)
        self.assertEqual(len(saved),2)
        self.assertEqual(saved[0]["provider_id"],"pk_unnumbered")
        self.assertIsNone(saved[0]["card_number"])
        self.assertEqual(saved[1]["card_number"],"004/102")
        self.assertTrue(state["finished"])

    def test_normalized_card_missing_id_is_rejected(self):
        result=mod.normalize_card({"card_info":{"name":"Pikachu"}},
                                  {"set_id":"1","name":"Test"})
        self.assertIsNone(result)

    def test_provider_records_have_variants_without_image_reconciliation(self):
        state=mod.make_state()
        example={"id":"pk_heracross","card_info":{"name":"Heracross",
                 "card_number":"001/103","variants":["Normal","Reverse Holofoil"]}}
        def fetch(path):
            if path=="/sets":
                return {"data":[{"set_id":"24831","name":"Delta Reign"}]}
            return {"set":{"set_id":"24831","total_cards":1},"cards":[example]}
        saved=[]
        mod.step(state,fetch,lambda checkpoint,rows:saved.extend(rows),day="2026-11-11")
        self.assertEqual(len(saved),1)
        self.assertEqual(saved[0]["provider_id"],"pk_heracross")
        self.assertEqual(saved[0]["variants"],["Normal","Reverse Holofoil"])
        self.assertEqual(saved[0]["image_status"],"pending")
        self.assertIsNone(saved[0]["image_path"])

    def test_human_dates_newest_first(self):
        sets=mod.normalize_sets({"data":[
            {"set_id":"1","name":"Old","release_date":"28th March, 2025"},
            {"set_id":"2","name":"New","release_date":"2nd November, 2026"},
            {"set_id":"3","name":"Ancient","release_date":"4th May, 2011"}]})
        self.assertEqual([s["set_id"] for s in sets],["2","1","3"])

    def test_provider_language_and_card_counts_override_name_guessing(self):
        rows=mod.normalize_sets({"data":[
            {"set_id":"99","name":"Unknown Promo Set","language":"eng",
             "card_count":200,"number_count":199,"sealed_count":3},
            {"set_id":"98","name":"Delta Reign","language":"jap",
             "card_count":25,"sealed_count":0}]})
        indexed={row["set_id"]:row for row in rows}
        self.assertEqual(indexed["99"]["language"],"eng")
        self.assertEqual(indexed["99"]["card_count"],200)
        self.assertEqual(indexed["99"]["number_count"],199)
        self.assertEqual(indexed["98"]["language"],"jap")
        self.assertEqual(indexed["98"]["card_count"],25)

    def test_existing_checkpoint_refresh_keeps_cursor_and_no_duplicate_pages(self):
        state=mod.make_state()
        state.update({"sets":[{"set_id":"2","name":"Delta Reign"},
                              {"set_id":"1","name":"Unknown Promo Set"}],
                      "next_set":1,"next_page":2,"next_offset":40,
                      "page_size":100,"cards_imported":140})
        calls=[]
        rows=[card(n) for n in range(1,201)]
        def fetch(path):
            calls.append(path)
            if path=="/sets":
                # Incoming order differs; never reorder existing cursor's sets.
                return {"data":[
                    {"set_id":"1","name":"Unknown Promo Set","language":"eng",
                     "card_count":200,"sealed_count":0},
                    {"set_id":"2","name":"Delta Reign","language":"jap",
                     "card_count":25,"sealed_count":0}]}
            self.assertIn("/sets/1?page=1",path)
            return {"set":{"set_id":"1","total_cards":200,"language":"eng"},
                    "cards":rows}
        persisted=[]
        outcome=mod.step(state,fetch,lambda st,data:persisted.extend(data),
                         max_requests=5,cap=60,day="2026-11-12")
        self.assertEqual(calls[0],"/sets")
        self.assertEqual(outcome["today"],60)
        self.assertEqual((state["next_set"],state["next_page"],state["next_offset"]),
                         (2,1,0))
        self.assertEqual(state["cards_imported"],200)
        self.assertEqual(len(persisted),60)
        self.assertEqual(state["sets"][0]["set_id"],"2")
        self.assertEqual(state["sets"][1]["card_count"],200)
        self.assertTrue(state["directory_enriched"])

    def test_historical_page_size_migration_is_lossless(self):
        state=mod.make_state()
        state.update({"sets":[{"set_id":"30","name":"Shrouded Fable","language":"eng"}],
                      "next_page":2,"next_offset":40,"page_size":100,
                      "cards_imported":140,"directory_enriched":True})
        src=[card(n) for n in range(1,251)]
        saved=[]
        calls=[]
        def fetch(path):
            calls.append(path)
            page=int(path.split("page=")[1].split("&")[0])
            self.assertIn("limit=200",path)
            return {"set":{"set_id":"30","total_cards":len(src),"language":"eng"},
                    "cards":src[(page-1)*mod.PAGE_SIZE:page*mod.PAGE_SIZE]}
        summary=mod.step(state,fetch,lambda st,rows:saved.extend(r["provider_id"] for r in rows),
                         cap=200,max_requests=4,day="2026-11-20")
        self.assertEqual(summary["today"],110)
        self.assertEqual(state["page_size"],200)
        self.assertEqual(calls[0].split("page=")[1].split("&")[0],"1")
        self.assertEqual(saved,[r["id"] for r in src[140:]])
        self.assertTrue(state["finished"])

    def test_provider_language_rejects_wrong_set_page(self):
        state=mod.make_state()
        def fetch(path):
            if path=="/sets":
                return {"data":[{"set_id":"3","name":"Provider Set",
                                 "language":"eng","card_count":1}]}
            return {"set":{"set_id":"3","total_cards":1,"language":"jap"},
                    "cards":[card(1)]}
        with self.assertRaisesRegex(RuntimeError,"language mismatch"):
            mod.step(state,fetch,lambda st,rows:None)
        self.assertEqual((state["next_set"],state["next_page"],state["next_offset"]),
                         (0,1,0))
        self.assertEqual(state["cards_imported"],0)

    def test_request_budget_resumes(self):
        state=mod.make_state()
        calls=[]
        def fetch(path):
            calls.append(path)
            if path=="/sets":return {"data":[{"set_id":"1","name":"Delta Reign"}]}
            page=int(path.split("page=")[1].split("&")[0])
            return {"set":{"set_id":"1","total_cards":400},"cards":[card((page-1)*mod.PAGE_SIZE+n) for n in range(1,mod.PAGE_SIZE+1)]}
        first=mod.step(state,fetch,lambda s,rs:None,cap=750,max_requests=2)
        self.assertEqual(first["today"],200)
        self.assertEqual(state["next_page"],2)
        second=mod.step(state,fetch,lambda s,rs:None,cap=750,max_requests=5)
        self.assertEqual(second["today"],200)
        self.assertTrue(state["finished"])
        self.assertEqual(state["cards_imported"],400)


    def test_imports_japanese_and_english_sets_but_not_standalone_energies(self):
        state=mod.make_state()
        entries=[
            {"set_id":"1","name":"English Expansion","language":"eng","release_date":"1st June, 2026"},
            {"set_id":"2","name":"Japanese Expansion","language":"jap","release_date":"1st May, 2026"},
            {"set_id":"3","name":"Mega Evolution Energies","language":"eng","release_date":"1st April, 2026"}
        ]
        calls=[]
        def fetch(path):
            calls.append(path)
            if path=="/sets":return {"data":entries}
            set_id=path.split("/")[2].split("?")[0]
            return {"set":{"set_id":set_id,"language":"jap" if set_id=="2" else "eng","total_cards":1},
                    "cards":[card(int(set_id))]}
        saved=[]
        result=mod.step(state,fetch,lambda checkpoint,rows:saved.extend(rows),cap=100)
        self.assertTrue(result["finished"])
        self.assertEqual(len(saved),2)
        self.assertEqual(len([path for path in calls if "/sets/3?" in path]),0)
        self.assertEqual({row["set_id"] for row in saved},{"1","2"})

if __name__=="__main__":
    unittest.main()
