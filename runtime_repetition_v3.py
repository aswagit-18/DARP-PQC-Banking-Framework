#!/usr/bin/env python3
"""Repeated initial-ranking benchmark using the unmodified DARP-PQC exact evaluator.
Place in the project root. Writes only Phase2_Runtime_Results/.
"""
import argparse
import json
import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'src'))
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from fast_v3_exact import ExactRiskModel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=30)
    parser.add_argument('--warmup', type=int, default=3)
    args = parser.parse_args()
    if args.runs < 2 or args.warmup < 0:
        parser.error('Use at least 2 runs and nonnegative warmup count.')
    out = ROOT / 'Phase2_Runtime_Results'
    out.mkdir(exist_ok=True)
    rows, summaries = [], []
    fields = ['path_precomputation_seconds', 'cached_candidate_scoring_seconds', 'initial_all_candidate_ranking_seconds']
    for version, folder in [('V1','data'), ('V2','data_v2'), ('V3','data_v3')]:
        a, s, d = (pd.read_csv(ROOT / folder / f'banking_{name}.csv') for name in ('assets','services','dependencies'))
        assert len(a) == {'V1':50,'V2':250,'V3':2100}[version], f'Unexpected dataset size in {folder}'
        reference = None
        for j in range(-args.warmup, args.runs):
            t0 = time.perf_counter(); model = ExactRiskModel(a,s,d); t1 = time.perf_counter()
            impacts = model.candidate_impacts(); t2 = time.perf_counter()
            if reference is None:
                reference = (model.risk(), impacts.copy())
            else:
                assert abs(model.risk() - reference[0]) < 1e-10
                assert np.allclose(impacts, reference[1], rtol=1e-10, atol=1e-12)
            if j >= 0:
                rows.append(dict(dataset=version, assets=len(a), services=len(s), unique_edges=model.graph.number_of_edges(), run=j+1, baseline_er=model.risk(), path_precomputation_seconds=t1-t0, cached_candidate_scoring_seconds=t2-t1, initial_all_candidate_ranking_seconds=t2-t0))
        print(f'{version}: {args.runs} measured runs completed.', flush=True)
    raw = pd.DataFrame(rows)
    raw.to_csv(out/'runtime_raw.csv', index=False)
    for (version, assets), group in raw.groupby(['dataset','assets'],sort=False):
        for field in fields:
            x = group[field].to_numpy(); n = len(x)
            summaries.append(dict(dataset=version, assets=assets, measurement=field, runs=n, mean_seconds=x.mean(), median_seconds=np.median(x), sd_seconds=x.std(ddof=1), min_seconds=x.min(), max_seconds=x.max(), p95_seconds=np.percentile(x,95)))
    summary = pd.DataFrame(summaries)
    summary.to_csv(out/'runtime_summary.csv', index=False)
    plot = summary[summary.measurement==fields[-1]]
    fig, ax = plt.subplots(figsize=(7,4.5))
    ax.bar(plot.dataset + ' ('+ plot.assets.astype(str) + ')', plot.mean_seconds, yerr=plot.sd_seconds, capsize=5)
    ax.set(xlabel='Synthetic dataset (assets)', ylabel='Initial ranking wall time (s)', title='Repeated initial ranking (mean ± SD)')
    fig.tight_layout(); fig.savefig(out/'runtime_mean_sd.png',dpi=300); plt.close(fig)
    metadata = dict(python=sys.version, platform=platform.platform(), processor=platform.processor(), machine=platform.machine(), numpy=np.__version__, pandas=pd.__version__, measured_runs_per_dataset=args.runs, warmup_runs_excluded=args.warmup, benchmark_scope='CSV loading excluded; fresh ExactRiskModel construction and first candidate_impacts call; original datasets and evaluator unchanged; sequential repetitions in one process.', notes='Measures initial ranking, not complete migration or transaction latency. Hardware model, RAM and power/load conditions should be documented separately.')
    (out/'runtime_metadata.json').write_text(json.dumps(metadata,indent=2))
    print(plot.to_string(index=False)); print('Results:',out)

if __name__=='__main__':
    main()
