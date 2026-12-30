from collections import defaultdict
from statistics import mean
from datetime import date
from prop_hunter_form_windows import select_form_rows, form_context
from prop_hunter_shared_utils import select_rows, upsert_rows, safe_json_write, log, norm_name, to_float, hash_key, now_iso, supabase_client

OUT="prop_hunter_player_features.json"
FEATURE_WRITE_BATCH=max(100,int(__import__("os").getenv("PH_FEATURE_WRITE_BATCH","500")))
STATS=["points","rebounds","assists","pra","ra","pa","pr","threes_made","double_double","triple_double","hits","doubles","triples","total_bases","home_runs","rbi","runs","stolen_bases","hits_runs_rbis","pitcher_strikeouts","receptions","receiving_yards","receiving_touchdowns","rushing_touchdowns","rushing_yards","passing_yards","passing_touchdowns","touchdowns","anytime_td","two_plus_td","three_plus_td","goals","assists_hockey","hockey_points","shots_on_goal","goalie_saves","blocked_shots","power_play_points"]
LINES={"pra":[24.5,29.5,34.5,39.5,44.5],"ra":[9.5,11.5,13.5,15.5,17.5],"pa":[14.5,19.5,24.5,29.5,34.5],"pr":[14.5,19.5,24.5,29.5,34.5],"points":[14.5,19.5,24.5,29.5],"rebounds":[5.5,7.5,9.5,11.5],"assists":[3.5,5.5,7.5,9.5],"threes_made":[0.5,1.5,2.5,3.5],"hits":[0.5,1.5],"doubles":[0.5],"triples":[0.5],"total_bases":[1.5,2.5,3.5],"home_runs":[0.5],"stolen_bases":[0.5],"hits_runs_rbis":[0.5,1.5,2.5,3.5],"pitcher_strikeouts":[3.5,4.5,5.5,6.5,7.5],"receiving_yards":[24.5,39.5,49.5,59.5,69.5],"rushing_yards":[24.5,39.5,49.5,59.5],"passing_yards":[199.5,224.5,249.5,274.5],"receptions":[2.5,3.5,4.5,5.5],"touchdowns":[0.5,1.5,2.5],"receiving_touchdowns":[0.5,1.5],"rushing_touchdowns":[0.5,1.5],"passing_touchdowns":[0.5,1.5,2.5,3.5],"goals":[0.5],"assists_hockey":[0.5],"hockey_points":[0.5,1.5],"shots_on_goal":[1.5,2.5,3.5,4.5],"goalie_saves":[19.5,24.5,29.5,34.5],"blocked_shots":[0.5,1.5,2.5],"power_play_points":[0.5]}

def _raw_mlb_stat(r,k):
    raw=r.get("raw") if isinstance(r.get("raw"),dict) else {}
    candidates=[raw]
    candidates.extend(v for v in raw.values() if isinstance(v,dict))
    for item in candidates:
        split=item.get("split") if isinstance(item.get("split"),dict) else {}
        stat=split.get("stat") if isinstance(split.get("stat"),dict) else {}
        x=to_float(stat.get(k))
        if x is not None:return x
    return None

def val(r,k):
    if str(r.get('league') or '').upper() == 'WNBA':
        from prop_hunter_basketball_boxscore import wnba_measured_participation
        if not wnba_measured_participation(r):
            return None
    if str(r.get('league') or '').upper() == 'AHL':
        from prop_hunter_form_windows import ahl_measured_value
        return ahl_measured_value(r,k)
    if k in {"receiving_touchdowns","rushing_touchdowns","passing_touchdowns"}:
        from prop_hunter_td_parse import row_value
        return row_value(r,k)
    if k in {"touchdowns","anytime_td","two_plus_td","three_plus_td"}:
        from prop_hunter_td_parse import components, decide
        rec,rush=components(r)
        if k == "touchdowns": return None if rec is None or rush is None else float(rec+rush)
        verdict=decide(rec,rush,k)
        return None if verdict is None else float(verdict)
    if k == "pa":
        a,b=to_float(r.get("points")),to_float(r.get("assists"))
        return None if a is None or b is None else a+b
    if k == "pr":
        a,b=to_float(r.get("points")),to_float(r.get("rebounds"))
        return None if a is None or b is None else a+b
    if k == "hits_runs_rbis":
        xs=[to_float(r.get(x)) for x in ("hits","runs","rbi")]
        return None if any(x is None for x in xs) else sum(xs)
    if k in {"doubles","triples"}:
        direct=to_float(r.get(k))
        return direct if direct is not None else _raw_mlb_stat(r,k)
    x=r.get(k)
    if isinstance(x,bool): return 1.0 if x else 0.0
    return to_float(x)
def avg(rs,k):
    vs=[val(r,k) for r in rs if val(r,k) is not None]
    if rs and str(rs[0].get('league') or '').upper() == 'AHL' and len(vs) != len(rs):return None
    return round(mean(vs),4) if vs else None
def hit(rs,k,line):
    vs=[val(r,k) for r in rs if val(r,k) is not None]
    if rs and str(rs[0].get('league') or '').upper() == 'AHL' and len(vs) != len(rs):return None
    return round(sum(v>line for v in vs)/len(vs),4) if vs else None

# Optional role/volume evidence. Missing fields stay missing; never invent
# minutes, attempts, or usage from a box-score screenshot.
VOLUME_FIELDS = {
    "minutes": ("minutes", "min"),
    "fga": ("fga", "field_goals_attempted"),
    "fta": ("fta", "free_throws_attempted"),
    "three_pa": ("three_pa", "three_point_attempts", "3pa"),
    "usage_pct": ("usage_pct", "usg_pct"),
}

def volume_value(row, field):
    import math
    if str(row.get("league") or "").upper() == "WNBA":
        from prop_hunter_basketball_boxscore import wnba_measured_participation
        if not wnba_measured_participation(row):
            return None
    for key in VOLUME_FIELDS[field]:
        raw = row.get(key)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:
            if field == "usage_pct" and value > 100:
                continue
            return value
    # ESPN stores made-attempted shooting splits inside raw.stat_map.
    # Use the attempt count only when the pair is valid; do not infer USG%.
    raw = row.get("raw")
    stat_map = raw.get("stat_map") if isinstance(raw, dict) else None
    espn_key = {"fga": "FG", "fta": "FT", "three_pa": "3PT"}.get(field)
    if espn_key and isinstance(stat_map, dict):
        pair = stat_map.get(espn_key)
        if isinstance(pair, str) and pair.count("-") == 1:
            made, attempted = pair.split("-")
            if made.isdecimal() and attempted.isdecimal() and int(made) <= int(attempted):
                return float(attempted)
    return None

def volume_profile(rows):
    result = {}
    for n in (5, 10, 15):
        subset = rows[:n]
        values = {}
        for field in VOLUME_FIELDS:
            observed = [volume_value(row, field) for row in subset]
            observed = [v for v in observed if v is not None]
            if observed:
                values[field + "_avg"] = round(mean(observed), 4)
                values[field + "_n"] = len(observed)
        if values:
            result["last_" + str(n)] = values
    return result

def observed_nba_shot_context(items):
    """Optional shot-zone evidence from game logs with canonical NBA player IDs.

    Missing data remains missing. No name joins or synthetic shot maps.
    """
    try:
        from prop_hunter_nba_context_engine import shot_form
        from datetime import datetime, timezone
        ids = set()
        events = []
        for item in items:
            raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
            shots = raw.get("shot_events") or []
            if not isinstance(shots, list) or not shots:
                continue
            player_id = item.get("nba_player_id") or raw.get("nba_player_id")
            if not (str(player_id).isdigit() and int(player_id) > 0):
                return None
            ids.add(int(player_id))
            events.extend(x for x in shots if isinstance(x, dict))
        if len(ids) != 1 or not events:
            return None
        today = datetime.now(timezone.utc).date()
        season_year = today.year if today.month >= 10 else today.year - 1
        season = f"{season_year}-{str(season_year + 1)[-2:]}"
        profile = shot_form(events, nba_player_id=next(iter(ids)),
                            season=season, before_date=today.isoformat())
        return profile if profile["observed_games"] else None
    except (ValueError, TypeError, OverflowError):
        return None


# Scope-specific projection verified against the actual gamelog schema.
# Keep every existing feature input, including original raw evidence, but
# skip unrelated metadata and unused stat columns from the Swiss transfer.
_SWISS_FEATURE_COLUMNS = ",".join(dict.fromkeys((
    "id","sport","league","game_id","game_date","created_at","player_name",
    "normalized_name","source","source_game_id","season","team","opponent","toi",
    "minutes","raw","passing_tds",
    *(stat for stat in STATS if stat != "hits_runs_rbis")
)))


class FeatureRefreshDeferred(RuntimeError):
    """Scoped history could not be read completely; retain existing features."""


def _dated_feature_logs(client, page_size, *, league, columns, label):
    """Use the existing league/game-date index instead of a sparse global ID scan."""
    from prop_hunter_shared_utils import execute_budgeted_read
    table = "prop_hunter_player_gamelogs"
    page_size = max(1, min(250, int(page_size)))
    # With 12,005 retained rows in the observed cohort this leaves headroom,
    # yet a growing table cannot turn one scheduled refresh into a full export.
    max_rows, max_pages = 20000, 81
    # Undated rows were previously visible through created_at. Do not silently
    # drop them or manufacture ordering; defer until they can be reconciled.
    undated = execute_budgeted_read(
        client.table(table).select("id").eq("league",league).is_("game_date","null").limit(1),
        table, "id", 1)
    if undated:
        raise FeatureRefreshDeferred(f"{label} retained history has undated rows")
    rows, cursor = [], None
    euro_seen_ids = set()
    for _ in range(max_pages):
        query=(client.table(table).select(columns).eq("league",league)
               .not_.is_("game_date","null").order("game_date",desc=True).order("id",desc=True)
               .limit(page_size))
        if cursor is not None:
            day, row_id = cursor
            # Cursor uses exactly the order above; ISO date + positive native
            # integer ID only. No page offsets or retry with unscoped history.
            query=query.lte("game_date",day).or_(
                f"game_date.lt.{day},and(game_date.eq.{day},id.lt.{row_id})")
        batch=execute_budgeted_read(query,table,columns,page_size)
        if not batch:
            # Existing feature builder received rows ordered by ascending id.
            # Preserve that tie-breaker after the indexed date/id transport.
            return sorted(rows,key=lambda row:row["id"])
        for row in batch:
            day = row.get("game_date")
            row_id = row.get("id")
            try:
                valid_day = date.fromisoformat(day).isoformat() == day
            except (TypeError, ValueError):
                valid_day=False
            if (row.get("league") != league or not valid_day
                    or type(row_id) is not int or row_id <= 0):
                raise FeatureRefreshDeferred(f"{label} history page has invalid fixture cursor")
            next_cursor=(day,row_id)
            if cursor is not None and next_cursor >= cursor:
                raise FeatureRefreshDeferred(f"{label} history cursor did not advance")
            if league == "EUROLEAGUE":
                if row_id in euro_seen_ids:
                    raise FeatureRefreshDeferred(f"{label} history repeated a row ID")
                euro_seen_ids.add(row_id)
            cursor=next_cursor
            rows.append(row)
            if len(rows)>max_rows:
                raise FeatureRefreshDeferred(f"{label} history exceeds bounded row budget")
        # Always request the next keyset page, even after a short page. Server
        # row limits may be lower than the requested page size.
    raise FeatureRefreshDeferred(f"{label} history exceeds bounded page budget")


def _swiss_feature_logs(client, page_size):
    return _dated_feature_logs(client, page_size, league="SWISS_NL",
                               columns=_SWISS_FEATURE_COLUMNS, label="Swiss NL")


def load_feature_logs(scope="", page_size=1000):
    """Read by immutable id, so concurrent pruning cannot shift row offsets."""
    client=supabase_client()
    if client is None:
        raise RuntimeError("Supabase required for feature rebuild")
    if scope == "SWISS_NL":
        return _swiss_feature_logs(client, page_size)
    if scope == "EUROLEAGUE":
        # Preserve the previous full projection: raw/optional volume fields
        # are feature inputs and must not silently disappear.
        return _dated_feature_logs(client, page_size, league=scope,
                                   columns="*", label="EuroLeague")
    rows=[]
    last_id=None
    while True:
        query=client.table("prop_hunter_player_gamelogs").select("*").order("id").limit(page_size)
        if scope:query=query.eq("league",scope)
        if last_id is not None:query=query.gt("id",last_id)
        batch=list(query.execute().data or [])
        if not batch:break
        next_id=max(int(row["id"]) for row in batch)
        if last_id is not None and next_id<=last_id:
            raise RuntimeError("Feature pagination did not advance")
        rows.extend(batch)
        last_id=next_id
        if len(batch)<page_size:break
    return rows


def main():
    # Read the full retained history with deterministic paging. The retention job
    # caps each sport/league/player at 15 games, so L5/L10/L15 stay complete.
    scope = str(__import__("os").getenv("PH_FEATURE_LEAGUE", "")).strip().upper()
    try:
        logs=load_feature_logs(scope)
    except Exception as exc:
        # Only this scoped refresh may defer on a DB statement timeout or
        # proven incomplete history; fail closed before JSON/feature writes.
        if scope == "SWISS_NL" and (isinstance(exc, FeatureRefreshDeferred)
                                    or str(getattr(exc,"code","")) == "57014"):
            log(f"FEATURE_REFRESH_SKIPPED scope=SWISS_NL reason={str(exc)[:200]}; existing features retained")
            return
        raise
    g=defaultdict(list)
    for r in logs:
        if scope and str(r.get("league") or "").upper() != scope:
            continue
        nk=norm_name(r.get("player_name"))
        if nk: g[(str(r.get("sport") or "").upper(),str(r.get("league") or "").upper(),nk)].append(r)
    rows=[]
    nhl_duplicate_counts=defaultdict(int)
    for (sport,league,nk),items in g.items():
        items.sort(key=lambda x:str(x.get("game_date") or x.get("created_at") or ""), reverse=True)
        nhl_rejected = False
        if league == 'AHL':
            from prop_hunter_form_windows import ahl_native_window
            historical = ahl_native_window(items, historical=True)
            items = ahl_native_window(items)
            if not historical:
                # Still overwrite stale feature aggregates with a rejected empty profile.
                historical_name = g[(sport,league,nk)][0].get('player_name')
            else:
                historical_name = historical[0].get('player_name')
        elif league == 'NHL':
            from prop_hunter_form_windows import nhl_unique_feature_rows
            historical_name = items[0].get('player_name')
            unique_history, nhl_counts = nhl_unique_feature_rows(items)
            for k,v in nhl_counts.items():
                nhl_duplicate_counts[k] += v
            nhl_duplicate_counts["profiles"] += 1
            nhl_rejected = unique_history is None
            historical = (unique_history or [])[:15]
            items = select_form_rows(unique_history or [], league)
        else:
            historical = items[:15]
            items = select_form_rows(items, league)
            historical_name = historical[0].get('player_name')
        current_observed = items
        if league == "WNBA":
            from prop_hunter_basketball_boxscore import wnba_measured_participation
            current_observed = [r for r in items if wnba_measured_participation(r)]
        feat={"games_total":len(current_observed),"retained_games_total":len(historical),
              "last_game_date":current_observed[0].get("game_date") if current_observed else None,
              **form_context(historical,league)}
        if nhl_rejected:
            feat["nhl_native_history_rejected"] = True
            feat["nhl_native_history_rejection_reason"] = "exact_native_conflict"
        if league == "AHL":
            feat.update(form_games_available=len(items),
                        form_first_game_date=items[-1]["game_date"] if items else None,
                        form_last_game_date=items[0]["game_date"] if items else None)
        feat["historical_last_15"]={st+"_avg":avg(historical,st) for st in STATS if avg(historical,st) is not None}
        volume = volume_profile(items)
        if volume: feat["role_volume"] = volume
        if league == "NBA":
            shot_context = observed_nba_shot_context(items)
            if shot_context:
                feat["nba_shot_zones"] = shot_context
        for n in [5,10,15]:
            sub=items[:n]; feat[f"last_{n}"]={}
            for st in STATS:
                a=avg(sub,st)
                if a is not None: feat[f"last_{n}"][f"{st}_avg"]=a
                for line in LINES.get(st,[]):
                    h=hit(sub,st,line)
                    if h is not None: feat[f"last_{n}"][f"{st}_over_{str(line).replace('.','_')}_hit_rate"]=h
        rows.append({"feature_id":hash_key(sport,league,nk),"sport":sport,"league":league,"player_name":historical_name,"normalized_name":nk,"games_total":len(current_observed),"features":feat,"updated_at":now_iso()})
    if nhl_duplicate_counts:
        log("NHL feature native duplicate audit " + " ".join(f"{k}={v}" for k,v in sorted(nhl_duplicate_counts.items())))
    if scope == "EUROLEAGUE":
        if not rows:
            raise FeatureRefreshDeferred("EuroLeague feature refresh generated no rows")
    else:
        safe_json_write(OUT,rows)
    for start in range(0,len(rows),FEATURE_WRITE_BATCH):
        batch=rows[start:start+FEATURE_WRITE_BATCH]
        if scope == "EUROLEAGUE":
            upsert_rows("prop_hunter_player_features",batch,"feature_id",strict=True)
        else:
            upsert_rows("prop_hunter_player_features",batch,"feature_id")
        log(f"feature builder saved batch={start//FEATURE_WRITE_BATCH+1} rows={len(batch)} progress={min(start+len(batch),len(rows))}/{len(rows)}")
    if scope == "EUROLEAGUE":
        safe_json_write(OUT,rows)
    log(f"feature builder done players={len(rows)}")
if __name__=="__main__": main()
