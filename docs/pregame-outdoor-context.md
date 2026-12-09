# Pregame MLB / NFL context

The normal tips entrypoint attaches **evidence only** to `features.pregame_outdoor_context` after gathering candidate rows and before selection. It does not change prices, fair probabilities, prompts, quality gates or Telegram behavior. The legacy fixed-hour MLB weather and team-keyed park/pitcher labels are no longer used. The active run logs aggregate verified candidate, starter, roof and wind counts, not player names. A fit on time-split historical data is required before these fields can affect scoring.

* MLB home runs: reuse the schedule request from MLB lineup gathering to preserve official game, venue and team IDs and the opposing probable starter. The player must match one exact same-game lineup identity. If keyless or stored odds bypass the legacy collector, reuse that same MLB source once for the actual HR candidate fixtures, checking at most six exact boxscores; do not repeat a schedule request already attempted in the same tips run. A probable pitcher is not called confirmed. The stadium is the venue attached to the fixture, not the home franchise's usual park.
* NFL passing/kicking: attach wind only for recognized passing and kicking markets. A warm/fast wind never implies an automatic Home Run or passing boost.
* For either sport, wind is accepted only at a verified outdoor venue or with an expressly open roof for that fixture. No wind for unknown or closed roofs. Valid time must be within 30 minutes of kickoff; all provenance timestamps are pregame, at most six hours stale. Direction is the meteorological **FROM** bearing, not field-relative. A separately verified field axis is needed before calling any wind in/out.

## Optional verified observation feed

`PH_OUTDOOR_CONTEXT_FILE` accepts an owner-provisioned, rights-cleared local JSON file. The workflow does not provision it, call a new provider or make paid requests. Without the file, available same-run MLB fixture/starter evidence still attaches; weather/roof and NFL context remain unknown. No values come from betting snapshots, inferred roof, a final boxscore, or a weather report retrieved after kickoff.

Schema version 1: a JSON object with `schema_version: 1` and `records` list. Each record includes a `fixture` object: `sport`, namespaced numeric `fixture_key` and `venue_key` (`mlb:` / `espn:`), `home_id` and `away_id` as numeric strings; `home_name`, `away_name` (exact canonical labels), optional `venue_name`, ISO UTC or offset-aware `kickoff` and `observed_at`, and `source` (`mlb_statsapi_schedule` / `espn_nfl_scoreboard`). An optional `roof` or `weather` object repeats the same fixture key, venue key and kickoff, adds its own `source` and pregame `observed_at`, and includes:

* `roof.status`: `open`, `outdoor` or `closed` from verified fixture evidence, not facility type.
* `weather`: `valid_at` (forecast's valid time), numeric `wind_mps`, `wind_from_deg` (can be missing for calm), optional `temp_c`.
* Optional `starters` list: each includes the same match provenance and `team_id`, `player_id`, `status` (`probable`/`confirmed`); `known_lineup` lists uniquely resolved same-fixture `team_id`, `player_id`, `name`.

Feed permissions and provenance are the collector's responsibility; labels alone do not prove authorization. Do not add the non-commercial Open-Meteo free endpoint to a commercial bot. The NWS US public service can be considered for US venues under its published conditions; it does not provide roof status or cover Toronto. No new provider is wired by default.

Offline: `python -B -m unittest prop_hunter_outdoor_context_test prop_hunter_outdoor_runtime_test`.
