create or replace view public.prop_hunter_nba_mirror_usage_form
with (security_invoker = true) as
with ranked as (
  select nba_player_id, game_date, usage_pct,
         row_number() over (partition by nba_player_id
                            order by game_date desc, nba_game_id desc) as rn
  from public.prop_hunter_nba_mirror_usage
  where game_date >= (now() at time zone 'UTC')::date - 45
    and game_date < (now() at time zone 'UTC')::date
)
select nba_player_id, max(game_date) as latest_game_date,
       count(*) filter (where rn <= 5) as l5_observed,
       round(avg(usage_pct) filter (where rn <= 5)::numeric, 4) as usage_l5,
       count(*) filter (where rn <= 10) as l10_observed,
       round(avg(usage_pct) filter (where rn <= 10)::numeric, 4) as usage_l10,
       count(*) filter (where rn <= 15) as l15_observed,
       round(avg(usage_pct) filter (where rn <= 15)::numeric, 4) as usage_l15,
       count(*) filter (where rn <= 20) as l20_observed,
       case when count(*) filter (where rn <= 20) = 20
            then round(avg(usage_pct) filter (where rn <= 20)::numeric, 4)
       end as usage_l20
from ranked where rn <= 20 group by nba_player_id;

revoke all on public.prop_hunter_nba_mirror_usage_form from public, anon, authenticated, service_role;
grant select on public.prop_hunter_nba_mirror_usage_form to service_role;
