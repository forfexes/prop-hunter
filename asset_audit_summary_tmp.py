import json
d=json.load(open('diagnostics/asset_coverage_audit.json'))
for k in ('verified_photos','missing_or_unverified_photos','verified_crests','missing_or_unverified_crests','photo_failures_by_reason','crest_failures_by_reason'): print('SUM',k,d.get(k))
for x in d.get('missing_photo_samples',[]): print('MISSPHOTO',x['sport'],x['name'],x['status'])
for x in d.get('missing_crest_samples',[]): print('MISSCREST',x['sport'],x['team'],x['status'])
