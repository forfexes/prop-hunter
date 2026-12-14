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

# L20 is optional evidence, not a card-layout or scoring change.
l20_row = {**row, "l10_observed": 10, "latest_game_date": "2026-12-13",
           "l20_observed": 20, "usage_l20": 25.2}
f = enrich_nba_usage({}, 123, {}, {123: l20_row}, today=date(2026, 12, 14))
assert f["nba_usage_l20"] == 25.2
assert f["nba_usage_l20_source"] == MIRROR_SOURCE
assert nba_usage_card_label(f) == "USG%  L5 28.3% · L10 29.0% · L15 26.1%"
for count in (0, 19, None):
    assert "nba_usage_l20" not in attach_nba_usage_form(
        {}, 123, {123: {**l20_row, "l20_observed": count}})
for value in (None, -1, 101, float("nan"), float("inf")):
    assert "nba_usage_l20" not in attach_nba_usage_form(
        {}, 123, {123: {**l20_row, "usage_l20": value}})
for day in (date(2026, 12, 13), date(2026, 12, 28)):
    assert enrich_nba_usage({}, 123, {}, {123: l20_row}, today=day) == {}
assert enrich_nba_usage({}, 999, {}, {123: l20_row}, today=date(2026, 12, 14)) == {}

class ShortPageQuery(Query):
    def execute(self):
        return Response([r for r in self.rows if r["nba_player_id"] > self.lower][:1])

class ShortPageClient:
    def table(self, name):
        assert name == "prop_hunter_nba_mirror_usage_form"
        return ShortPageQuery([{"nba_player_id": i} for i in (123, 456, 789)])

assert set(load_nba_usage_form(ShortPageClient(), page_size=1000, mirror=True)) == {123, 456, 789}
print("NBA USAGE L20 AND SHORT-PAGE REGRESSION PASSED")
