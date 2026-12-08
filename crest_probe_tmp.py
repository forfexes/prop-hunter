import prop_hunter_image_cards as c, re
names={("college-football",("football","college-football")):["San Diego State","Georgia Southern","(23) Boise State","Jacksonville State","Toledo","Toledo Rockets"],
       ("wnba",("basketball","wnba")):["Connecticut Sun"]}
for (k,lg),ns in names.items():
    for n in ns:
        r=c.team_logo(n,lg)
        print("RESULT",lg[1],repr(n),"FOUND" if r is not None else "NONE")
    teams=c._CACHE.get("teams:"+lg[1]) or []
    print("TEAMS_LOADED",lg[1],len(teams))
    for n in ns:
        w=c._norm(re.sub(r"^\s*\(\d{1,2}\)\s*","",n))
        near=[sorted(t["names"])[:6] for t in teams if any(w in x or x in w for x in t["names"] if len(x)>4)][:4]
        print("NEAR",n,near)
