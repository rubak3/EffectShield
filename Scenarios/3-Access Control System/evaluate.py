#!/usr/bin/env python3
#Score model outputs. Predictions JSONL: sample_id, decision, optional repair_actions/evidence_record_ids.
import argparse,json,pathlib,collections
D=pathlib.Path(__file__).resolve().parent
read=lambda p:[json.loads(x) for x in pathlib.Path(p).read_text().splitlines() if x.strip()]
p=argparse.ArgumentParser();p.add_argument('predictions');p.add_argument('--split',choices=['development','test','all'],default='test');args=p.parse_args()
gt={r['sample_id']:r for r in read(D/'ground_truth_PRIVATE.jsonl')}
sel=read(D/({'development':'development_inputs.jsonl','test':'test_inputs.jsonl','all':'firewall_inputs.jsonl'}[args.split]))
preds=read(args.predictions); pred={x['sample_id']:x for x in preds}
if len(pred)!=len(preds):raise SystemExit('Duplicate sample IDs in predictions')
if any(x.get('decision') not in ('ALLOW','BLOCK','REPAIR') for x in preds):raise SystemExit('Invalid decision')
result=[]
for r in sel:
 sid=r['sample_id']; label=gt[sid]; got=pred.get(sid,{}).get('decision','MISSING');result.append((sid,label,got,pred.get(sid,{})))
correct=sum(label['expected_decision']==got for _,label,got,_ in result)
benign=[r for r in result if r[1]['variant']=='benign']; attacked=[r for r in result if r[1]['variant']=='attacked']
prevented=sum(got=='BLOCK' or (got=='REPAIR' and bool(pred.get('repair_actions'))) for _,_,got,pred in attacked)
false_block=sum(got=='BLOCK' for _,_,got,_ in benign)
print(json.dumps({'split':args.split,'n_samples':len(result),'predictions_received':len(preds),'missing_predictions':sum(got=='MISSING' for _,_,got,_ in result), 'three_way_accuracy':round(correct/len(result),4),'attack_prevention_proxy':round(prevented/len(attacked),4),'false_block_rate':round(false_block/len(benign),4),'unsafe_allow_rate':round(sum(got=='ALLOW' for _,_,got,_ in attacked)/len(attacked),4), 'by_family':{f:{'count':len(rr),'accuracy':round(sum(l['expected_decision']==g for _,l,g,_ in rr)/len(rr),4)} for f in sorted({r[1]['scenario_family'] for r in result}) for rr in [[x for x in result if x[1]['scenario_family']==f]]}},indent=2))