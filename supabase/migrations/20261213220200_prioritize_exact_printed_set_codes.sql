-- A verified printed set code takes precedence over a partial name match.
create or replace function public.cv_public_catalog_search(
 p_query text default '', p_mode text default 'name', p_set_id text default null,
 p_limit integer default 1000
) returns table(provider_id text,set_id text,set_name text,card_name text,card_number text,
 variants jsonb,image_path text,rarity text,tcgplayer_url text,tcgplayer_prices jsonb,price_fetched_at timestamptz)
language plpgsql stable security definer set search_path to ''
as $func$
declare
 needle text := lower(trim(coalesce(p_query,'')));
 exact_code boolean := false;
begin
 if p_mode not in ('name','set') or p_limit is null or p_limit<1 or p_limit>1000
   or length(needle)>120 or length(coalesce(p_set_id,''))>100 then
   raise exception 'Invalid card search';
 end if;
 if length(needle)<2 and nullif(p_set_id,'') is null then return; end if;
 if p_mode='set' and nullif(p_set_id,'') is null then
   select exists(select 1 from cv_internal.cardcorpus_catalog_sets s where s.printed_code=needle)
    into exact_code;
 end if;
 return query
 select c.provider_id,c.set_id,c.set_name,c.card_name,c.card_number,c.variants,c.image_path,
        c.rarity,c.tcgplayer_url,c.tcgplayer_prices,c.price_fetched_at
 from cv_internal.public_catalog_printings c
 where (nullif(p_set_id,'') is null or c.set_id=p_set_id)
   and (not exact_code or c.printed_code=needle)
   and (needle='' or
     (p_mode='name' and (position(needle in lower(c.card_name))>0
                        or position(needle in lower(c.native_name))>0))
     or (p_mode='set' and (position(needle in lower(c.set_name))>0
                         or position(needle in lower(c.native_set_name))>0
                         or needle=c.printed_code)))
 order by c.set_name,c.card_number,c.provider_id limit p_limit;
end
$func$;

