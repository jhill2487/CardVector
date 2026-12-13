-- CardVector catalogs collectible printings, not redemption code inserts.
-- Preserve the real printing gap by removing exactly the number of verified
-- exclusions from the provider's raw set total on the same transaction.
alter table public.cv_admin_set_languages
    add column ignored_code_card_count integer not null default 0
    check (ignored_code_card_count >= 0);

do $cleanup$
declare
    code_pattern constant text :=
      '^[[:space:]]*((online|digital)[[:space:]]+)?code[[:space:]-]*card([[:space:][:punct:]]|$)';
begin
    lock table public.cv_admin_pokewallet_catalog in share row exclusive mode;
    lock table public.cv_wanted_requests in share mode;
    if (select count(*) from public.cv_admin_pokewallet_catalog c where c.card_name ~* code_pattern) <> 28
       or exists (
          select 1 from public.cv_admin_pokewallet_catalog c
          left join public.cv_admin_set_languages l using (set_id)
          where c.card_name ~* code_pattern
          and (c.image_path is not null or c.image_status = 'matched'
               or l.expected_card_count is null
               or exists (select 1 from public.cv_wanted_requests w where w.card_id=c.provider_id)
               or exists (select 1 from public.cv_admin_image_reviews r where r.provider_id=c.provider_id)
               or exists (select 1 from public.cv_admin_external_image_candidates e where e.provider_id=c.provider_id)
               or exists (select 1 from public.cv_admin_tcgdex_pokewallet_images t where t.provider_id=c.provider_id))
       ) then
        raise exception 'Code-card cleanup preflight changed; no deletion made';
    end if;

    with excluded as (
      select c.set_id, count(*)::integer as n
      from public.cv_admin_pokewallet_catalog c
      where c.card_name ~* code_pattern
      group by c.set_id
    )
    update public.cv_admin_set_languages l
      set ignored_code_card_count=e.n, expected_card_count=l.expected_card_count-e.n
      from excluded e where l.set_id=e.set_id;

    delete from public.cv_admin_pokewallet_image_misses m
      using public.cv_admin_pokewallet_catalog c
      where m.provider_id=c.provider_id and c.card_name ~* code_pattern;
    delete from public.cv_admin_pokewallet_market m
      using public.cv_admin_pokewallet_catalog c
      where m.provider_id=c.provider_id and c.card_name ~* code_pattern;
    delete from public.cv_admin_pokewallet_catalog c where c.card_name ~* code_pattern;
end;
$cleanup$;

alter table public.cv_admin_pokewallet_catalog add constraint cv_admin_no_pokewallet_code_cards
    check (card_name !~* '^[[:space:]]*((online|digital)[[:space:]]+)?code[[:space:]-]*card([[:space:][:punct:]]|$)');
