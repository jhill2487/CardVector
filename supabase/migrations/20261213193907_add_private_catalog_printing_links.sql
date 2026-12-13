-- Private, source-attributed printing data for the existing admin catalog
-- preview. Public catalog, importer, shared artwork and wants are unchanged.
create table cv_internal.cardcorpus_catalog_sets (
  source_set_id text primary key
    check (source_set_id ~ '^japanese/[a-z0-9]+(-[a-z0-9]+)*$'),
  set_name text not null check (length(set_name) between 1 and 200),
  printed_code text not null check (printed_code ~ '^[a-z0-9][a-z0-9-]{0,31}$'),
  release_date date not null,
  metadata_source text not null
    check (metadata_source = 'https://pokemon.cardcorpus.com/v1/sets/' || source_set_id || '.json'),
  unique (source_set_id, printed_code)
);

create table cv_internal.cardcorpus_catalog_printings (
  source_set_id text not null,
  printed_code text not null,
  source_card_id text not null check (source_card_id ~ '^[a-zA-Z0-9_-]{1,64}$'),
  source_variant_id text not null check (source_variant_id ~ '^[a-zA-Z0-9_-]{1,64}$'),
  collector_number text not null check (collector_number ~ '^[A-Z0-9]{1,12}(/[A-Z0-9]{1,12})?$'),
  name_english text not null check (length(name_english) between 1 and 200),
  name_japanese text not null check (length(name_japanese) between 1 and 200),
  finish text not null check (finish ~ '^[a-z0-9_-]{1,50}$'),
  private_r2_key text not null unique check (
    private_r2_key ~ '^cards/ja/[a-z0-9-]+/[a-z0-9-]+[.]avif$'
    and split_part(private_r2_key, '/', 3) = printed_code
  ),
  image_sha256 text not null check (image_sha256 ~ '^[a-f0-9]{64}$'),
  verification_method text not null check (verification_method in ('independent_pixels','independent_visual')),
  verified_at timestamptz not null default now(),
  primary key (source_set_id, source_card_id, source_variant_id),
  foreign key (source_set_id, printed_code)
    references cv_internal.cardcorpus_catalog_sets (source_set_id, printed_code)
);

alter table cv_internal.cardcorpus_catalog_sets enable row level security;
alter table cv_internal.cardcorpus_catalog_printings enable row level security;
revoke all on cv_internal.cardcorpus_catalog_sets, cv_internal.cardcorpus_catalog_printings
  from public, anon, authenticated, service_role;
grant select on cv_internal.cardcorpus_catalog_sets, cv_internal.cardcorpus_catalog_printings
  to authenticated, service_role;

-- Match the existing private CardVector catalog administrator policy.
-- No clients can write catalogue records. No USAGE on cv_internal is granted.
create policy cardcorpus_catalog_sets_admin_read on cv_internal.cardcorpus_catalog_sets
  for select to authenticated using (
    (select auth.uid()) is not null
    and lower((select auth.jwt()->>'email')) = 'jhill2487@gmail.com'
  );
create policy cardcorpus_catalog_printings_admin_read on cv_internal.cardcorpus_catalog_printings
  for select to authenticated using (
    (select auth.uid()) is not null
    and lower((select auth.jwt()->>'email')) = 'jhill2487@gmail.com'
  );

create view public.cv_admin_catalog_preview with (security_invoker = true) as
  select 'pokewallet'::text as source, c.provider_id, c.set_id, c.set_name,
    l.language, c.card_name, c.card_name as card_name_native, c.card_number,
    c.variants, c.image_status, c.image_path, null::text as private_r2_key
  from public.cv_admin_pokewallet_catalog c
  left join public.cv_admin_set_languages l using (set_id)
  union all
  select 'cardcorpus', 'cc:' || p.source_set_id || '/' || p.source_card_id || '/' || p.source_variant_id,
    'cc:' || s.source_set_id, s.set_name, 'jap', p.name_english, p.name_japanese,
    p.collector_number, jsonb_build_array(p.finish), 'private_linked',
    null::text, p.private_r2_key
  from cv_internal.cardcorpus_catalog_printings p
  join cv_internal.cardcorpus_catalog_sets s using (source_set_id, printed_code);

revoke all on public.cv_admin_catalog_preview from public, anon, authenticated, service_role;
grant select on public.cv_admin_catalog_preview to authenticated, service_role;
