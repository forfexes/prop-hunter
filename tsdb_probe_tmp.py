import requests, json
B="https://www.thesportsdb.com/api/v1/json/3"
for lg in ("EuroLeague Basketball","Euroleague Basketball","American Hockey League","Swedish Hockey League","SHL","Swiss National League","National League","Swiss NLA"):
    try:
        r=requests.get(B+"/search_all_teams.php",params={"l":lg},timeout=30)
        d=r.json() if r.ok else {}
        ts=d.get("teams") or []
        print("LEAGUE",repr(lg),r.status_code,len(ts),"with_badge",sum(1 for t in ts if t.get("strBadge")),[t.get("strTeam") for t in ts][:30])
    except Exception as e:
        print("LEAGUE",lg,"ERR",e)
for q in ("Anadolu Efes","Olympiacos","Fenerbahce","Zalgiris","Panathinaikos","ASVEL","Hershey Bears","Frolunda","Zug","ZSC Lions","Lugano","Bern"):
    d=requests.get(B+"/searchteams.php",params={"t":q},timeout=30).json()
    print("TEAM",q,[(t["strTeam"],t["strLeague"],bool(t.get("strBadge"))) for t in (d.get("teams") or [])][:4])
