-- Operational state only: no catalog, artwork, or review rows are modified.
create table public.cv_admin_pokewallet_image_misses (
  provider_id text primary key check (provider_id ~ '^pk_[a-fA-F0-9]{40,128}$'),
  http_status smallint not null check (http_status in (404,410)),
  retry_at timestamptz not null
);

alter table public.cv_admin_pokewallet_image_misses enable row level security;
revoke all on table public.cv_admin_pokewallet_image_misses from public, anon, authenticated, service_role;
grant select, insert, update on table public.cv_admin_pokewallet_image_misses to service_role;

comment on table public.cv_admin_pokewallet_image_misses is
  'Service-only retry schedule for exact PokéWallet image IDs returning 404 or 410.';
