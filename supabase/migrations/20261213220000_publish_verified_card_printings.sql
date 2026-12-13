-- Publish card facts independently of artwork. Private object keys and scan
-- hashes never enter this projection or the existing anonymous RPCs.
alter table cv_internal.cardcorpus_catalog_sets add column native_name text;
update cv_internal.cardcorpus_catalog_sets set native_name = 'ハドウシーカー'
where source_set_id = 'japanese/aura-seeker';

create view cv_internal.public_catalog_printings as
select c.provider_id, c.set_id, c.set_name, c.card_name, c.card_name as native_name,
       null::text as native_set_name, null::text as printed_code,
       c.card_number, c.variants,
       case when c.image_status='matched' and r.review_status='approved'
         and r.candidate_path=c.image_path then c.image_path end as image_path,
       m.rarity,m.tcgplayer_url,m.tcgplayer_prices,m.fetched_at as price_fetched_at
from public.cv_admin_pokewallet_catalog c
join public.cv_admin_set_languages l on l.set_id=c.set_id and l.language in ('eng','jap')
left join public.cv_admin_image_reviews r on r.provider_id=c.provider_id
left join public.cv_admin_pokewallet_market m on m.provider_id=c.provider_id
where lower(c.set_name) not like '%energies%' or
     (c.image_status='matched' and r.review_status='approved' and r.candidate_path=c.image_path)
union all
select 'cc:' || p.source_set_id || '/' || p.source_card_id || '/' || p.source_variant_id,
       'cc:' || s.source_set_id,s.set_name,p.name_english,p.name_japanese,
       s.native_name,s.printed_code,p.collector_number,jsonb_build_array(p.finish),
       null::text,null::text,null::text,null::jsonb,null::timestamptz
from cv_internal.cardcorpus_catalog_printings p
join cv_internal.cardcorpus_catalog_sets s using (source_set_id,printed_code)
-- The verified-printings table only accepts links with independent evidence.
where length('cc:' || p.source_set_id || '/' || p.source_card_id || '/' || p.source_variant_id) <= 100;
revoke all on cv_internal.public_catalog_printings from public, anon, authenticated;

create or replace function public.cv_public_catalog_search(
 p_query text default '', p_mode text default 'name', p_set_id text default null,
 p_limit integer default 1000
) returns table(provider_id text,set_id text,set_name text,card_name text,card_number text,
 variants jsonb,image_path text,rarity text,tcgplayer_url text,tcgplayer_prices jsonb,price_fetched_at timestamptz)
language plpgsql stable security definer set search_path to ''
as $func$
declare needle text := lower(trim(coalesce(p_query,'')));
begin
 if p_mode not in ('name','set') or p_limit is null or p_limit<1 or p_limit>1000
   or length(needle)>120 or length(coalesce(p_set_id,''))>100 then
   raise exception 'Invalid card search';
 end if;
 if length(needle)<2 and nullif(p_set_id,'') is null then return; end if;
 return query
 select c.provider_id,c.set_id,c.set_name,c.card_name,c.card_number,c.variants,c.image_path,
        c.rarity,c.tcgplayer_url,c.tcgplayer_prices,c.price_fetched_at
 from cv_internal.public_catalog_printings c
 where (nullif(p_set_id,'') is null or c.set_id=p_set_id)
   and (needle='' or
     (p_mode='name' and (position(needle in lower(c.card_name))>0
                        or position(needle in lower(c.native_name))>0))
     or (p_mode='set' and (position(needle in lower(c.set_name))>0
                         or position(needle in lower(c.native_set_name))>0
                         or needle=c.printed_code)))
 order by c.set_name,c.card_number,c.provider_id limit p_limit;
end
$func$;

create or replace function public.cv_public_catalog_sets()
returns table(set_id text,set_name text,imported_cards bigint,approved_images bigint)
language sql stable security definer set search_path to ''
as $func$
 select c.set_id,max(c.set_name),count(*),count(c.image_path)
 from cv_internal.public_catalog_printings c
 group by c.set_id order by max(c.set_name);
$func$;

-- Preserve original source identity for both existing and newly saved wants.
alter table public.cv_wanted_requests
 drop constraint cv_wanted_requests_source_check,
 add constraint cv_wanted_requests_source_check
 check (source in ('tcgdex','pokewallet','cardcorpus'));
