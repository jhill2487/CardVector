const {PGlite}=require(process.env.CARDVECTOR_PGLITE_MODULE||"@electric-sql/pglite");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const assert=require("node:assert/strict");
const migration=name=>readFileSync(join(__dirname,"../../supabase/migrations",name),"utf8");
(async()=>{
  const db=new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role;
    create schema cv_internal; create schema auth;
    create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;
    create function auth.jwt() returns jsonb language sql stable as $$select '{}'::jsonb$$;
    create table cv_admin_pokewallet_catalog (provider_id text primary key,set_id text,set_name text,card_name text,card_number text,variants jsonb,image_status text,image_path text);
    create table cv_admin_set_languages(set_id text primary key,language text);
    create table cv_admin_image_reviews(provider_id text primary key,review_status text,candidate_path text);
    create table cv_admin_pokewallet_market(provider_id text primary key, rarity text,tcgplayer_url text,tcgplayer_prices jsonb,fetched_at timestamptz);
    create table cv_wanted_requests(source text constraint cv_wanted_requests_source_check check(source in ('pokewallet','tcgdex')),card_id text,preferred_finish text);
    insert into cv_wanted_requests values ('pokewallet','legacy','holo');
    insert into cv_admin_set_languages values ('old','eng'),('energy','eng'),('sm7','jap');
    insert into cv_admin_pokewallet_catalog values
     ('sm7_1','sm7','SM7: Celestial Storm','Fixture','001','["holo"]','missing',null),
     ('old_1','old','Old set','Charizard','001','["holo"]','missing',null),
     ('old_2','old','Old set','Bulbasaur','002','["holo"]','matched','should-not-leak.jpg'),
     ('en_1','energy','Mega Energies','Fire Energy','001','["holo"]','matched','approved.jpg'),
     ('en_2','energy','Mega Energies','Grass Energy','002','["holo"]','missing',null);
    insert into cv_admin_image_reviews values ('en_1','approved','approved.jpg'), ('old_2','pending_review','should-not-leak.jpg');
  `);
  await db.exec(migration("20261213193907_add_private_catalog_printing_links.sql"));
  await db.exec(`
    insert into cv_internal.cardcorpus_catalog_sets values ('japanese/aura-seeker','Aura Seeker','m7','2026-11-27','https://pokemon.cardcorpus.com/v1/sets/japanese/aura-seeker.json');
    insert into cv_internal.cardcorpus_catalog_printings (source_set_id,printed_code,source_card_id,source_variant_id,collector_number,name_english,name_japanese,finish,private_r2_key,image_sha256,verification_method)
      select 'japanese/aura-seeker','m7',n::text,'plain',lpad(n::text,3,'0')||'/078',
       case when n in (57,96,110,114) then 'Mega Lucario Z ex' else 'Fixture' end,
       case when n in (57,96,110,114) then 'メガルカリオZex' else 'Fixture' end,
       'holo','cards/ja/m7/private-'||n||'.avif',repeat('a',64),'independent_visual' from generate_series(1,114)n;
  `);
  await db.exec(migration("20261213220000_publish_verified_card_printings.sql"));
  await db.exec(migration("20261213220200_prioritize_exact_printed_set_codes.sql"));
  await db.exec("set role anon");
  for(const query of ["Aura Seeker","ハドウシーカー","M7"]){
    const {rows}=await db.query("select * from cv_public_catalog_search($1,'set')",[query]);
    assert.equal(rows.length,114);
    assert.equal(new Set(rows.map(r=>r.provider_id)).size,114);
    assert.ok(rows.every(r=>r.image_path===null));
    assert.doesNotMatch(JSON.stringify(rows),/private-|verification_method|image_sha256|private_r2_key/);
  }
  const lucario=(await db.query("select * from cv_public_catalog_search('メガルカリオZex','name','cc:japanese/aura-seeker')")).rows;
  assert.deepEqual(lucario.map(r=>r.card_number),["057/078","096/078","110/078","114/078"]);
  const sets=(await db.query("select * from cv_public_catalog_sets()")).rows;
  assert.equal(Number(sets.find(r=>r.set_name==="Aura Seeker").approved_images),0);
  assert.equal(Number(sets.find(r=>r.set_name==="Mega Energies").imported_cards),1);
  assert.equal((await db.query("select image_path from cv_public_catalog_search('Old set','set') where provider_id='old_2'")).rows[0].image_path,null);
  await assert.rejects(db.query("select * from cv_internal.cardcorpus_catalog_printings"),/permission denied/);
  await db.exec("reset role");
  await db.query("insert into cv_wanted_requests values ('cardcorpus',$1,'holo')",[lucario[3].provider_id]);
  const wants=(await db.query("select * from cv_wanted_requests order by source")).rows;
  assert.deepEqual(wants.map(w=>w.card_id),["cc:japanese/aura-seeker/114/plain","legacy"]);
  await db.close();
  console.log("Public-search PostgreSQL fixture passed.");
})().catch(error=>{console.error(error);process.exitCode=1;});
