-- Provider windows can disagree with local reservations. Record a verified
-- balance only for the most recent reservation in both local UTC buckets.
ALTER TABLE public.cv_admin_pokewallet_image_gate
  ADD COLUMN provider_blocked_until timestamptz;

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
  blocked_until timestamptz;
  hour_used integer;
  denial_reason text;
BEGIN
  PERFORM pg_catalog.pg_advisory_xact_lock(824602795091::bigint);
  IF p_kind IS NULL OR p_kind NOT IN ('image','image_only','image_canary','metadata') OR p_day IS NULL OR p_image_cap NOT IN (900,1000) THEN
    RAISE EXCEPTION 'Invalid API budget reservation';
  END IF;
  INSERT INTO public.cv_admin_pokewallet_api_budget(usage_day,image_cap)
    VALUES (p_day,p_image_cap) ON CONFLICT (usage_day) DO NOTHING;
  SELECT bulk_enabled, provider_blocked_until INTO images_enabled,blocked_until
    FROM public.cv_admin_pokewallet_image_gate WHERE singleton;
  IF blocked_until > now() THEN
    RETURN jsonb_build_object('allowed',false,'reason','provider_backoff','retry_at',blocked_until);
  END IF;
  IF p_kind='metadata' AND coalesce(images_enabled,false) THEN
    SELECT * INTO row_budget FROM public.cv_admin_pokewallet_api_budget WHERE usage_day=p_day;
    RETURN jsonb_build_object('allowed',false,'images',row_budget.image_requests,
      'metadata',row_budget.metadata_requests,'image_cap',row_budget.image_cap,
      'remaining',1000-row_budget.image_requests-row_budget.metadata_requests,'reason','image_only_mode');
  END IF;
  IF p_kind IN ('image','image_only','image_canary') THEN
    IF p_day <> (now() at time zone 'UTC')::date THEN
      RAISE EXCEPTION 'Image budgets use the current UTC day';
    END IF;
    IF p_kind = 'image_canary' THEN
      SELECT canary_used INTO canary_already_used
      FROM public.cv_admin_pokewallet_image_gate WHERE singleton FOR UPDATE;
      IF coalesce(canary_already_used,true) THEN denial_reason:='image_canary_used'; END IF;
    ELSE
      IF p_kind <> 'image_only' OR NOT coalesce(images_enabled,false) THEN
        denial_reason:='image_imports_paused';
      END IF;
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
    WHERE usage_hour=hour_bucket AND total_requests<100
    RETURNING total_requests INTO hour_used;
  hour_allowed:=found;
  IF hour_allowed THEN
    IF p_kind='metadata' THEN
      UPDATE public.cv_admin_pokewallet_api_budget
        SET metadata_requests=metadata_requests+1,updated_at=now()
        WHERE usage_day=p_day AND image_requests+metadata_requests<1000
      RETURNING * INTO row_budget;
    ELSE
      UPDATE public.cv_admin_pokewallet_api_budget
        SET image_requests=image_requests+1,image_cap=case when p_kind='image_only' then 1000 else image_cap end,updated_at=now()
        WHERE usage_day=p_day AND image_requests+metadata_requests<1000 AND image_requests<case when p_kind='image_only' then 1000 else image_cap end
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
    'hour_remaining',case when is_allowed then 100-hour_used else null end,
    'reserved_at',case when is_allowed then row_budget.updated_at else null end,
    'reason',case when is_allowed then null when not hour_allowed then 'hourly_quota'
      when row_budget.image_requests+row_budget.metadata_requests>=1000 then 'daily_quota'
      else 'image_quota' end);
END $function$;



CREATE FUNCTION public.cv_report_pokewallet_quota(
  p_reserved_at timestamptz, p_day_remaining integer, p_hour_remaining integer,
  p_retry_at timestamptz DEFAULT NULL)
RETURNS jsonb
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO ''
AS $function$
DECLARE
  hour_bucket timestamptz := date_trunc('hour',now(),'UTC');
  day_bucket date := (now() at time zone 'UTC')::date;
  hour_row public.cv_admin_pokewallet_hour_budget%rowtype;
  day_row public.cv_admin_pokewallet_api_budget%rowtype;
BEGIN
  PERFORM pg_catalog.pg_advisory_xact_lock(824602795091::bigint);
  IF p_retry_at IS NOT NULL THEN
    -- A 429 is authoritative even if another reservation occurred in flight.
    IF p_retry_at <= now() OR p_retry_at > now() + interval '7 days' THEN
      RAISE EXCEPTION 'Invalid PokéWallet backoff';
    END IF;
    UPDATE public.cv_admin_pokewallet_image_gate
      SET provider_blocked_until=greatest(provider_blocked_until,p_retry_at)
      WHERE singleton;
    RETURN jsonb_build_object('applied',true,'reason','provider_backoff');
  END IF;
  IF p_reserved_at IS NULL OR p_reserved_at < now() - interval '90 seconds'
    OR p_reserved_at > now() OR p_reserved_at < hour_bucket
    OR p_day_remaining IS NULL OR p_day_remaining NOT BETWEEN 0 AND 1000
    OR p_hour_remaining IS NULL OR p_hour_remaining NOT BETWEEN 0 AND 100 THEN
    RETURN jsonb_build_object('applied',false,'reason','unverified_observation');
  END IF;
  -- Same lock order as the reservation RPC. No stale response can erase a
  -- competing reservation. Check the current mode after obtaining both locks.
  SELECT * INTO hour_row FROM public.cv_admin_pokewallet_hour_budget
    WHERE usage_hour=hour_bucket FOR UPDATE;
  SELECT * INTO day_row FROM public.cv_admin_pokewallet_api_budget
    WHERE usage_day=day_bucket FOR UPDATE;
  IF hour_row.updated_at IS DISTINCT FROM p_reserved_at
    OR day_row.updated_at IS DISTINCT FROM p_reserved_at
    OR NOT EXISTS (SELECT 1 FROM public.cv_admin_pokewallet_image_gate
          WHERE singleton AND bulk_enabled AND coalesce(provider_blocked_until <= now(),true))
    OR 1000-p_day_remaining < day_row.metadata_requests
    OR 1000-p_day_remaining < 100-p_hour_remaining THEN
    RETURN jsonb_build_object('applied',false,'reason','reservation_changed_or_inconsistent');
  END IF;
  UPDATE public.cv_admin_pokewallet_hour_budget
    SET total_requests=100-p_hour_remaining,updated_at=clock_timestamp()
    WHERE usage_hour=hour_bucket;
  UPDATE public.cv_admin_pokewallet_api_budget
    SET image_requests=1000-p_day_remaining-metadata_requests,updated_at=clock_timestamp()
    WHERE usage_day=day_bucket;
  RETURN jsonb_build_object('applied',true,'reason','provider_balance');
END $function$;

REVOKE ALL ON FUNCTION public.cv_report_pokewallet_quota(timestamptz,integer,integer,timestamptz)
  FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.cv_report_pokewallet_quota(timestamptz,integer,integer,timestamptz)
  TO service_role;
