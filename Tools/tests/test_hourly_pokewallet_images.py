import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_hourly_pokewallet_images as hourly


def card(num, set_id, status="missing", path=None):
    pid = "pk_" + f"{num:040x}"
    return dict(set_id=set_id,set_name="SV: Shrouded Fable",
                provider_id=pid,card_name="Card " + str(num),
                card_number=str(num),image_status=status,image_path=path)


class HourlyImageTests(unittest.TestCase):
    def test_code_card_does_not_block_or_consume_image_quota(self):
        physical=card(1,"101")
        code=dict(card(2,"101"),card_name="Code Card Booster Pack",card_number=None)
        sources={"cv_admin_set_languages":[dict(set_id="101",language="eng",expected_card_count=2)],
                 "cv_admin_pokewallet_catalog":[physical,code],"cv_admin_image_reviews":[],
                 "cv_admin_image_import_priority":[]}
        with patch.object(hourly,"records",side_effect=lambda table,*a,**kw:sources[table]):
            self.assertEqual(hourly.eligible_sets({})[0]["missing"],1)
        self.assertEqual(hourly.importer.unprocessed_cards([physical,code],{}),[physical])

    def test_numberless_v_union_bundles_do_not_block_single_card_imports(self):
        single=dict(card(1,"2545"),card_name="Gengar SWSH241 Prerelease Staff",
                    card_number="SWSH241")
        piece=dict(card(2,"2545"),card_name="Morpeko V Union SWSH218",
                   card_number="SWSH218")
        blank_bundle=dict(card(3,"2545"),card_name="Greninja V UNION Set of 4",
                          card_number=None)
        numbered_bundle=dict(card(4,"2545"),card_name="Morpeko V Union Set of 4",
                             card_number="SWSH218")
        unknown=dict(card(5,"2545"),card_name="Unnumbered single",card_number=None)
        rows=[single,piece,blank_bundle,numbered_bundle]
        sources={"cv_admin_set_languages":[dict(set_id="2545",language="eng",expected_card_count=4)],
                 "cv_admin_pokewallet_catalog":rows,
                 "cv_admin_image_reviews":[],
                 "cv_admin_image_import_priority":[]}
        self.assertEqual(hourly.importer.unprocessed_cards(rows,{}),[single,piece])
        with patch.object(hourly,"records",side_effect=lambda table,*a,**kw:sources[table]):
            result=hourly.eligible_sets({})
            self.assertEqual([(s["set_id"],s["count"],s["missing"]) for s in result],
                             [("2545",2,2)])
            rows[-1]=unknown
            self.assertEqual(hourly.eligible_sets({}),[])

    def test_staff_metadata_alone_never_autoapproves(self):
        r2=MagicMock()
        staff=dict(card(1,"2545"),card_name="Gengar SWSH241 Prerelease STAFF",
                   card_number="SWSH241")
        with self.assertRaisesRegex(ValueError,"Staff stamp requires independent image verification"):
            hourly.approval.verify_candidate(staff,{},r2,"bucket","2545")
        r2.head_object.assert_not_called()

    def test_r2_skip_uses_exact_id_or_set_identity_and_keeps_foreign_code(self):
        rows=[dict(card(1,"23600"),provider_id="pk_"+"a"*64,card_name="Pikachu",
                   set_name="SWSH08: Fusion Strike"),
              dict(card(2,"23600"),provider_id="pk_"+"b"*64,card_name="Raichu",
                   set_name="SWSH08: Fusion Strike"),
              dict(card(3,"23600"),provider_id="pk_"+"c"*64,card_name="Jigglypuff",
                   set_name="SWSH08: Fusion Strike")]
        keys=["archive/Pokemon TCG/Pokemon TCG/fusion-strike/en_US-SWSH8-001-pikachu.jpg",
              "archive/Pokemon TCG/Pokemon TCG/fusion-strike/en_US-SWSH9-002-raichu.jpg",
              "archive/pokewallet/old-folder/003_"+"c"*16+".jpg"]
        self.assertEqual(hourly.archive_coverage(rows,keys,{"23600":{"language":"eng"}}),
                         {rows[0]["provider_id"], rows[2]["provider_id"]})

    def test_archive_matches_artwork_labels_only_with_exact_identity(self):
        def fixture(number,name,char):
            return dict(card(number,"3040"),provider_id="pk_"+char*64,
                        card_name=name,set_name="SWSH10: Astral Radiance")
        rows=[fixture(162,"Hisuian Lilligant V Alternate Full Art","a"),
              fixture(163,"Hisuian Lilligant V Full Art","b"),
              fixture(164,"Beedrill V Staff","c"),
              fixture(165,"Origin Forme Dialga V Secret","d"),
              fixture(166,"Starmie V Full Art","e"),
              fixture(167,"Beedrill V Alternate Full Art","f"),
              fixture(167,"Beedrill V Full Art","1"),
              fixture(168,"Origin Forme Dialga VSTAR 168 189 Secret","2"),
              fixture(169,"Origin Forme Palkia VSTAR Secret 169","3"),
              fixture(170,"Scyther 171","4")]
        rows[7]["card_number"]="168/189"
        prefix="archive/Pokemon TCG/Pokemon TCG/astral-radiance/"
        keys=[prefix+n for n in [
              "en_US-SWSH10-162-hisuian_lilligant_v.jpg",
              "en_US-SWSH9-163-hisuian_lilligant_v.jpg",
              "en_US-SWSH10-164-beedrill_v.jpg",
              "en_US-SWSH10-165-palkia_v.jpg",
              "en_US-SWSH10-166-starmie_v.jpg",
              "en_US-SWSH10-166-starmie_v_variant.jpg",
              "en_US-SWSH10-167-beedrill_v.jpg",
              "en_US-SWSH10-168-origin_forme_dialga_vstar.jpg",
              "en_US-SWSH10-169-origin_forme_palkia_vstar.jpg",
              "en_US-SWSH10-170-scyther.jpg"]]
        result=hourly.archive_matches(rows,keys,{"3040":{"language":"eng"}})
        self.assertEqual(result,{rows[i]["provider_id"]:keys[j].removeprefix("archive/")
                                 for i,j in [(0,0),(7,7),(8,8)]})

    def test_shared_trainer_gallery_folder_needs_exact_parent_prefix_and_name(self):
        parent=dict(card(1,"3040"),set_name="SWSH10: Astral Radiance",card_name="Abomasnow")
        gallery=dict(card(2,"3068"),set_name="SWSH10: Astral Radiance Trainer Gallery",
                     card_name="Abomasnow",card_number="TG01/TG30")
        wrong=dict(card(3,"3068"),set_name=gallery["set_name"],card_name="Flapple",card_number="TG02/TG30")
        languages={sid:{"language":"eng"} for sid in ("3040","3068")}
        base="archive/Pokemon TCG/Pokemon TCG/astral-radiance/"
        keys=[base+"en_US-SWSH10-TG001-abomasnow.jpg",
              base+"en_US-SWSH09-TG002-flapple.jpg",base+"swsh10_en_tg002_std.jpg"]
        got=hourly.archive_matches([parent,gallery,wrong],keys,languages)
        self.assertEqual(got,{gallery["provider_id"]:keys[0].removeprefix("archive/")})

    def test_shiny_vault_requires_exact_parent_approved_code_and_embedded_name(self):
        base="archive/Pokemon TCG/Pokemon TCG/shining-fates/"
        anchor=base+"en_US-SF-001-yanma.jpg"
        parent=dict(card(1,"2754","matched",anchor.removeprefix("archive/")),
                    set_name="Shining Fates",card_name="Yanma")
        vault=lambda n,name,number: dict(card(n,"2781"),set_name="Shining Fates: Shiny Vault",
                                          card_name=name,card_number=number)
        wanted=vault(2,"Thievul","SV082/SV122")
        other=vault(3,"Nickit","SV081/SV122")
        bare=vault(4,"Eternatus V","SV121/SV122")
        wrong=vault(5,"Obstagoon","SV080/SV122")
        normal=vault(6,"Thievul","083/072")
        staff=vault(7,"Thievul Staff","SV084/SV122")
        expected=base+"en_US-SF-SV082-thievul.jpg"
        keys=[anchor,expected,base+"en_US-OTHER-SV081-nickit.jpg",base+"sf_en_sv121_std.jpg",
              base+"en_US-SF-SV080-cursola.jpg",base+"en_US-SF-083-thievul.jpg",
              base+"en_US-SF-SV084-thievul_staff.jpg",
              "archive/Pokemon TCG/Pokemon TCG/hidden-fates/en_US-SF-SV082-thievul.jpg"]
        languages={sid:{"language":"eng"} for sid in ("2754","2781")}
        rows=[parent,wanted,other,bare,wrong,normal,staff]
        self.assertEqual(hourly.archive_matches(rows,keys,languages)[wanted["provider_id"]],
                         expected.removeprefix("archive/"))
        disallowed={c["provider_id"] for c in [other,bare,wrong,normal,staff]}
        self.assertFalse(disallowed & hourly.archive_coverage(rows,keys,languages))
        for no_proof in ([wanted],[dict(parent,image_status="pending"),wanted],
                         [parent,dict(parent,set_id="duplicate-parent"),wanted],
                         [parent,wanted,vault(8,"Thievul Reverse Holo","SV082/SV122")]):
            self.assertNotIn(wanted["provider_id"],hourly.archive_coverage(no_proof,keys,languages))
        self.assertNotIn(wanted["provider_id"],hourly.archive_coverage(rows,keys[1:],languages))
        self.assertNotIn(wanted["provider_id"],hourly.archive_coverage(
            rows,keys+[base+"en_US-SF-SV082-thievul.webp"],languages))

    def test_archive_staging_preserves_claims_and_inserts_pending_only(self):
        cards=[card(n,"3040") for n in range(1,5)]
        a,b,c,d=[row["provider_id"] for row in cards]
        reviews={b:{"review_status":"rejected","candidate_path":"rejected.jpg"},
                 c:{"review_status":"approved","candidate_path":"archive/used.jpg"}}
        matches={a:"correct.jpg",b:"replacement.jpg",d:"used.jpg"}
        def db(url,headers,*,method,payload):
            self.assertEqual(method,"POST")
            self.assertIn("ignore-duplicates",headers["Prefer"])
            self.assertEqual(len(payload),1)
            row=payload[0]
            self.assertEqual((row["provider_id"],row["review_status"],row["candidate_path"]),
                             (a,"pending_review","correct.jpg"))
            self.assertIsNone(row["reviewed_by"])
            return hourly.json.dumps(payload)
        with patch.object(hourly.importer,"request",side_effect=db):
            self.assertEqual(hourly.stage_archive_reviews({},cards,reviews,matches),{"3040":1})
        self.assertEqual(reviews[a]["review_status"],"pending_review")
        self.assertEqual(reviews[b]["review_status"],"rejected")
        self.assertEqual(reviews[c]["review_status"],"approved")

    def test_archive_stages_even_without_provider_headroom(self):
        secrets={n:"dummy" for n in ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
                 "R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET")}
        with patch.dict(os.environ,secrets), patch.object(hourly,"artwork_keys",return_value=["archive/test.jpg"]), \
             patch.object(hourly,"eligible_sets",return_value=[]) as eligible, \
             patch.object(hourly.importer,"db_headers",return_value={}), \
             patch.object(hourly.quota,"current",return_value=None), \
             patch.object(hourly.quota,"hourly_remaining",return_value=0), \
             patch.object(hourly.importer,"run") as download:
            hourly.run()
        eligible.assert_called_once_with({},["archive/test.jpg"],stage_archive=True)
        download.assert_not_called()

    def test_budget_denial_stops_before_second_set(self):
        selected=[dict(set_id=str(i),slug="set",missing=1) for i in (101,102)]
        secrets={n:"dummy" for n in ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
                 "R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET")}
        def run_denied(**kwargs):
            self.assertFalse(kwargs["before_request"]())
            return {"attempted":0,"remaining_unstaged":1,"counts":{"uploaded":0},
                    "budget_exhausted":True}
        with patch.dict(os.environ,secrets), patch.object(hourly,"artwork_keys",return_value=[]), \
             patch.object(hourly,"eligible_sets",return_value=selected), \
             patch.object(hourly.importer,"db_headers",return_value={}), \
             patch.object(hourly.importer,"r2_client",return_value=MagicMock()), \
             patch.object(hourly.quota,"current",return_value=None), \
             patch.object(hourly.quota,"hourly_remaining",return_value=100), \
             patch.object(hourly.quota,"reserve",return_value={"allowed":False,"reason":"hourly_quota"}), \
             patch.object(hourly.importer,"run",side_effect=run_denied) as run:
            hourly.run()
        self.assertEqual(run.call_count,1)

    def test_provider_headroom_can_reclaim_an_attempt_without_unlocking_all_attempts(self):
        selected=[dict(set_id="101",slug="test",missing=10)]
        secrets={n:"dummy" for n in ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
                 "R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET")}
        receipts=iter([{"allowed":True,"remaining":0,"hour_remaining":0,"reserved_at":"receipt-1"},
                       {"allowed":True,"remaining":0,"hour_remaining":0,"reserved_at":"receipt-2"}])
        def mock_run(**kw):
            self.assertGreater(kw["limit"],1)
            self.assertTrue(kw["before_request"]())
            self.assertTrue(kw["after_request"](1,1))
            self.assertTrue(kw["before_request"]())
            self.assertTrue(kw["after_request"](0,0))
            return dict(attempted=2,remaining_unstaged=9,counts={"uploaded":1},
                        quota_remaining_day=0,quota_remaining_hour=0)
        with patch.dict(os.environ,secrets), patch.object(hourly,"artwork_keys",return_value=[]), \
             patch.object(hourly,"eligible_sets",return_value=selected), \
             patch.object(hourly.importer,"db_headers",return_value={}), \
             patch.object(hourly.importer,"r2_client",return_value=MagicMock()), \
             patch.object(hourly.quota,"current",return_value={"image_requests":999}), \
             patch.object(hourly.quota,"hourly_remaining",return_value=1), \
             patch.object(hourly.quota,"reserve",side_effect=receipts), \
             patch.object(hourly.quota,"report_provider",return_value=True) as report, \
             patch.object(hourly.importer,"run",side_effect=mock_run):
            hourly.run()
        self.assertEqual([x.args[1]["reserved_at"] for x in report.call_args_list],["receipt-1","receipt-2"])

    def test_429_stops_importer_without_a_second_provider_call(self):
        from urllib.error import HTTPError
        importer=hourly.importer
        after=MagicMock(return_value=True)
        err=HTTPError("https://example.invalid",429,"rate limited",
                      {"X-RateLimit-Remaining-Day":"0","X-RateLimit-Remaining-Hour":"0",
                       "Retry-After":"300"},None)
        env={n:"dummy" for n in ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
                 "R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET")}
        env["R2_ACCOUNT_ID"]="a"*32
        with patch.dict(os.environ,env),patch.object(importer,"SET_ID","1398"), \
             patch.object(importer,"SET_SLUG","test"), \
             patch.object(importer,"rows",return_value=[card(1,"1398"),card(2,"1398")]), \
             patch.object(importer,"existing_reviews",return_value={}), \
             patch.object(importer,"r2_client",return_value=MagicMock()), \
             patch.object(importer.urllib.request,"urlopen",side_effect=err) as call:
            result=importer.run(limit=2,delay=0,before_request=lambda:True,after_request=after)
        call.assert_called_once()
        self.assertEqual(result["counts"]["rate_limited"],1)
        self.assertEqual(after.call_args.args[:2],(0,0))
        self.assertIsNotNone(after.call_args.args[2])

    def test_name_to_slug_is_generic(self):
        self.assertEqual(hourly.slug_for("SV: Shrouded Fable"), "shrouded-fable")
        self.assertEqual(hourly.slug_for("SV07: Stellar Crown"), "stellar-crown")
        self.assertEqual(hourly.slug_for("Trading Card Game Classic"), "trading-card-game-classic")

    def test_promo_and_alphanumeric_card_numbers_have_safe_unique_r2_keys(self):
        importer=hourly.importer
        pid="pk_"+"a"*64
        old_slug=importer.SET_SLUG
        try:
            importer.SET_SLUG="scarlet-violet-promo-cards"
            for raw,slug in [
                ("SVP 175","svp-175"),("SVP 176","svp-176"),
                ("SVP 200","svp-200"),("SVP193","svp193"),
                ("TG01/TG30","tg01-tg30"),("15/102","15-102"),
            ]:
                path=importer.path_for({"provider_id":pid,"card_number":raw},"jpg")
                self.assertIn("/"+slug+"_",path)
                self.assertTrue(path.endswith(".jpg"))
            for raw in ("../secret","foo?bar","a\\\\b","SVP:175","", "S"*41):
                with self.assertRaises(ValueError):
                    importer.path_for({"provider_id":pid,"card_number":raw},"jpg")
        finally:
            importer.SET_SLUG=old_slug

    def test_only_known_unseen_forces_unown_punctuation_maps_to_safe_keys(self):
        importer=hourly.importer
        pid="pk_"+"a"*64
        with patch.object(importer,"SET_ID","1398"), patch.object(importer,"SET_SLUG","unseen-forces"):
            for number,name,key in [("!/28","Unown Holo Rare","exclamation-28"),
                                    ("?/28","Unown","question-28")]:
                actual=importer.path_for(dict(provider_id=pid,card_name=name,card_number=number),"jpg")
                self.assertEqual(actual,"pokewallet/unseen-forces/"+key+"_"+"a"*16+".jpg")
                r2=MagicMock()
                r2.head_object.return_value=dict(Metadata={"source":"pokewallet","set-id":"1398"},
                                                 ContentLength=300,ContentType="image/jpeg")
                self.assertEqual(hourly.approval.verify_candidate(
                    dict(provider_id=pid,card_name=name,card_number=number),
                    dict(candidate_path=actual),r2,"test-images","1398"),actual)
            with self.assertRaises(ValueError):
                importer.path_for(dict(provider_id=pid,card_name="Different card",card_number="!/28"),"jpg")
        with patch.object(importer,"SET_ID","7777"), self.assertRaises(ValueError):
            importer.path_for(dict(provider_id=pid,card_name="Unown",card_number="!/28"),"jpg")

    def test_bad_identity_does_not_spend_quota_or_block_following_card(self):
        importer=hourly.importer
        unsafe=dict(card(1,"1398"),card_number="../unexpected")
        safe=card(2,"1398")
        reserve=MagicMock(return_value=True)
        response=MagicMock()
        response.__enter__.return_value.headers={
            "X-RateLimit-Remaining-Day":"999","X-RateLimit-Remaining-Hour":"99"}
        response.__enter__.return_value.read.return_value=bytes.fromhex("ffd8ff")+b"x"*300+bytes.fromhex("ffd9")
        client=MagicMock()
        def insert(url,headers,*,method,payload):
            self.assertEqual(method,"POST")
            self.assertEqual(payload[0]["provider_id"],safe["provider_id"])
            self.assertEqual(payload[0]["review_status"],"pending_review")
            return json.dumps(payload).encode()
        with patch.object(importer,"SET_ID","1398"), patch.object(importer,"SET_SLUG","unseen-forces"), \
             patch.dict(os.environ,{"R2_BUCKET":"test-images","R2_ACCOUNT_ID":"a"*32,"POKEWALLET_API_KEY":"mock",
                                  "SUPABASE_SERVICE_ROLE_KEY":"mock","R2_ACCESS_KEY_ID":"mock","R2_SECRET_ACCESS_KEY":"mock"}), \
             patch.object(importer,"db_headers",return_value={}), \
             patch.object(importer,"rows",return_value=[unsafe,safe]), \
             patch.object(importer,"existing_reviews",return_value={}), \
             patch.object(importer,"r2_client",return_value=client), \
             patch.object(importer.urllib.request,"urlopen",return_value=response) as fetch, \
             patch.object(importer,"request",side_effect=insert):
            result=importer.run(limit=2,delay=0,before_request=reserve)
        reserve.assert_called_once()
        fetch.assert_called_once()
        self.assertIn(safe["provider_id"],fetch.call_args.args[0].full_url)
        self.assertEqual(result["counts"]["identity_skipped"],1)
        self.assertEqual(result["counts"]["uploaded"],1)
        self.assertEqual(result["remaining_unstaged"],1)

    def test_uses_only_complete_english_metadata_and_preserves_approvals(self):
        cards = [card(1,"23529"),card(2,"23529"),card(3,"23529","matched","Pokemon TCG/other/3.jpg"),
                 card(4,"44444"), card(5,"88888")]
        languages = [
            dict(set_id="23529",language="eng",expected_card_count=3),
            dict(set_id="44444",language="eng",expected_card_count=2), # incomplete
            dict(set_id="88888",language="jap",expected_card_count=1),
        ]
        reviews = [dict(provider_id=cards[2]["provider_id"], review_status="approved",
                        candidate_path="Pokemon TCG/other/3.jpg")]
        def fake_records(table,fields,headers,order="set_id"):
            return {"cv_admin_set_languages":languages,
                    "cv_admin_pokewallet_catalog":cards,
                    "cv_admin_image_reviews":reviews,
                    "cv_admin_image_import_priority":[]}[table]
        with patch.object(hourly,"records",side_effect=fake_records):
            sets=hourly.eligible_sets({})
        self.assertEqual(len(sets),1)
        self.assertEqual(sets[0]["set_id"],"23529")
        self.assertEqual(sets[0]["missing"],2)

    def test_closes_one_or_two_image_gaps_before_larger_partial_imports(self):
        cards = []
        reviews = []
        languages = []
        archived_only = set()

        def fixture(sid, statuses):
            languages.append(dict(set_id=sid,language="eng",expected_card_count=len(statuses)))
            for i,state in enumerate(statuses,1):
                pid = "pk_" + f"{int(sid)*1000+i:064x}"
                row = dict(card(i,sid),provider_id=pid,set_name="Set " + sid)
                if state == "matched":
                    row.update(image_status="matched",image_path=f"archive/source/{sid}/{i}.jpg")
                if state in ("archive review","pokewallet review","rejected"):
                    prefix = "pokewallet" if state == "pokewallet review" else "archive"
                    reviews.append(dict(provider_id=pid,
                        review_status="rejected" if state=="rejected" else "pending_review",
                        candidate_path=f"{prefix}/{sid}/{i}.jpg"))
                if state == "archive only":
                    archived_only.add(pid)
                cards.append(row)

        fixture("101", ["pokewallet review","no image","no image","no image"])
        fixture("102", ["archive review","matched","no image","no image"])
        fixture("103", ["pokewallet review","archive only","no image"])
        fixture("104", ["archive review","no image"])
        fixture("105", ["archive review","rejected","no image"])
        fixture("106", ["no image"])
        tables = {"cv_admin_set_languages":languages,
                  "cv_admin_pokewallet_catalog":cards,
                  "cv_admin_image_reviews":reviews,
                  "cv_admin_image_import_priority":[]}
        with patch.dict(os.environ, {"CARDVECTOR_IMAGE_PRIORITY_SET":""}), \
             patch.object(hourly,"records",side_effect=lambda table,*a,**kw: tables[table]), \
             patch.object(hourly,"archive_coverage",return_value=archived_only):
            sets = hourly.eligible_sets({},["test-key"])
        self.assertEqual([s["set_id"] for s in sets[:2]],["104","102"])
        self.assertEqual({s["set_id"] for s in sets if s["quick_finish"]},{"102","104"})
        self.assertEqual(sets[1]["ready_or_matched"],2)
        self.assertEqual(sets[1]["missing"],2)

    def test_base_set_archive_folders_and_legacy_names(self):
        def make(i, sid, name, number):
            return dict(card(i,sid),provider_id="pk_"+f"{i:064x}",
                        set_name={"22873":"SV01: Scarlet & Violet Base Set",
                                  "2585":"SWSH01: Sword & Shield Base Set"}[sid],
                        card_name=name,card_number=number)
        rows = [make(1,"22873","Pineco","001/198"),
                make(2,"22873","Poke Ball","185/198"),
                make(3,"2585","Vulpix","022/202"),
                make(4,"2585","Pokemon Center Lady","176/202"),
                make(5,"2585","Stamped Zacian V","211/202"),
                make(6,"2585","Water Energy",None),
                make(7,"22873","Scatterbug","008/198")]
        root="archive/Pokemon TCG/Pokemon TCG/"
        keys=[root+x for x in (
            "scarlet-violet/sv1_en_001-1.jpg",
            "scarlet-violet/sv1_en_185.jpg",
            "sword-shield/en_US-SWSH1-022-vulpix-1.jpg",
            "sword-shield/en_US-SWSH1-176-pokemon_center_lady.jpg",
            "sword-shield/en_US-SWSH1-211-zacian_v-1.jpg",
            "scarlet-violet-promos/sv1_en_008-1.jpg",
            "scarlet-violet/sv2_en_008.jpg")]
        lang={sid:{"language":"eng"} for sid in ("22873","2585")}
        self.assertEqual(set(hourly.archive_matches(rows,keys,lang)),
                         {x["provider_id"] for x in rows[:4]})
        duplicate=root+"sword-shield/en_US-SWSH1-022-vulpix.jpg"
        self.assertNotIn(rows[2]["provider_id"],
                         hourly.archive_matches(rows,keys+[duplicate],lang))

    def test_named_archive_folders_require_exact_embedded_identity(self):
        def make(i, sid, set_name, card_name, num):
            return dict(card(i,sid),provider_id="pk_"+f"{i:064x}",
                        set_name=set_name,card_name=card_name,card_number=num)
        rows = [
            make(1,"605","Base Set 2","Abra","065/130"),
            make(2,"605","Base Set 2","Zapdos","020/130"),
            make(3,"605","Base Set 2","Alakazam","001/130"),
            make(4,"1440","Gym Challenge","Blaine's Charizard","002/132"),
            make(5,"1440","Gym Challenge","Water Energy","132/132"),
            make(6,"1440","Gym Challenge","Viridian City Gym Stamped","123/132"),
            make(7,"1397","Aquapolis","Ampharos","001/147"),
            make(8,"2545","SWSH: Sword & Shield Promo Cards","Grookey","SWSH001"),
            make(9,"2545","SWSH: Sword & Shield Promo Cards","Scorbunny","SWSH002"),
        ]
        root="archive/Pokemon TCG/Pokemon TCG/"
        keys=[root+x for x in (
            "base-set-2/abra-base-set-2-b2-65.jpg",
            "base-set-2/sentret-base-set-2-b2-20.jpg",  # wrong name
            "base-set-2/b2_en_001.jpg",                  # anonymous
            "gym-challenge/blaines-charizard-gym-challenge-2.jpg",
            "gym-challenge/water-energy-gym-heroes-132.jpg", # wrong embedded set
            "gym-challenge/viridian-city-gym-gym-challenge-123.jpg",
            "aquapolis/ampharos-aquapolis-aq-1.jpg",
            "sword-shield-promos/en_US-Promo_SWSH-SWSH001-grookey.jpg",
            "sword-shield-promos/en_US-Promo_XY-SWSH002-scorbunny.jpg",
        )]
        lang={x["set_id"]:{"language":"eng"} for x in rows}
        self.assertEqual(set(hourly.archive_matches(rows,keys,lang)),
                         {rows[i]["provider_id"] for i in (0,3,6,7)})

    def test_specialty_sets_stay_eligible_but_sort_last(self):
        groups={"101":3,"2282":1,"22880":1}
        rows=[dict(card(i,sid),provider_id="pk_"+f"{int(sid)*100+i:064x}",
                   set_name="Set "+sid) for sid,n in groups.items() for i in range(1,n+1)]
        tables={
            "cv_admin_set_languages":[dict(set_id=sid,language="eng",expected_card_count=n)
                                       for sid,n in groups.items()],
            "cv_admin_pokewallet_catalog":rows,
            "cv_admin_image_reviews":[],
            "cv_admin_image_import_priority":[{"set_id":"2282"}],
        }
        with patch.dict(os.environ, {"CARDVECTOR_IMAGE_PRIORITY_SET":"22880"}), \
             patch.object(hourly,"records",side_effect=lambda table,*a,**kw: tables[table]):
            self.assertEqual([s["set_id"] for s in hourly.eligible_sets({})],
                             ["101","2282","22880"])

    def test_hourly_runner_stops_at_provider_quota(self):
        secrets={name:"dummy" for name in
                 ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
                  "R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET")}
        selected=[dict(set_id="23529",slug="shrouded-fable",count=107,
                       missing=107,partially_staged=0),
                  dict(set_id="23381",slug="temporal-forces",count=218,
                       missing=218,partially_staged=0)]
        result={"attempted":50,"remaining_unstaged":57,"counts":{"uploaded":50},
                "quota_remaining_day":700,"quota_remaining_hour":0}
        with patch.dict(os.environ,secrets),\
             patch.object(hourly,"eligible_sets",return_value=selected),\
             patch.object(hourly.importer,"db_headers",return_value={}),\
             patch.object(hourly.importer,"r2_client",return_value=MagicMock()),\
             patch.object(hourly,"artwork_keys",return_value=[]),\
             patch.object(hourly.quota,"hourly_remaining",return_value=100),\
             patch.object(hourly.quota,"current",return_value=None),\
             patch.object(hourly.quota,"reserve",return_value={"allowed":True}),\
             patch.object(hourly.importer,"run",return_value=result) as do_run,\
             patch.object(hourly.approval,"approve_set") as do_approve:
            hourly.run()
        self.assertEqual(do_run.call_count,1)
        do_approve.assert_not_called()

    def test_complete_set_is_approved_and_advances(self):
        secrets={name:"dummy" for name in
                 ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
                  "R2_ACCOUNT_ID","R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET")}
        selected=[dict(set_id="23529",slug="shrouded-fable",count=2,
                       missing=2,partially_staged=0),
                  dict(set_id="23381",slug="temporal-forces",count=1,
                       missing=1,partially_staged=0)]
        results=[
            {"attempted":2,"remaining_unstaged":0,"counts":{"uploaded":2},
             "quota_remaining_day":99,"quota_remaining_hour":98},
            {"attempted":1,"remaining_unstaged":0,"counts":{"uploaded":1},
             "quota_remaining_day":98,"quota_remaining_hour":97},
        ]
        with patch.dict(os.environ,secrets),\
             patch.object(hourly,"eligible_sets",return_value=selected),\
             patch.object(hourly.importer,"db_headers",return_value={}),\
             patch.object(hourly.importer,"r2_client",return_value=MagicMock()),\
             patch.object(hourly,"artwork_keys",return_value=[]),\
             patch.object(hourly.quota,"hourly_remaining",return_value=100),\
             patch.object(hourly.quota,"current",return_value=None),\
             patch.object(hourly.quota,"reserve",return_value={"allowed":True}),\
             patch.object(hourly.importer,"run",side_effect=results) as do_run,\
             patch.object(hourly.approval,"approve_set",return_value=(2,"approved")) as do_approve:
            hourly.run()
        self.assertEqual(do_run.call_count,2)
        self.assertEqual(do_approve.call_count,2)


    def test_cooldown_does_not_hide_existing_r2_matches_and_skips_only_active_misses(self):
        old, retry, fresh, linked, staged, indexed = [card(i,"101") for i in range(1,7)]
        other = dict(card(7,"102"),set_name="Other")
        linked.update(image_path="alternate/independently-matched.webp",image_status="matched")
        sources={"cv_admin_set_languages":[dict(set_id="101",language="eng",expected_card_count=6),
                                           dict(set_id="102",language="eng",expected_card_count=1)],
                 "cv_admin_pokewallet_catalog":[old,retry,fresh,linked,staged,indexed,other],
                 "cv_admin_image_reviews":[dict(provider_id=staged["provider_id"],
                                              candidate_path="other-source/staged.webp",
                                              review_status="pending_review")],
                 hourly.MISS_TABLE:[dict(provider_id=c["provider_id"],retry_at=when)
                     for c,when in [(old,"2099-01-01T00:00:00Z"),
                                    (retry,"2000-01-01T00:00:00Z"),
                                    (indexed,"2099-01-01T00:00:00Z"),
                                    (other,"2099-01-01T00:00:00Z")]],
                 "cv_admin_image_import_priority":[]}
        r2={indexed["provider_id"]:"Pokemon TCG/verified.webp"}
        with patch.object(hourly,"records",side_effect=lambda table,*a,**kw:sources[table]), \
             patch.object(hourly,"archive_matches",return_value=r2), \
             patch.object(hourly,"stage_archive_reviews") as stage:
            result=hourly.eligible_sets({},["r2"],stage_archive=True,use_cooldown=True)
        stage.assert_called_once()
        self.assertEqual(stage.call_args.args[-1],r2)
        self.assertEqual(len(result),1)
        self.assertFalse(result[0]["quick_finish"])
        self.assertEqual(result[0]["missing"],2)
        self.assertEqual(result[0]["cooldown_ids"],[old["provider_id"]])
        self.assertEqual(result[0]["retry_ids"],[retry["provider_id"]])
        self.assertEqual(result[0]["covered_ids"],[indexed["provider_id"]])

    def test_provider_miss_is_logged_and_saved_without_spending_on_other_source(self):
        from urllib.error import HTTPError
        importer=hourly.importer
        cards=[card(i,"1367") for i in range(1,6)]
        cooling,retry,fresh,matched,alternate=cards
        matched.update(image_path="other-source/approved.jpg",image_status="matched")
        reviews={alternate["provider_id"]:dict(review_status="review_later",
                                              candidate_path="other-source/deferred.jpg")}
        env={name:"dummy" for name in ("SUPABASE_SERVICE_ROLE_KEY","POKEWALLET_API_KEY",
              "R2_ACCESS_KEY_ID","R2_SECRET_ACCESS_KEY","R2_BUCKET")}
        env["R2_ACCOUNT_ID"]="a"*32
        errors=[HTTPError("https://example.invalid",code,"",
                {"X-RateLimit-Remaining-Day":"90","X-RateLimit-Remaining-Hour":"90"},None)
                for code in (404,410)]
        after=MagicMock(return_value=True)
        miss=MagicMock()
        reserve=MagicMock(return_value=True)
        with patch.dict(os.environ,env),patch.object(importer,"SET_ID","1367"), \
             patch.object(importer,"SET_SLUG","test"),patch.object(importer,"rows",return_value=cards), \
             patch.object(importer,"existing_reviews",return_value=reviews), \
             patch.object(importer,"r2_client",return_value=MagicMock()), \
             patch.object(importer.urllib.request,"urlopen",side_effect=errors) as call:
            result=importer.run(limit=2,delay=0,before_request=reserve,after_request=after,
                                defer_provider_ids=[cooling["provider_id"]],
                                retry_provider_ids=[retry["provider_id"]],on_unavailable=miss)
        self.assertEqual([req.args[0].full_url.split("/")[-1].split("?")[0]
                          for req in call.call_args_list],[fresh["provider_id"],retry["provider_id"]])
        self.assertEqual(miss.call_args_list[0].args,(fresh["provider_id"],404))
        self.assertEqual(miss.call_args_list[1].args,(retry["provider_id"],410))
        self.assertEqual(reserve.call_count,2)
        self.assertEqual(result["remaining_unstaged"],3)
        self.assertEqual(result["counts"]["unavailable"],2)

    def test_miss_storage_has_a_bounded_retry_and_rejects_rate_limits(self):
        from datetime import datetime,timezone
        pid="pk_"+"a"*64
        with patch.object(hourly.importer,"request") as rest:
            with self.assertRaises(ValueError):
                hourly.record_image_miss({},pid,429)
            hourly.record_image_miss({},pid,404)
        rest.assert_called_once()
        args,opts=rest.call_args
        self.assertIn(hourly.MISS_TABLE,args[0])
        self.assertEqual(opts["method"],"POST")
        self.assertEqual(opts["payload"]["provider_id"],pid)
        retry=datetime.fromisoformat(opts["payload"]["retry_at"])
        self.assertAlmostEqual((retry-datetime.now(timezone.utc)).total_seconds(),604800,delta=2)

if __name__ == "__main__":
    unittest.main()
