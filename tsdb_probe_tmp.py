import requests
H={"User-Agent":"prop-hunter-asset-audit/1.0 (github.com/forfexes/prop-hunter)"}
T={"EUROLEAGUE":["Anadolu Efes S.K.","Valencia Basket","Hapoel Tel Aviv B.C.","EA7 Emporio Armani Milan","BC Žalgiris","LDLC ASVEL","BC Dubai","Olympiacos B.C.","Fenerbahçe Basketbol","KK Crvena zvezda","Beşiktaş Basketbol","Panathinaikos B.C."],
 "AHL":["Hershey Bears","Chicago Wolves","Grand Rapids Griffins","Toronto Marlies","Bridgeport Islanders","Rochester Americans","Milwaukee Admirals","Texas Stars"],
 "SHL":["Frölunda HC","Färjestad BK","Luleå HF","Skellefteå AIK","Djurgårdens IF (ice hockey)","Rögle BK","Linköping HC","Timrå IK"],
 "SWISS_NL":["EV Zug","ZSC Lions","HC Lugano","SC Bern","HC Fribourg-Gottéron","HC Davos","EHC Biel","SCL Tigers"]}
for lg,ts in T.items():
    for t in ts:
        d=requests.get("https://en.wikipedia.org/w/api.php",headers=H,timeout=30,params={"action":"query","format":"json","prop":"pageimages","piprop":"original","redirects":1,"titles":t}).json()
        pg=list(d["query"]["pages"].values())[0]
        o=(pg.get("original") or {})
        print("WP",lg,t,"|",pg.get("title"),"|",o.get("source","NONE").split("/")[-1][:60],o.get("width"),o.get("height"))
