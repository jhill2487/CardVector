/* Isolated PostgreSQL regression fixture; never points at production.
 * Run: npm install --prefix /tmp/cardvector-pg @electric-sql/pglite@0.3.15
 * CARDVECTOR_PGLITE_MODULE=/tmp/cardvector-pg/node_modules/@electric-sql/pglite node Tools/tests/test_bulk_image_approval_jobs.cjs
 * Fixture uses the two production review trigger bodies. Only auth and cron
 * scheduling are mocked. The worker runs as a separate database operation.
 */
const {PGlite}=require(process.env.CARDVECTOR_PGLITE_MODULE || "@electric-sql/pglite");
const assert=require("node:assert/strict");
const {readFileSync}=require("node:fs");
const {join}=require("node:path");
const fixture="\ncreate schema cv_internal;\ncreate schema auth;\ncreate schema cron;\ncreate role anon;\ncreate role authenticated;\ncreate role service_role;\ncreate table auth.users(id uuid primary key, email text, banned_until timestamptz);\ncreate function auth.uid() returns uuid language sql stable as $$\n  select nullif(current_setting('request.jwt.claim.sub', true),'')::uuid\n$$;\ncreate function auth.jwt() returns jsonb language sql stable as $$\n  select jsonb_build_object('email',current_setting('request.jwt.claim.email',true))\n$$;\ncreate table cron.mock_schedule(name text primary key, cadence text, command text);\ncreate function cron.schedule(text,text,text) returns bigint language sql as $$\n  insert into cron.mock_schedule values ($1,$2,$3) returning 1::bigint\n$$;\ncreate table public.cv_admin_pokewallet_catalog (\n  provider_id text primary key, set_id text, card_number text,\n  image_status text default 'missing', image_path text\n);\ncreate table public.cv_admin_image_reviews (\n provider_id text primary key references public.cv_admin_pokewallet_catalog(provider_id),\n review_status text not null default 'pending_review',\n candidate_path text, approval_method text default 'manual',\n reviewed_by uuid, reviewed_at timestamptz\n);\ncreate table public.cv_admin_set_languages (set_id text primary key, language text);\ninsert into public.cv_admin_set_languages values ('en1','eng'), ('en2','eng'), ('jp1','jpn');\ninsert into auth.users values ('00000000-0000-0000-0000-000000000001','jhill2487@gmail.com',null);\ninsert into public.cv_admin_pokewallet_catalog (provider_id,set_id,card_number)\n select 'pk_'||lpad(i::text,48,'0'), case when i = 36 then 'jp1' when i > 30 then 'en2' else 'en1' end, i::text\n from generate_series(1,37) i;\ninsert into public.cv_admin_image_reviews (provider_id,candidate_path)\n select 'pk_'||lpad(i::text,48,'0'), 'cards/en/'||i::text||'.jpg' from generate_series(1,37) i;\n";
const productionTriggerFixture="CREATE OR REPLACE FUNCTION cv_internal.sync_approved_catalog_image()\n RETURNS trigger\n LANGUAGE plpgsql\n SECURITY DEFINER\n SET search_path TO ''\nAS $function$\nbegin\n  if new.review_status = 'approved' then\n    -- Existing check constraints require a safe relative image path.\n    update public.cv_admin_pokewallet_catalog\n       set image_status = 'matched',\n           image_path = new.candidate_path\n     where provider_id = new.provider_id;\n  elsif tg_op = 'UPDATE'\n      and old.review_status = 'approved'\n      and old.candidate_path is not null then\n    -- A revoked/rejected decision restores the original missing state\n    -- only when it still owns the catalog's image path.\n    update public.cv_admin_pokewallet_catalog\n       set image_status = 'missing', image_path = null\n     where provider_id = new.provider_id\n       and image_path = old.candidate_path;\n  end if;\n  return new;\nend;\n$function$\n;\nCREATE OR REPLACE FUNCTION cv_internal.validate_shared_artwork_review()\n RETURNS trigger\n LANGUAGE plpgsql\n SECURITY DEFINER\n SET search_path TO ''\nAS $function$\ndeclare\n  target_set text;\n  target_number text;\nbegin\n  if new.review_status <> 'approved' then\n    return new;\n  end if;\n  if new.candidate_path is null or btrim(new.candidate_path) = '' then\n    raise exception 'Approved images require a candidate path';\n  end if;\n  select set_id, card_number into target_set, target_number\n    from public.cv_admin_pokewallet_catalog\n   where provider_id = new.provider_id;\n  if target_set is null or target_number is null then\n    raise exception 'Approved artwork requires a known catalog card identity';\n  end if;\n  -- Serialize simultaneous approvals for the same R2 object to avoid races.\n  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(new.candidate_path,0));\n  if exists (\n    select 1 from public.cv_admin_image_reviews other\n    join public.cv_admin_pokewallet_catalog sibling\n      on sibling.provider_id = other.provider_id\n    where other.candidate_path = new.candidate_path\n      and other.review_status = 'approved'\n      and other.provider_id <> new.provider_id\n      and (sibling.set_id is distinct from target_set\n        or sibling.card_number is distinct from target_number)\n  ) then\n    raise exception 'Image already belongs to another set or collector number';\n  end if;\n  return new;\nend;\n$function$\n;CREATE TRIGGER cv_admin_image_review_catalog_sync AFTER INSERT OR UPDATE OF review_status, candidate_path ON public.cv_admin_image_reviews FOR EACH ROW EXECUTE FUNCTION cv_internal.sync_approved_catalog_image();\nCREATE TRIGGER cv_admin_review_same_artwork_guard BEFORE INSERT OR UPDATE OF review_status, candidate_path ON public.cv_admin_image_reviews FOR EACH ROW EXECUTE FUNCTION cv_internal.validate_shared_artwork_review();";
const migration=readFileSync(join(__dirname,"../../supabase/migrations/20261213190500_add_bulk_image_approval_jobs.sql"),"utf8");
(async()=>{
const db=new PGlite();
await db.exec(fixture);
await db.exec(productionTriggerFixture);
await db.exec(migration.replace("create extension if not exists pg_cron;", "-- scheduler stub"));
const user='00000000-0000-0000-0000-000000000001', id='10000000-0000-0000-0000-000000000001', id2='20000000-0000-0000-0000-000000000002';
const data=(i)=>({provider_id:'pk_'+String(i).padStart(48,'0'),candidate_path:'cards/en/'+i+'.jpg'});
const items=Array.from({length:30},(_,i)=>data(i+1));
const asAdmin=async()=>db.exec("set role authenticated; set request.jwt.claim.sub='"+user+"'; set request.jwt.claim.email='jhill2487@gmail.com'");
const status=async request=> (await db.query('select public.cv_bulk_image_approval_status($1::uuid) job', [request])).rows[0].job;
const submit=async(request,rows)=> (await db.query('select public.cv_submit_bulk_image_approval($1::uuid,$2::jsonb) job',[request,JSON.stringify(rows)])).rows[0].job;
await db.exec("set role anon"); await assert.rejects(status(id),/permission denied/);
await db.exec("reset role; set role authenticated; set request.jwt.claim.email='bad@example.test'"); await assert.rejects(submit(id,items),/administrator required/);
await asAdmin(); assert.equal(await status(null),null); assert.equal((await submit(id,items)).status,'queued');
assert.equal((await status(null)).request_id,id);
assert.equal((await submit(id,items.slice().reverse())).total,30);
await assert.rejects(submit(id,[items[0]]),/different selection/);
await assert.rejects(submit(id2,[items[0]]),/already.*in progress/);
await assert.rejects(db.query('select cv_internal.process_image_approval_job()'),/permission denied/);
await db.exec('reset role; reset request.jwt.claim.sub; reset request.jwt.claim.email');
const worker=(await db.query('select command from cron.mock_schedule')).rows[0].command;
assert.equal((await db.query(worker)).rows[0].process_image_approval_job,30);
const before=(await db.query("select reviewed_at from public.cv_admin_image_reviews where provider_id=$1",[data(1).provider_id])).rows[0].reviewed_at;
assert.equal((await db.query(worker)).rows[0].process_image_approval_job,0);
await asAdmin();
const first=await status(null);assert.equal(first.status,'completed');assert.equal(first.approved,30);assert.equal(first.failed,0);assert.equal(first.skipped,0);
assert.equal((await submit(id,items)).approved,30);
await db.exec('reset role');
assert.deepEqual((await db.query("select reviewed_at from public.cv_admin_image_reviews where provider_id=$1",[data(1).provider_id])).rows[0].reviewed_at,before);
await asAdmin(); const subset=Array.from({length:7},(_,i)=>data(i+31));
await submit(id2,subset);
await db.exec('reset role');
await db.query("update public.cv_admin_image_reviews set candidate_path='changed.jpg' where provider_id=$1",[data(31).provider_id]);
await db.query("update public.cv_admin_image_reviews set review_status='deferred' where provider_id=$1",[data(32).provider_id]);
await db.query("update public.cv_admin_pokewallet_catalog set image_status='matched', image_path='archive/cards/en/33.jpg' where provider_id=$1",[data(30).provider_id]);
await db.query("update public.cv_admin_pokewallet_catalog set image_status='matched', image_path='linked.jpg' where provider_id=$1",[data(34).provider_id]);
await db.query("update public.cv_admin_image_reviews set review_status='rejected' where provider_id=$1",[data(35).provider_id]);
assert.equal((await db.query(worker)).rows[0].process_image_approval_job,7);
await asAdmin(); const second=await status(id2);
assert.equal(second.approved,1);assert.equal(second.skipped,6);assert.equal(second.failed,0);
assert.match(second.items.find(i=>i.provider_id===data(33).provider_id).reason,/already belongs/);
console.log('PASS: real PostgreSQL 17.5 image-sync and shared-art triggers; separate no-browser worker approves 30/30; retries idempotent; six unsafe inputs skipped; unauthenticated and non-admin denied. Cron schedule stub: database worker tested, real cron not.');await db.close();
})().catch(e=>{console.error(e);process.exitCode=1});
