#!/usr/bin/env python3
"""One-factor-at-a-time V3 sensitivity; original project/data are not modified."""
import os
for k in ('OPENBLAS_NUM_THREADS','OMP_NUM_THREADS','MKL_NUM_THREADS','VECLIB_MAXIMUM_THREADS','NUMEXPR_NUM_THREADS'): os.environ[k]='1'
import argparse, hashlib, json, platform, sys
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import fast_v3_exact as fast
from multiseed_evaluation_v3 import load, canonical, additional_rank, METHODS
ROOT=Path(__file__).resolve().parent
KEYS=['quantum_vulnerability','data_sensitivity','data_lifetime','business_criticality','external_exposure']
BASE=np.full(5,.2)

def cases():
    yield 'control','default',BASE,1.,6
    for i,k in enumerate(KEYS):
        for v in (.1,.3,.4):
            w=np.full(5,(1-v)/4);w[i]=v
            yield 'weight',f'{k}={v:.1f}',w,1.,6
    for f in (.75,.9,1.1,1.25):yield 'strength',f'{f:g}',BASE,f,6
    for d in (2,4,8):yield 'depth',str(d),BASE,1.,d

def model(a,s,e,w,f,d):
    e=e.copy(); mask=e.dependency_type.ne('Uses')
    scaled=e.loc[mask,'dependency_strength'].to_numpy(float)*f
    e.loc[mask,'dependency_strength']=np.clip(scaled,0,1)
    original=fast.find_service_paths
    with patch.object(fast,'find_service_paths',lambda g,sid:original(g,sid,max_path_length=d)):
        m=fast.ExactRiskModel(a,s,e,weights=dict(zip(KEYS,map(float,w))))
    return m,int((scaled>1).sum())

def evaluate(m,method,budget,seed):
    if method in METHODS[-2:]:return additional_rank(m,method,budget,np.random.default_rng(seed+1000000))
    info,seq=m.simulate(method,budget,save_seq=True,**({'weights':(.4,.4,.2)} if method=='QARS finance' else {}))
    return info,seq.asset_id.astype(str).tolist() if len(seq) else []

def fixed_score(m,chosen):
    m.reset();initial=m.risk()
    for aid in chosen:m.remediate(m.lookup[aid])
    return 100*(initial-m.risk())/initial if initial else 0.

def main():
    p=argparse.ArgumentParser();p.add_argument('--variants',type=int,default=5);p.add_argument('--budget',type=float,default=7.5);p.add_argument('--output',default='Phase2_Sensitivity_Results');p.add_argument('--variant-dir',default='Phase2_Multiseed_Results/scenario_dependencies');args=p.parse_args()
    if args.variants<0 or args.budget<=0:p.error('variants must be nonnegative and budget positive')
    out=ROOT/args.output;out.mkdir(parents=True,exist_ok=True)
    a,s,e=load();e=canonical(e);assert (len(a),len(s),len(e))==(2100,60,2856)
    files=sorted((ROOT/args.variant_dir).glob('dependencies_seed_*.csv'))
    if len(files)<args.variants:p.error(f'Need {args.variants} archived variants in {args.variant_dir}; found {len(files)}. Use --variants 0 for original-only.')
    files=files[:args.variants]
    graphs=[('original',0,e)]+[(f.stem,int(f.stem.split('_')[-1]),pd.read_csv(f)) for f in files]
    rows=[]
    for name,seed,edges in graphs:
        assert len(edges)==2856 and not edges.duplicated(['source_id','target_id']).any()
        default,_=model(a,s,edges,BASE,1.,6);controls={}
        for family,setting,w,f,d in cases():
            m,clipped=model(a,s,edges,w,f,d)
            for method in METHODS:
                info,chosen=evaluate(m,method,args.budget,seed);new=set(chosen)
                if family=='control':controls[method]=new
                old=controls[method];union=old|new
                info.update(network=name,seed=seed,family=family,setting=setting,strength_multiplier=f,max_path_depth=d,clipped_edges=clipped,fixed_default_er_reduction_percent=fixed_score(default,chosen),selected_jaccard=len(old&new)/len(union) if union else 1.,selected_assets=';'.join(chosen),**{f'weight_{k}':v for k,v in zip(KEYS,w)})
                assert info['budget_used']<=args.budget+1e-9
                if name=='original' and family=='control' and method==METHODS[0] and args.budget==7.5:assert abs(info['risk_reduction_percent']-8.738544)<1e-5,'Default control mismatch'
                rows.append(info)
            print(name,family,setting,flush=True)
            pd.DataFrame(rows).to_csv(out/'sensitivity_raw.csv',index=False)
    df=pd.DataFrame(rows);metrics=['risk_reduction_percent','fixed_default_er_reduction_percent','selected_jaccard','initial_er','final_er','budget_used']
    summary=df.groupby(['family','setting','strategy'],sort=False)[metrics].agg(['mean','std','min','max']);summary.columns=['_'.join(c) for c in summary.columns];summary.reset_index().to_csv(out/'sensitivity_summary.csv',index=False)
    paired=[]
    for (family,setting),sub in df.groupby(['family','setting'],sort=False):
        for metric in metrics[:2]:
            piv=sub.pivot(index='network',columns='strategy',values=metric)
            for comparator in METHODS[1:]:
                d=piv[METHODS[0]]-piv[comparator]
                paired.append(dict(family=family,setting=setting,metric=metric,comparator=comparator,n=len(d),mean_gap_pp=d.mean(),min_gap_pp=d.min(),max_gap_pp=d.max(),proposed_better=int((d>1e-10).sum()),ties=int((abs(d)<=1e-10).sum()),comparator_better=int((d< -1e-10).sum())))
    pd.DataFrame(paired).to_csv(out/'sensitivity_paired.csv',index=False)
    for family in ('weight','strength','depth'):
        sub=df[(df.family.isin([family,'control'])) & df.strategy.isin(METHODS[:3])].copy()
        sub.loc[sub.family=='control','setting']={'strength':'1','depth':'6','weight':'equal weights'}[family]
        order=list(dict.fromkeys(sub.setting));order=order if family=='weight' else sorted(order,key=float)
        fig,ax=plt.subplots(figsize=(13 if family=='weight' else 7,5));x=np.arange(len(order))
        for method in METHODS[:3]:
            g=sub[sub.strategy==method].groupby('setting').risk_reduction_percent
            ax.errorbar(x,g.mean().reindex(order),yerr=g.std().reindex(order).fillna(0),marker='o',capsize=3,label=method)
        ax.set_xticks(x,order,rotation=45 if family=='weight' else 0,ha='right' if family=='weight' else 'center');ax.set_ylabel('Within-condition ER reduction (%)');ax.legend(fontsize=8);ax.grid(axis='y',alpha=.2);fig.tight_layout();fig.savefig(out/f'sensitivity_{family}.png',dpi=300);plt.close(fig)
    meta=dict(networks=[g[0] for g in graphs],budget=args.budget,conditions=len(list(cases())),strategies=METHODS,source_sha256={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in list((ROOT/'data_v3').glob('banking_*.csv'))+files},python=sys.version,platform=platform.platform(),numpy=np.__version__,pandas=pd.__version__,method='One factor at a time: weights sum to one; non-Uses edge strengths multiplied and clipped to [0,1]; path bound changed only in memory. Original and first archived variants, not independent banking populations. Default equal weights, multiplier 1, depth 6. Fixed-default metric evaluates each selected set under the same network default objective; Jaccard compares selected sets with same strategy default.',caveat='Within-condition ER changes represent different risk constructs across parameter settings; fixed-default metric supplies a common reference. Descriptive scenario statistics only; no interaction effects or real-world calibration claimed.')
    (out/'sensitivity_metadata.json').write_text(json.dumps(meta,indent=2));print('Saved:',out)
if __name__=='__main__':main()
