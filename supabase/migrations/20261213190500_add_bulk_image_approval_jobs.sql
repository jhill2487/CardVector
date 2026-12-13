-- Durable, manually confirmed Image Review jobs. The database accepts a
-- request once, then a server-side worker processes it without a browser.
create extension if not exists pg_cron;

create table cv_internal.image_approval_jobs (
  request_id uuid primary key,
  requested_by uuid not null,
  request_items jsonb not null check (jsonb_typeof(request_items) = 'array'),
  result_items jsonb,
  created_at timestamptz not null default now(),
  finished_at timestamptz,
  check ((finished_at is null) = (result_items is null))
);
alter table cv_internal.image_approval_jobs enable row level security;
revoke all on cv_internal.image_approval_jobs from public, anon, authenticated, service_role;
create unique index cv_image_approval_one_open_per_reviewer
  on cv_internal.image_approval_jobs (requested_by) where finished_at is null;
create index cv_image_approval_jobs_reviewer_recent
  on cv_internal.image_approval_jobs (requested_by, created_at desc);
create index cv_image_review_approved_candidate_lookup
  on public.cv_admin_image_reviews (candidate_path) where review_status = 'approved';
create index cv_image_catalog_approved_path_lookup
  on public.cv_admin_pokewallet_catalog (image_path) where image_path is not null;

create or replace function cv_internal.image_approval_job_summary(
  p_job cv_internal.image_approval_jobs
)
returns jsonb
language sql stable
set search_path = ''
as $$
  select jsonb_build_object(
    'request_id', p_job.request_id,
    'status', case when p_job.finished_at is null then 'queued' else 'completed' end,
    'created_at', p_job.created_at,
    'finished_at', p_job.finished_at,
    'total', jsonb_array_length(p_job.request_items),
    'approved', (select count(*) from jsonb_array_elements(p_job.result_items) x where x->>'status' = 'approved'),
    'skipped', (select count(*) from jsonb_array_elements(p_job.result_items) x where x->>'status' = 'skipped'),
    'failed', (select count(*) from jsonb_array_elements(p_job.result_items) x where x->>'status' = 'failed'),
    'items', coalesce(p_job.result_items, p_job.request_items)
  )
$$;

-- Public RPC entry points enforce the existing Image Review administrator
-- policy. No API role has access to the private queue itself or the worker.
create or replace function public.cv_bulk_image_approval_status(p_request_id uuid default null)
returns jsonb
language plpgsql stable security definer
set search_path = ''
as $$
declare
  reviewer uuid := auth.uid();
  job cv_internal.image_approval_jobs;
begin
  if reviewer is null or lower(coalesce(auth.jwt()->>'email','')) <> 'jhill2487@gmail.com' then
    raise exception using errcode = '42501', message = 'Image Review administrator required';
  end if;
  select q.* into job
    from cv_internal.image_approval_jobs q
   where q.requested_by = reviewer and (p_request_id is null or q.request_id = p_request_id)
   order by (q.finished_at is null) desc, q.created_at desc
   limit 1;
  if not found then return null; end if;
  return cv_internal.image_approval_job_summary(job);
end;
$$;

create or replace function public.cv_submit_bulk_image_approval(p_request_id uuid, p_items jsonb)
returns jsonb
language plpgsql security definer
set search_path = ''
as $$
declare
  reviewer uuid := auth.uid();
  job cv_internal.image_approval_jobs;
  items jsonb;
begin
  if reviewer is null or lower(coalesce(auth.jwt()->>'email','')) <> 'jhill2487@gmail.com' then
    raise exception using errcode = '42501', message = 'Image Review administrator required';
  end if;
  if p_request_id is null or jsonb_typeof(p_items) is distinct from 'array' then
    raise exception using errcode = '22023', message = 'A request ID and selected images are required';
  end if;
  if jsonb_array_length(p_items) not between 1 and 100 then
    raise exception using errcode = '22023', message = 'Select between 1 and 100 images';
  end if;
  if exists (
    select 1 from jsonb_array_elements(p_items) x
    where jsonb_typeof(x) <> 'object'
      or coalesce(x->>'provider_id','') !~ '^pk_[0-9a-f]{40,128}$'
      or coalesce(length(x->>'candidate_path'), 0) not between 1 and 500
      or btrim(coalesce(x->>'candidate_path','')) = ''
  ) then
    raise exception using errcode = '22023', message = 'Invalid card identity or candidate path';
  end if;
  if (select count(distinct x->>'provider_id') from jsonb_array_elements(p_items) x)
      <> jsonb_array_length(p_items) then
    raise exception using errcode = '22023', message = 'Only one candidate per card can be selected';
  end if;
  select jsonb_agg(jsonb_build_object(
    'provider_id', x->>'provider_id', 'candidate_path', x->>'candidate_path', 'status', 'queued'
  ) order by x->>'provider_id') into items from jsonb_array_elements(p_items) x;

  insert into cv_internal.image_approval_jobs (request_id, requested_by, request_items)
    values (p_request_id, reviewer, items) on conflict do nothing returning * into job;
  if not found then
    select q.* into job from cv_internal.image_approval_jobs q
     where q.request_id = p_request_id and q.requested_by = reviewer;
    if not found then
      raise exception using errcode = '23505', message = 'There is already an approval batch in progress';
    end if;
    if job.request_items <> items then
      raise exception using errcode = '22023', message = 'This request ID belongs to a different selection';
    end if;
  end if;
  return cv_internal.image_approval_job_summary(job);
end;
$$;

create or replace function cv_internal.process_image_approval_job()
returns integer
language plpgsql security definer
set search_path = ''
as $$
declare
  job cv_internal.image_approval_jobs;
  item jsonb;
  outcomes jsonb := '[]'::jsonb;
  provider text;
  path text;
  plain_path text;
  staged_status text;
  staged_path text;
  card_state text;
  card_path text;
  card_set text;
  target_number text;
  outcome text;
  reason text;
  processed integer := 0;
  reviewer_active boolean;
begin
  select q.* into job from cv_internal.image_approval_jobs q
    where q.finished_at is null
    order by q.created_at
    limit 1
    for update skip locked;
  if not found then return 0; end if;
  select exists (
    select 1 from auth.users u
     where u.id = job.requested_by and lower(u.email) = 'jhill2487@gmail.com'
       and (u.banned_until is null or u.banned_until < now())
  ) into reviewer_active;

  for item in select value from jsonb_array_elements(job.request_items) loop
    provider := item->>'provider_id';
    path := item->>'candidate_path';
    plain_path := regexp_replace(path,'^archive/','');
    outcome := 'skipped';
    reason := 'Card or review is no longer eligible';
    begin
      if not reviewer_active then
        outcome := 'failed';
        reason := 'Reviewer no longer has access';
      else
        -- Lock and recheck the exact staged review before changing it. Lock
        -- order matches a normal approval: review, then catalog.
        select r.review_status, r.candidate_path into staged_status, staged_path
        from public.cv_admin_image_reviews r where r.provider_id = provider for update;

        if found and staged_status = 'pending_review' and staged_path = path then
          select c.set_id, c.card_number, c.image_status, c.image_path
            into card_set, target_number, card_state, card_path
            from public.cv_admin_pokewallet_catalog c where c.provider_id = provider for update;
          if found and target_number is not null and card_path is null
            and card_state is distinct from 'matched' and exists (
              select 1 from public.cv_admin_set_languages l
               where l.set_id = card_set and l.language = 'eng'
            ) then
            -- Keep the existing shared-art guard, and reject a conflicting
            -- claim even when one path includes the legacy archive prefix.
            if exists (
              select 1 from public.cv_admin_pokewallet_catalog c
               where c.image_path in (plain_path, 'archive/' || plain_path)
                 and c.provider_id <> provider
                 and (c.set_id is distinct from card_set or c.card_number is distinct from target_number)
              union all
              select 1 from public.cv_admin_image_reviews r
                join public.cv_admin_pokewallet_catalog c on c.provider_id = r.provider_id
               where r.review_status = 'approved'
                 and r.candidate_path in (plain_path, 'archive/' || plain_path)
                 and r.provider_id <> provider
                 and (c.set_id is distinct from card_set or c.card_number is distinct from target_number)
            ) then
              reason := 'Image already belongs to another card';
            else
              update public.cv_admin_image_reviews r
                 set review_status = 'approved', approval_method = 'manual',
                     reviewed_by = job.requested_by, reviewed_at = clock_timestamp()
               where r.provider_id = provider and r.review_status = 'pending_review'
                 and r.candidate_path = path;
              if not found then
                raise exception 'Image Review row changed';
              end if;
              if not exists (
                select 1 from public.cv_admin_pokewallet_catalog c
                where c.provider_id = provider and c.image_status = 'matched' and c.image_path = path
              ) then
                raise exception 'Catalog image did not synchronize';
              end if;
              outcome := 'approved';
              reason := null;
            end if;
          end if;
        else
          reason := 'Staged image or review decision changed';
        end if;
      end if;
    exception
      -- Transient contention retries the entire still-queued transaction.
      when serialization_failure or deadlock_detected or lock_not_available then raise;
      when others then
        -- The per-card subtransaction rolls back the review and its trigger
        -- together if either fails. Keep the rest of the batch independent.
        outcome := 'failed';
        reason := 'Approval could not be saved or confirmed';
    end;
    processed := processed + 1;
    outcomes := outcomes || jsonb_build_array(item || jsonb_build_object('status', outcome, 'reason', reason));
  end loop;

  update cv_internal.image_approval_jobs
     set result_items = outcomes, finished_at = clock_timestamp()
   where request_id = job.request_id;
  return processed;
end;
$$;

revoke all on function cv_internal.image_approval_job_summary(cv_internal.image_approval_jobs) from public, anon, authenticated, service_role;
revoke all on function cv_internal.process_image_approval_job() from public, anon, authenticated, service_role;
revoke all on function public.cv_submit_bulk_image_approval(uuid, jsonb) from public, anon, authenticated, service_role;
revoke all on function public.cv_bulk_image_approval_status(uuid) from public, anon, authenticated, service_role;
grant execute on function public.cv_submit_bulk_image_approval(uuid, jsonb) to authenticated;
grant execute on function public.cv_bulk_image_approval_status(uuid) to authenticated;

select cron.schedule(
  'cardvector-bulk-image-approvals', '30 seconds',
  'select cv_internal.process_image_approval_job()'
);
