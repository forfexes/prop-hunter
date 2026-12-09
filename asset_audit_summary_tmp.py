import json,collections
d=json.load(open('diagnostics/asset_coverage_audit.json'))
m=d.get('missing_photo_samples',[])
print('SUM photos',d.get('verified_photos'),d.get('missing_or_unverified_photos'),collections.Counter(x['sport'] for x in m))
for x in m: print('MISSPHOTO',x['sport'],x['name'],x['status'])
for x in d.get('missing_crest_samples',[]): print('MISSCREST',x['sport'],x['team'],x['status'])
