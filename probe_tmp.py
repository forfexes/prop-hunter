import requests
U="https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams"
for params in ({"limit":500},{"limit":500,"groups":80},{"limit":1000,"groups":90}):
    d=requests.get(U,params=params,timeout=30).json()
    ts=[g["team"] for g in d["sports"][0]["leagues"][0]["teams"]]
    n={t["displayName"] for t in ts}
    print("PARAMS",params,len(ts),"Toledo" , any("Toledo" in x for x in n),"UTSA",any("San Antonio" in x or "UTSA" in x for x in n))
    print("SAMPLE",[t["abbreviation"] for t in ts if t["abbreviation"] in ("TOL","UTSA","MIA","BYU","UTAH")], [t["shortDisplayName"] for t in ts if t["abbreviation"] in ("MIA","UTSA","TOL")])
for u,n in (("https://site.api.espn.com/apis/site/v2/sports/basketball/wnba/teams","wnba"),):
    ts=requests.get(u,timeout=30).json()["sports"][0]["leagues"][0]["teams"]
    print("WNBA",sorted(t["team"]["displayName"] for t in ts))
