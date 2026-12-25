from datetime import date

from prop_hunter_nba_usage_features import (
    MIRROR_SOURCE, attach_nba_usage_form, enrich_nba_usage, load_nba_usage_form,
    nba_usage_card_label, unique_nba_player_ids,
)

row={"nba_player_id":123,"l5_observed":5,"usage_l5":28.3,
     "l10_observed":9,"usage_l10":29.0,
     "l15_observed":15,"usage_l15":26.1}
d={123:row}
assert attach_nba_usage_form({"points_avg":24},123,d)=={
    "points_avg":24,"nba_usage_l5":28.3,
    "nba_usage_l5_source":"nba_official_boxscore_usage_v3",
    "nba_usage_l15":26.1,
    "nba_usage_l15_source":"nba_official_boxscore_usage_v3"}
assert attach_nba_usage_form({"points_avg":24},None,d)=={"points_avg":24}
assert attach_nba_usage_form({},456,d)=={}
assert "nba_usage_l5" not in attach_nba_usage_form({},123,{123:{**row,"usage_l5":float("nan")}})
class Response:
    def __init__(self, data): self.data=data
class Query:
    def __init__(self, rows): self.rows=rows;self.lower=0;self.limit_n=1000
    def select(self,*args):return self
    def gt(self,k,v):self.lower=v;return self
    def order(self,*args):return self
    def limit(self,n):self.limit_n=n;return self
    def execute(self):return Response([r for r in self.rows if r["nba_player_id"]>self.lower][:self.limit_n])
class Client:
    def table(self,name):
        assert name=="prop_hunter_nba_usage_form"
        return Query([{"nba_player_id":123},{"nba_player_id":456}])
assert len(load_nba_usage_form(Client(),page_size=1))==2
mirror = {123: {**row, "latest_game_date": "2026-12-08", "l10_observed": 10}}
enriched = enrich_nba_usage({}, 123, d, mirror, today=date(2026, 12, 10))
assert enriched["nba_usage_l5"] == 28.3
assert enriched["nba_usage_l10_source"] == MIRROR_SOURCE
assert nba_usage_card_label(enriched) == "USG%  L5 28.3% · L10 29.0% · L15 26.1%"
assert enrich_nba_usage({}, 123, {}, mirror, today=date(2026, 12, 8)) == {}
assert enrich_nba_usage({}, 123, {}, mirror, today=date(2027, 1, 1)) == {}
assert not nba_usage_card_label({"nba_usage_l5": 25})
assert unique_nba_player_ids([
    {"full_name": "Nikola Jokić", "id": 1},
    {"full_name": "Nikola Jokic\u0301", "id": 1},
    {"full_name": "Shared Name", "id": 2},
    {"full_name": "  shared name ", "id": 3},
]) == {"nikola jokić": 1}
print("NBA USAGE CANONICAL FEATURE BRIDGE PASSED")

# Actual live entrypoint, not just a helper: stale source-wide mirror is never
# attached even if the target has a complete recent (14-day) player window.
from types import SimpleNamespace
from unittest.mock import patch
from prop_hunter_nba_live_context import attach_verified_nba_context
from prop_hunter_nba_usage_features import current_mirror_usage, OFFICIAL_SOURCE

today = date(2026, 12, 25)
old = {123: {**row, "latest_game_date": "2026-12-20", "l10_observed": 10}}
assert current_mirror_usage(old, today=today) == {}
fake = {**old, 456: {**row, "nba_player_id": 456, "latest_game_date": "2027-01-01"}}
assert current_mirror_usage(fake, today=today) == {}
fake = {**old, 456: {**row, "nba_player_id": 123, "latest_game_date": "2026-12-23"}}
assert current_mirror_usage(fake, today=today) == {}
fake = {**old, 456: {"nba_player_id": 456, "latest_game_date": "2026-12-23",
                    "l5_observed": 5, "usage_l5": False}}
assert current_mirror_usage(fake, today=today) == {}
fresh = {**old, 456: {**row, "nba_player_id": 456, "latest_game_date": "2026-12-21"}}
assert current_mirror_usage(fresh, today=today)[123]["usage_l15"] == 26.1
def live(features, official, mirror):
    p = SimpleNamespace(sport="NBA", player="Not A Known NBA Player", features=features)
    with patch("prop_hunter_nba_live_context.load_nba_usage_form",
               side_effect=[official, mirror]) as loader:
        attach_verified_nba_context([p], cache_path="/nonexistent-usage-proof-test.json",
                                    sb_client=object(), now=today)
        assert loader.call_count == 2
    return p.features
old_fields = {"official_nba_player_id": 123, "nba_usage_l5": 20,
              "nba_usage_l5_source": MIRROR_SOURCE, "points_avg": 24}
assert live(old_fields, {}, old) == {"official_nba_player_id": 123, "points_avg": 24}
assert live({"official_nba_player_id":123}, d, old)["nba_usage_l5_source"] == OFFICIAL_SOURCE
official_existing = {"official_nba_player_id":123, "nba_usage_l5": 27.7,
                     "nba_usage_l5_source": OFFICIAL_SOURCE}
assert live(official_existing, {}, old)["nba_usage_l5"] == 27.7
valid = live(official_existing, {}, fresh)
assert valid["nba_usage_l5"] == 27.7
assert valid["nba_usage_l15_source"] == MIRROR_SOURCE
assert live({"nba_usage_l5": 20, "nba_usage_l5_source": MIRROR_SOURCE}, {}, old) == {}
print("NBA USAGE LIVE SOURCE FRESHNESS PASSED")
