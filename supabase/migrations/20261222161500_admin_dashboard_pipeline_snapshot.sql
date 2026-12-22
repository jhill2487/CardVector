-- Admin-only live CardVector catalog and image pipeline summary.
CREATE OR REPLACE FUNCTION public.cv_admin_dashboard_pipeline_snapshot()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare result jsonb;
begin
  if not exists (
    select 1 from auth.users u
     where u.id = auth.uid()
       and lower(u.email) = 'jhill2487@gmail.com'
       and u.email_confirmed_at is not null
  ) then
    raise exception 'Administrator access required' using errcode = '42501';
  end if;

  with catalog as (
    select count(*)::integer total,
           count(*) filter(where image_status = 'matched')::integer approved,
           count(*) filter(where image_status = 'pending')::integer pending,
           count(*) filter(where image_status = 'missing')::integer missing,
           count(*) filter(where image_status = 'needs_review')::integer needs_review
    from public.cv_admin_pokewallet_catalog
  ),
  reviews as (
    select count(*) filter(where review_status = 'pending_review' and candidate_path is not null)::integer ready,
           count(*) filter(where review_status = 'deferred')::integer deferred,
           count(*) filter(where review_status = 'rejected')::integer rejected
    from public.cv_admin_image_reviews
  ),
  languages as (
    select count(*) filter(where language = 'eng')::integer english_sets,
           count(*) filter(where language = 'jap')::integer japanese_sets,
           count(*)::integer total_sets
    from public.cv_admin_set_languages
  ),
  queue as (
    select coalesce(jsonb_agg(jsonb_build_object(
        'set_id',set_id,'set_name',set_name,'pending_count',pending_count)
        order by pending_count desc, set_name), '[]'::jsonb) items
    from (
      select c.set_id, max(c.set_name) set_name, count(*)::integer pending_count
      from public.cv_admin_image_reviews r
      join public.cv_admin_pokewallet_catalog c on c.provider_id=r.provider_id
      where r.review_status='pending_review' and r.candidate_path is not null
      group by c.set_id order by pending_count desc limit 8
    ) q
  ),
  budget as (
    select to_jsonb(b) val
    from (
      select usage_day, image_requests, metadata_requests, image_cap, updated_at
      from public.cv_admin_pokewallet_api_budget
      order by usage_day desc limit 1
    ) b
  ),
  checkpoint as (
    select to_jsonb(j) val
    from (
      select job_key,status,sets_total,sets_complete,updated_at
      from public.cv_admin_job_progress
      where job_key='pokewallet-kaggle'
      limit 1
    ) j
  )
  select jsonb_build_object(
    'checked_at', now(),
    'catalog', (select to_jsonb(catalog) from catalog),
    'reviews', (select to_jsonb(reviews) from reviews),
    'languages', (select to_jsonb(languages) from languages),
    'review_queue', (select items from queue),
    'latest_quota_record', (select val from budget),
    'metadata_checkpoint', (select val from checkpoint)
  ) into result;
  return result;
end;
$function$

revoke all on function public.cv_admin_dashboard_pipeline_snapshot() from public, anon;
grant execute on function public.cv_admin_dashboard_pipeline_snapshot() to authenticated;
comment on function public.cv_admin_dashboard_pipeline_snapshot() is 'Admin-only live catalog, review queue, and importer activity summary.';
