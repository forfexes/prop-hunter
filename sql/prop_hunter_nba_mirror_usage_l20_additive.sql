-- Proposed future schema-only change. Do not apply without reviewed authorization.
-- Existing view grants and canonical NBA ID consumer unchanged; no model promotion.
BEGIN ISOLATION LEVEL REPEATABLE READ;
SET LOCAL statement_timeout='20s';
SET LOCAL lock_timeout='1s';
-- No wait: stop if competing workload holds the relation. View locking can
-- include underlying tables; use only in an observed quiet window.
LOCK TABLE public.prop_hunter_nba_mirror_usage_form IN ACCESS EXCLUSIVE MODE NOWAIT;

DO $guard$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relname='prop_hunter_nba_mirror_usage_form'
      AND c.relkind='v' AND pg_get_userbyid(c.relowner)='postgres'
      AND c.reloptions=ARRAY['security_invoker=true']
      AND c.relacl::text='{postgres=arwdDxtm/postgres,service_role=r/postgres}'
      AND encode(sha256(convert_to(pg_get_viewdef(c.oid,true),'UTF8')),'hex')
          ='cfd51272843bfa755be3426160f237f2c8f3c2de9fa64262717cf1e6702d3b23'
  ) THEN RAISE EXCEPTION 'NBA mirror view definition/security/ACL changed; no changes'; END IF;
END;
$guard$;
CREATE TEMP TABLE nba_mirror_old_parity ON COMMIT DROP AS
 SELECT * FROM public.prop_hunter_nba_mirror_usage_form;
CREATE TEMP TABLE nba_mirror_old_meta ON COMMIT DROP AS
 SELECT c.oid,c.relowner,c.reloptions,c.relacl
 FROM pg_class c WHERE c.oid='public.prop_hunter_nba_mirror_usage_form'::regclass;

create or replace view public.prop_hunter_nba_mirror_usage_form
with (security_invoker = true) as
with ranked as (
  select nba_player_id, nba_game_id, game_date, usage_pct,
         (source = 'billmill_nba_playergamelogs_advanced' and nba_player_id > 0
          and nba_game_id ~ '^002[0-9]{7}$' and usage_pct between 0 and 100) as valid_l20,
         row_number() over (partition by nba_player_id
                            order by game_date desc, nba_game_id desc) as rn
  from public.prop_hunter_nba_mirror_usage
  where game_date >= (now() at time zone 'UTC')::date - 45
    and game_date < (now() at time zone 'UTC')::date
), old_form as (
  select nba_player_id, max(game_date) as latest_game_date,
         count(*) filter (where rn <= 5) as l5_observed,
         round(avg(usage_pct) filter (where rn <= 5)::numeric, 4) as usage_l5,
         count(*) filter (where rn <= 10) as l10_observed,
         round(avg(usage_pct) filter (where rn <= 10)::numeric, 4) as usage_l10,
         count(*) filter (where rn <= 15) as l15_observed,
         round(avg(usage_pct) filter (where rn <= 15)::numeric, 4) as usage_l15
  from ranked where rn <= 15 group by nba_player_id
), l20 as (
  select nba_player_id,
         least(count(distinct nba_game_id) filter (where valid_l20),
               count(distinct game_date) filter (where valid_l20)) as l20_observed,
         case when count(*) = 20 and count(distinct nba_game_id) = 20
                   and count(distinct game_date) = 20
                   and count(*) filter (where valid_l20) = 20
              then round(avg(usage_pct)::numeric, 4) end as usage_l20
  from ranked where rn <= 20 group by nba_player_id
)
select o.nba_player_id, o.latest_game_date, o.l5_observed, o.usage_l5,
       o.l10_observed, o.usage_l10, o.l15_observed, o.usage_l15,
       l.l20_observed, l.usage_l20
from old_form o join l20 l using (nba_player_id);

DO $verify$
DECLARE
  old_count bigint;
  new_count bigint;
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_class c JOIN pg_temp.nba_mirror_old_meta m ON c.oid=m.oid
    WHERE c.oid='public.prop_hunter_nba_mirror_usage_form'::regclass AND c.relowner=m.relowner
      AND c.reloptions IS NOT DISTINCT FROM m.reloptions AND c.relacl IS NOT DISTINCT FROM m.relacl
  ) THEN RAISE EXCEPTION 'NBA mirror view identity/security/ACL changed; rollback'; END IF;
  SELECT count(*) INTO old_count FROM pg_temp.nba_mirror_old_parity;
  SELECT count(*) INTO new_count FROM public.prop_hunter_nba_mirror_usage_form;
  IF old_count<>new_count OR EXISTS (
    (SELECT nba_player_id,latest_game_date,l5_observed,usage_l5,l10_observed,usage_l10,l15_observed,usage_l15 FROM pg_temp.nba_mirror_old_parity)
    EXCEPT ALL
    (SELECT nba_player_id,latest_game_date,l5_observed,usage_l5,l10_observed,usage_l10,l15_observed,usage_l15 FROM public.prop_hunter_nba_mirror_usage_form)
  ) OR EXISTS (
    (SELECT nba_player_id,latest_game_date,l5_observed,usage_l5,l10_observed,usage_l10,l15_observed,usage_l15 FROM public.prop_hunter_nba_mirror_usage_form)
    EXCEPT ALL
    (SELECT nba_player_id,latest_game_date,l5_observed,usage_l5,l10_observed,usage_l10,l15_observed,usage_l15 FROM pg_temp.nba_mirror_old_parity)
  ) THEN RAISE EXCEPTION 'NBA existing L5/L10/L15 projection changed; rollback'; END IF;
  IF EXISTS (
    SELECT 1 FROM public.prop_hunter_nba_mirror_usage_form
    WHERE l20_observed IS NULL OR l20_observed NOT BETWEEN 0 AND 20
       OR (l20_observed<20 AND usage_l20 IS NOT NULL)
       OR (l20_observed=20 AND (usage_l20 IS NULL OR usage_l20 NOT BETWEEN 0 AND 100))
  ) THEN RAISE EXCEPTION 'Invalid NBA L20 projection; rollback'; END IF;
END;
$verify$;
COMMIT;
