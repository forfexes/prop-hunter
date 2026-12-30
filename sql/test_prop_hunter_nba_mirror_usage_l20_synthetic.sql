-- Read-only synthetic facts: malformed/duplicate data before DB constraints.
DO $regression$
DECLARE observed record;
BEGIN
 SELECT * INTO observed FROM (WITH fixture AS (
 SELECT p::bigint nba_player_id,
 CASE WHEN p=5 AND i=20 THEN '002'||lpad('19',7,'0') ELSE '002'||lpad(i::text,7,'0') END AS nba_game_id,
 CASE WHEN p=4 AND i=20 THEN date '2026-12-30'-19 ELSE date '2026-12-30'-i END AS game_date,
 CASE WHEN p=3 AND i=20 THEN 101::float8 WHEN p=6 AND i=20 THEN 'NaN'::float8 ELSE 20::float8+i/100.0 END AS usage_pct,
 CASE WHEN p=7 AND i=20 THEN 'invalid_source' ELSE 'billmill_nba_playergamelogs_advanced' END AS source
 FROM generate_series(1,7) p CROSS JOIN generate_series(1,20) i
 WHERE p<>2 OR i<=19
 UNION ALL SELECT 1,'0029999999',date '2026-12-30',99,'billmill_nba_playergamelogs_advanced'
 UNION ALL SELECT 1,'0029999998',date '2026-12-30'-46,99,'billmill_nba_playergamelogs_advanced'
), old_form AS (with ranked as (
  select nba_player_id, game_date, usage_pct,
         row_number() over (partition by nba_player_id
                            order by game_date desc, nba_game_id desc) as rn
  from fixture
  where game_date >= date '2026-12-30' - 45
    and game_date < date '2026-12-30'
)
select nba_player_id, max(game_date) as latest_game_date,
       count(*) filter (where rn <= 5) as l5_observed,
       round(avg(usage_pct) filter (where rn <= 5)::numeric, 4) as usage_l5,
       count(*) filter (where rn <= 10) as l10_observed,
       round(avg(usage_pct) filter (where rn <= 10)::numeric, 4) as usage_l10,
       count(*) filter (where rn <= 15) as l15_observed,
       round(avg(usage_pct) filter (where rn <= 15)::numeric, 4) as usage_l15
from ranked where rn <= 15 group by nba_player_id), candidate AS (with ranked as (
  select nba_player_id, nba_game_id, game_date, usage_pct,
         (source = 'billmill_nba_playergamelogs_advanced' and nba_player_id > 0
          and nba_game_id ~ '^002[0-9]{7}$' and usage_pct between 0 and 100) as valid_l20,
         row_number() over (partition by nba_player_id
                            order by game_date desc, nba_game_id desc) as rn
  from fixture
  where game_date >= date '2026-12-30' - 45
    and game_date < date '2026-12-30'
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
from old_form o join l20 l using (nba_player_id)), compare AS (
 SELECT c.nba_player_id,c.l20_observed,c.usage_l20,
 (o.latest_game_date,o.l5_observed,o.usage_l5,o.l10_observed,o.usage_l10,o.l15_observed,o.usage_l15)
 IS NOT DISTINCT FROM (c.latest_game_date,c.l5_observed,c.usage_l5,c.l10_observed,c.usage_l10,c.l15_observed,c.usage_l15) AS same
 FROM old_form o FULL JOIN candidate c USING(nba_player_id)
)
SELECT count(*) AS cases,count(*) FILTER(WHERE same) AS old_parity,
 count(*) FILTER(WHERE nba_player_id=1 AND l20_observed=20 AND usage_l20 IS NOT NULL) AS complete,
 count(*) FILTER(WHERE nba_player_id BETWEEN 2 AND 7 AND l20_observed=19 AND usage_l20 IS NULL) AS partial_invalid_held
FROM compare) check_rows;
 IF observed.cases<>7 OR observed.old_parity<>7 OR observed.complete<>1 OR observed.partial_invalid_held<>6 THEN
   RAISE EXCEPTION 'Strict L20 synthetic regression failed: %', observed;
 END IF;
END;
$regression$;
