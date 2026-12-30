-- Ephemeral PostgreSQL-only regression. No production credentials.
CREATE ROLE anon NOLOGIN;
CREATE ROLE authenticated NOLOGIN;
CREATE ROLE service_role NOLOGIN BYPASSRLS;
\i sql/prop_hunter_nba_mirror_usage.sql
\i sql/prop_hunter_nba_mirror_usage_form.sql
INSERT INTO public.prop_hunter_nba_mirror_usage
(nba_player_id,nba_game_id,game_date,usage_pct,source)
SELECT p, '002'||lpad((p*100+i)::text,7,'0'),
 (now() at time zone 'UTC')::date - CASE WHEN p=3 AND i=20 THEN 19 ELSE i END,
 20::float8 + i/100.0,
 'billmill_nba_playergamelogs_advanced'
FROM generate_series(1,3) p CROSS JOIN generate_series(1,20) i
WHERE p<>2 OR i<20;
INSERT INTO public.prop_hunter_nba_mirror_usage VALUES
 (1,'0029999999',(now() at time zone 'UTC')::date,99,'billmill_nba_playergamelogs_advanced'),
 (1,'0029999998',(now() at time zone 'UTC')::date-46,99,'billmill_nba_playergamelogs_advanced');
\i sql/prop_hunter_nba_mirror_usage_l20_additive.sql

DO $test$
BEGIN
 IF (SELECT count(*) FROM public.prop_hunter_nba_mirror_usage_form) <> 3 THEN
  RAISE EXCEPTION 'unexpected profile count';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM public.prop_hunter_nba_mirror_usage_form
   WHERE nba_player_id=1 AND l5_observed=5 AND l10_observed=10 AND l15_observed=15
     AND l20_observed=20 AND usage_l20=20.1050) THEN RAISE EXCEPTION 'full incorrect'; END IF;
 IF (SELECT count(*) FROM public.prop_hunter_nba_mirror_usage_form
   WHERE nba_player_id IN (2,3) AND l20_observed=19 AND usage_l20 IS NULL)<>2 THEN
  RAISE EXCEPTION 'partial or duplicate date not held';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_class c WHERE c.oid='public.prop_hunter_nba_mirror_usage_form'::regclass
     AND c.reloptions=ARRAY['security_invoker=true']
     AND c.relacl::text='{postgres=arwdDxtm/postgres,service_role=r/postgres}') THEN
  RAISE EXCEPTION 'view ACL changed';
 END IF;
END;
$test$;
SELECT 'strict L20 migration verified' AS result;
