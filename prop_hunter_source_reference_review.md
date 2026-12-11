# Prop Hunter source review — NBA usage and MLB plate appearances

These sources are independent of the odds pipeline. This review adds no live feed, workflows, database writes, model inputs, data files or keys.

| Source | Role | Status before use |
|---|---|---|
| [BALLDONTLIE NBA advanced stats](https://nba.balldontlie.io/#get-all-advanced-stats-v2) | Candidate API: per-game measured Usage | GOAT or ALL-ACCESS NBA endpoint access not confirmed. Request full games only (`period=0`). Preserve source fraction scale; `0.22` is 22%, not 0.22%. Estimated usage and season averages are different. Verify participation from separately matched positive minutes. |
| [BALLDONTLIE MLB player stats](https://mlb.balldontlie.io/#get-all-stats) | Candidate API: `plate_appearances` per player/game | MLB ALL-STAR or higher entitlement not confirmed. Match separately to completed fixture, game-side team, and exact player IDs; never replace PA with at-bats or treat live updates as final. |
| [BigDataBall](https://www.bigdataball.com/) | Candidate downloadable feed | Samples indicate NBA game usage and MLB plate appearances. No confirmed license for ingestion into this bot or entitled full-season file; no purchase, enrollment, or sample data stored here. |
| [Retrosheet](https://www.retrosheet.org/downloads/csvdownloads.html) | Licensed MLB historical data; existing import implementation | Continue on already published and verified seasons only, retain requested attribution and do not count any unverified season as covered. See `prop_hunter_retrosheet_import.py`. |
| [NBA Stats glossary](https://www.nba.com/stats/help/glossary) | **Reference only:** official meaning of USG% | Link only; not new API permission or automated ingestion. |
| [Baseball Savant](https://baseballsavant.mlb.com/) | **Reference only:** Statcast and metric context | Already in the source catalog; this link doesn't permit automation or redistribution. |
| [MLB glossary: plate appearance](https://www.mlb.com/glossary/standard-stats/plate-appearance) | **Reference only:** distinguish PA and AB | Link only, never used as a data feed. |

The [BALLDONTLIE terms](https://www.balldontlie.io/terms) describe permitted lawful analytics and modelling, subject to their conditions; a configured key does not prove either endpoint entitlement. Do not activate a provider without existing access and the applicable rights. For live integration: test with authorized representative responses; verify exact external fixture, player and team IDs against the internal completed game; check duplicates/conflicts and last 15 actual windows, never skip an intervening missing game; keep source provenance separate from the existing official-usage ingest. No value overrides another source until an explicit conflict policy is established.

The adjacent offline matcher tests single-row candidate validation on synthetic data only, and returns no candidate until explicitly passed a verified entitlement. It is not an activation or import path.
