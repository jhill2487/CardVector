-- Keep batch uploads paused. Permit one separate, atomic image canary.
create table public.cv_admin_pokewallet_image_gate (
  singleton boolean primary key default true check (singleton),
  bulk_enabled boolean not null default false,
  canary_used boolean not null default false
);
alter table public.cv_admin_pokewallet_image_gate enable row level security;
revoke all on public.cv_admin_pokewallet_image_gate from public, anon, authenticated, service_role;
insert into public.cv_admin_pokewallet_image_gate(singleton) values (true);
CREATE OR REPLACE FUNCTION public.cv_reserve_pokewallet_api_request(p_kind text, p_day date, p_image_cap integer DEFAULT 900)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
DECLARE
  row_budget public.cv_admin_pokewallet_api_budget%rowtype;
  hour_bucket timestamptz := date_trunc('hour', now(), 'UTC');
  hour_allowed boolean := false;
  is_allowed boolean := false;
  canary_already_used boolean;
  images_enabled boolean;
  denial_reason text;
BEGIN
  IF p_kind IS NULL OR p_kind NOT IN ('image','image_canary','metadata') OR p_day IS NULL OR p_image_cap NOT IN (900,1000) THEN
    RAISE EXCEPTION 'Invalid API budget reservation';
  END IF;
  INSERT INTO public.cv_admin_pokewallet_api_budget(usage_day,image_cap)
    VALUES (p_day,p_image_cap) ON CONFLICT (usage_day) DO NOTHING;
  IF p_kind IN ('image','image_canary') THEN
    IF p_day <> (now() at time zone 'UTC')::date THEN
      RAISE EXCEPTION 'Image budgets use the current UTC day';
    END IF;
    IF p_kind = 'image_canary' THEN
      SELECT canary_used INTO canary_already_used
      FROM public.cv_admin_pokewallet_image_gate WHERE singleton FOR UPDATE;
      IF coalesce(canary_already_used,true) THEN denial_reason:='image_canary_used'; END IF;
    ELSE
      SELECT bulk_enabled INTO images_enabled FROM public.cv_admin_pokewallet_image_gate WHERE singleton;
      IF NOT coalesce(images_enabled,false) THEN denial_reason:='image_imports_paused'; END IF;
    END IF;
    IF denial_reason IS NOT NULL THEN
      SELECT * INTO row_budget FROM public.cv_admin_pokewallet_api_budget WHERE usage_day=p_day;
      RETURN jsonb_build_object('allowed',false,'images',row_budget.image_requests,
        'metadata',row_budget.metadata_requests,'image_cap',row_budget.image_cap,
        'remaining',1000-row_budget.image_requests-row_budget.metadata_requests,
        'reason',denial_reason);
    END IF;
  END IF;
  INSERT INTO public.cv_admin_pokewallet_hour_budget(usage_hour)
    VALUES (hour_bucket) ON CONFLICT (usage_hour) DO NOTHING;
  UPDATE public.cv_admin_pokewallet_hour_budget
    SET total_requests=total_requests+1,updated_at=now()
    WHERE usage_hour=hour_bucket AND total_requests<100;
  hour_allowed:=found;
  IF hour_allowed THEN
    IF p_kind='metadata' THEN
      UPDATE public.cv_admin_pokewallet_api_budget
        SET metadata_requests=metadata_requests+1,updated_at=now()
        WHERE usage_day=p_day AND image_requests+metadata_requests<1000
      RETURNING * INTO row_budget;
    ELSE
      UPDATE public.cv_admin_pokewallet_api_budget
        SET image_requests=image_requests+1,updated_at=now()
        WHERE usage_day=p_day AND image_requests+metadata_requests<1000 AND image_requests<image_cap
      RETURNING * INTO row_budget;
    END IF;
    is_allowed:=found;
    IF is_allowed AND p_kind='image_canary' THEN
      UPDATE public.cv_admin_pokewallet_image_gate SET canary_used=true WHERE singleton;
    END IF;
    IF NOT is_allowed THEN
      UPDATE public.cv_admin_pokewallet_hour_budget
        SET total_requests=total_requests-1,updated_at=now()
        WHERE usage_hour=hour_bucket;
    END IF;
  END IF;
  IF NOT is_allowed THEN
    SELECT * INTO row_budget FROM public.cv_admin_pokewallet_api_budget WHERE usage_day=p_day;
  END IF;
  RETURN jsonb_build_object('allowed',is_allowed,'images',row_budget.image_requests,
    'metadata',row_budget.metadata_requests,'image_cap',row_budget.image_cap,
    'remaining',1000-row_budget.image_requests-row_budget.metadata_requests,
    'reason',case when is_allowed then null when not hour_allowed then 'hourly_quota'
      when row_budget.image_requests+row_budget.metadata_requests>=1000 then 'daily_quota'
      else 'image_quota' end);
END $function$;
revoke execute on function public.cv_reserve_pokewallet_api_request(text,date,integer) from public,anon,authenticated;
grant execute on function public.cv_reserve_pokewallet_api_request(text,date,integer) to service_role;
