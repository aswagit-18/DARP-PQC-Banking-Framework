#!/usr/bin/env python3
"""Conditional multi-seed topology robustness of the unchanged DARP-PQC V3 model.
Place in original project root. Generates randomized, degree-preserving variants,
NOT independently sampled banking inventories or the missing historical generator.
"""
import os
for name in ("OPENBLAS_NUM_THREADS","OMP_NUM_THREADS","MKL_NUM_THREADS","VECLIB_MAXIMUM_THREADS","NUMEXPR_NUM_THREADS"):
    os.environ[name]="1"
import argparse, json, hashlib, platform, sys, time
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from fast_v3_exact import ExactRiskModel

ROOT=Path(__file__).resolve().parent
METHODS=["Proposed Dynamic DeltaER/Cost","Static initial DeltaER/Cost",
         "Dynamic DeltaER only (no cost normalization)","Business Criticality First",
         "Direct Risk First","HNDL Risk First","QARS equal","QARS finance",
         "Weighted incoming degree","Random"]
PROPOSED=METHODS[0]

def load():
    return tuple(pd.read_csv(ROOT/"data_v3"/f"banking_{x}.csv") for x in ("assets","services","dependencies"))

def canonical(e):
    # Match original maximum-strength duplicate consolidation.
    return e.sort_values("dependency_strength",ascending=False,kind="stable").drop_duplicates(
        ["source_id","target_id"],keep="first").sort_index().reset_index(drop=True)

def randomize(e,a,s,rng,swaps_per_edge):
    e=e.copy()
    u=e.source_id.astype(str).tolist()
    v=e.target_id.astype(str).tolist()
    tier=dict(zip(a.asset_id.astype(str),a.tier)) | dict.fromkeys(s.service_id.astype(str),"Service")
    service=dict(zip(a.asset_id.astype(str),a.service_id.astype(str))) | {x:x for x in s.service_id.astype(str)}
    pairs=set(zip(u,v)); original=set(pairs)
    groups={}
    for i,(x,y,t) in enumerate(zip(u,v,e.dependency_type)):
        if t=="Uses": continue
        same=service[x]==service[y]
        k=(t,tier[x],tier[y],same,service[x] if same else "")
        groups.setdefault(k,[]).append(i)
    accepted=attempted=0
    for k,inds in groups.items():
        if len(inds)<2: continue
        for _ in range(swaps_per_edge*len(inds)):
            attempted+=1
            i,j=rng.choice(inds,2,replace=False)
            x,y,p,q=u[i],v[i],u[j],v[j]
            if x==p or y==q or x==q or p==y: continue
            if (x,q) in pairs or (p,y) in pairs: continue
            if (service[x]==service[q])!=k[3] or (service[p]==service[y])!=k[3]: continue
            pairs.remove((x,y));pairs.remove((p,q))
            pairs.add((x,q));pairs.add((p,y))
            v[i],v[j]=q,y;accepted+=1
    e["target_id"]=v
    assert len(pairs)==len(e)
    # Each source and target degree stays fixed; service Uses stays fixed.
    return e,attempted,accepted,len(original-pairs)

def additional_rank(m,method,budget,rng):
    m.reset(); init=m.risk();spent=0.; chosen=[]
    if method=="Weighted incoming degree":
        scores=np.array([sum(float(d.get("weight",d.get("dependency_strength",1))) for _,_,d in m.graph.in_edges(str(aid),data=True)) for aid in m.asset_ids])
        order=sorted(range(m.n),key=lambda i:(-scores[i],str(m.asset_ids[i])))
    else:
        order=rng.permutation(m.n)
    for i in order:
        if m.live[i] and spent+m.cost[i]<=budget+1e-12:
            m.remediate(i);spent+=m.cost[i];chosen.append(str(m.asset_ids[i]))
    return dict(strategy=method,migration_budget=budget,budget_used=spent,number_of_assets_migrated=len(chosen),
        initial_er=init,final_er=m.risk(),cumulative_delta_er=init-m.risk(),
        risk_reduction_per_cost=(init-m.risk())/spent if spent else 0.,
        risk_reduction_percent=100*(init-m.risk())/init if init else 0.),chosen

def evaluate(a,s,e,seed,budget):
    m=ExactRiskModel(a,s,e)
    # Secondary metric: criticality-weighted reachable vulnerable path mass,
    # not the ER objective, but still based on the same synthetic graph.
    pathmass=m.sw @ m.weights_per_service
    initial_mass=float(pathmass[m.vulnerable].sum())
    rows=[]
    for method in METHODS:
        if method in METHODS[-2:]:
            info,chosen=additional_rank(m,method,budget,np.random.default_rng(seed+1000000))
        else:
            kwargs={"weights":(.4,.4,.2)} if method=="QARS finance" else {}
            info,seq=m.simulate(method,budget,save_seq=True,**kwargs)
            chosen=seq.asset_id.astype(str).tolist() if len(seq) else []
        residual=float(pathmass[m.live].sum())
        info.update(seed=seed,assets=m.n,services=m.m,unique_edges=m.graph.number_of_edges(),
                    initial_vulnerable_assets=int(m.vulnerable.sum()),
                    vulnerable_path_mass_initial=initial_mass,vulnerable_path_mass_final=residual,
                    vulnerable_path_mass_reduction_percent=100*(initial_mass-residual)/initial_mass if initial_mass else 0.,
                    max_residual_service_risk=float(m.state()["service_total_risk"].max()),
                    selected_assets=";".join(chosen))
        rows.append(info)
    return rows

def summarize(df,metric,group):
    out=[]
    for key,d in df.groupby(group,sort=False):
        x=d[metric].to_numpy(float); n=len(x)
        # Empirical quantiles describe scenario variation, not a real-world CI.
        out.append({group:key,"metric":metric,"n":n,"mean":x.mean(),"median":np.median(x),
                    "sd":x.std(ddof=1) if n>1 else float("nan"),"min":x.min(),"max":x.max(),
                    "p2_5":np.quantile(x,.025),"p97_5":np.quantile(x,.975)})
    return out

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--seeds",type=int,default=30)
    ap.add_argument("--start-seed",type=int,default=202601)
    ap.add_argument("--budget",type=float,default=7.5)
    ap.add_argument("--swaps-per-edge",type=int,default=10)
    ap.add_argument("--output",default="Phase2_Multiseed_Results")
    args=ap.parse_args()
    if args.seeds<1 or args.swaps_per_edge<1 or args.budget<=0: ap.error("positive settings required")
    out=ROOT/args.output; out.mkdir(parents=True,exist_ok=True)
    graphs=out/"scenario_dependencies";graphs.mkdir(exist_ok=True)
    a,s,raw=load();e=canonical(raw)
    assert len(a)==2100 and len(s)==60 and len(e)==2856
    baseline=evaluate(a,s,e,0,args.budget)
    pd.DataFrame(baseline).to_csv(out/"original_network_control.csv",index=False)
    if args.budget==7.5:
        assert abs(baseline[0]["risk_reduction_percent"]-8.738544)<1e-5, "Original control did not reproduce"
    allrows=[];audit=[]; hashes=set()
    start=time.perf_counter()
    for seed in range(args.start_seed,args.start_seed+args.seeds):
        variant,attempted,accepted,changed=randomize(e,a,s,np.random.default_rng(seed),args.swaps_per_edge)
        assert changed>0,"No topology change"
        # Stable topology identity excludes row ordering and edge strength.
        h=hashlib.sha256("\n".join(f"{u},{v}" for u,v in sorted(zip(variant.source_id,variant.target_id))).encode()).hexdigest()
        assert h not in hashes,"Duplicate randomized topology"
        hashes.add(h)
        variant.to_csv(graphs/f"dependencies_seed_{seed}.csv",index=False)
        allrows.extend(evaluate(a,s,variant,seed,args.budget))
        audit.append(dict(seed=seed,attempted_swaps=attempted,accepted_swaps=accepted,
                          original_edges_replaced=changed,unique_edges=len(variant),topology_sha256=h))
        pd.DataFrame(allrows).to_csv(out/"multiseed_raw.csv",index=False)
        pd.DataFrame(audit).to_csv(out/"topology_audit.csv",index=False)
        print(f"Seed {seed}: {changed}/{len(e)} original edges replaced; {len(allrows)} method results",flush=True)
    df=pd.DataFrame(allrows)
    metrics=["risk_reduction_percent","vulnerable_path_mass_reduction_percent","max_residual_service_risk"]
    summary=pd.DataFrame([r for metric in metrics for r in summarize(df,metric,"strategy")])
    summary.to_csv(out/"multiseed_summary.csv",index=False)
    comparisons=[]
    for metric in metrics:
        p=df.pivot(index="seed",columns="strategy",values=metric)
        for method in METHODS[1:]:
            delta=p[PROPOSED]-p[method]
            # For max residual risk, smaller is better; for reductions, larger.
            favor=-delta if metric=="max_residual_service_risk" else delta
            comparisons.append(dict(metric=metric,comparator=method,n=len(delta),mean_proposed_minus_comparator=delta.mean(),
                median_difference=delta.median(),sd_difference=delta.std(ddof=1),
                proposed_better=int((favor>1e-10).sum()),ties=int((abs(favor)<=1e-10).sum()),
                comparator_better=int((favor< -1e-10).sum())))
    pd.DataFrame(comparisons).to_csv(out/"paired_comparisons.csv",index=False)
    labels=["Dynamic","Static","No cost","Criticality","Direct risk","HNDL","QARS equal","QARS finance","Weighted degree","Random"]
    fig,ax=plt.subplots(figsize=(11,5))
    ax.boxplot([df.loc[df.strategy==m,"risk_reduction_percent"] for m in METHODS])
    ax.set_xticks(range(1,len(labels)+1),labels,rotation=30,ha="right")
    ax.set_ylabel("Modeled ecosystem-risk reduction (%)")
    ax.grid(axis="y",alpha=.2);fig.tight_layout()
    fig.savefig(out/"multiseed_risk_comparison.png",dpi=300);plt.close(fig)
    meta=dict(scenarios=args.seeds,start_seed=args.start_seed,budget=args.budget,swaps_per_edge=args.swaps_per_edge,
        python=sys.version,platform=platform.platform(),numpy=np.__version__,pandas=pd.__version__,
        source_files={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in (ROOT/"data_v3").glob("banking_*.csv")},
        method="Independent RNG streams applied to same fixed inventory and service assignments. Degree-preserving directed target swaps grouped by edge type, tiers and same-service relationship; same-service swaps constrained to same service. Uses edges fixed; all asset fields fixed. Max-strength duplicate consolidation. No original dataset modified.",
        caveat="Conditional topology robustness, not independent banking populations. Empirical quantiles summarize variation; no claim of statistical significance or population confidence intervals. Secondary path mass is still synthetic.",
        random_baseline="One reproducible random affordable sequence per topology; random-order variation is included.",
        elapsed_seconds=time.perf_counter()-start)
    (out/"multiseed_metadata.json").write_text(json.dumps(meta,indent=2))
    print(summary[summary.metric=="risk_reduction_percent"].to_string(index=False))
    print("Saved:",out)
if __name__=="__main__":main()
