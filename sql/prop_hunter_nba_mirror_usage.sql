create table if not exists public.prop_hunter_nba_mirror_usage (
  nba_player_id bigint not null check (nba_player_id > 0),
  nba_game_id text not null check (nba_game_id ~ '^002[0-9]{7}$'),
  game_date date not null,
  usage_pct double precision not null check (usage_pct between 0 and 100),
  source text not null check (source = 'billmill_nba_playergamelogs_advanced'),
  primary key (nba_player_id, nba_game_id)
);

alter table public.prop_hunter_nba_mirror_usage enable row level security;
revoke all on table public.prop_hunter_nba_mirror_usage from public, anon, authenticated, service_role;
grant select, insert, update on table public.prop_hunter_nba_mirror_usage to service_role;
