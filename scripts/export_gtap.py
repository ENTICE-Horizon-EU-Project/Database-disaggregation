"""Export a solved database to CSV/GDX, optionally rebuilding direct extensions."""
import argparse
import json
from pathlib import Path

import pandas as pd

from database_disaggregation.core.geography import Geography
from database_disaggregation.environment import recalculate_extensions
from database_disaggregation.environmental_sources import OBSERVATION_COLUMNS, collect_historical_observations, collect_template_observations
from database_disaggregation.export.flows import FlowSource
from database_disaggregation.export.gtap import export_gtap, read_gtap_export


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--format', choices=['csv','gdx','both'], default='both')
    parser.add_argument('--baseline', type=Path, help='Original pre-split baseline flows for E budgets.')
    parser.add_argument('--original-gtap', type=Path,
                        help='Original GTAP CSV ZIP/directory for complete E/EY, including process emissions. Selected automatically from --data-root.')
    parser.add_argument('--geography', type=Path, help='Native-to-model region mapping for the baseline.')
    parser.add_argument('--observations', type=Path, help='Canonical direct environmental observations CSV.')
    parser.add_argument('--data-root', type=Path, help='Collect global direct coefficients from selected Final templates.')
    parser.add_argument('--historical-usd-factor', type=float,
                        help='Opt into constant real 2017 intensity proxies for cement/barley, using this USD price factor.')
    parser.add_argument('--conflicts', choices=['raise','retain_parent'], default='raise')
    parser.add_argument('--verify', action='store_true', help='Reload each requested format and compare all seven matrices.')
    args = parser.parse_args()
    if (args.observations or args.data_root) and args.baseline is None:
        parser.error('Rebuilding E requires --baseline.')
    if args.historical_usd_factor is not None and (args.data_root is None or args.geography is None):
        parser.error('Historical proxies require --data-root and --geography.')
    source = FlowSource(args.database)
    original_gtap = args.original_gtap
    if original_gtap is None and args.data_root is not None:
        original_gtap = args.data_root/'Database/_GTAP Power 2023/Original/2023_csv.zip'
    if original_gtap is not None and args.baseline is None:
        parser.error('Reconstructing original extensions requires --baseline.')
    geography = Geography.read(args.geography) if args.geography else None
    tables, audit = [], {'files':{}, 'excluded':[]}
    if args.observations:
        from database_disaggregation.export.flows import digest
        tables.append(pd.read_csv(args.observations, keep_default_na=False))
        audit['files'][str(args.observations)] = digest(args.observations)
    if args.data_root:
        observed, details = collect_template_observations(source, args.data_root)
        tables.append(observed)
        audit['files'].update(details['files'])
        audit['excluded'].extend(details['excluded'])
    if args.historical_usd_factor is not None:
        observed, details = collect_historical_observations(source, args.data_root, geography,
            usd_2017_to_2023=args.historical_usd_factor)
        tables.append(observed)
        audit['files'].update(details['files'])
        audit['excluded'].extend(details['excluded'])
        audit['historical_intensity_assumption'] = details['historical_intensity_assumption']
    environmental = None
    if tables or original_gtap is not None:
        observed = pd.concat(tables, ignore_index=True) if tables else pd.DataFrame(columns=OBSERVATION_COLUMNS)
        environmental = recalculate_extensions(source, args.baseline, observed,
            geography=geography, original_gtap=original_gtap, conflicts=args.conflicts)
        environmental.report['source_collection'] = audit
    formats = ('csv','gdx') if args.format == 'both' else (args.format,)
    exported = export_gtap(source, args.output, formats=formats, environmental=environmental)
    if args.verify:
        for fmt in formats:
            restored = read_gtap_export(exported, input_format=fmt)
            for name, frame in restored.items():
                expected = source.read(name)
                if environmental is not None and name == 'E':
                    expected = environmental.emissions
                if environmental is not None and name == 'EY' and environmental.final_demand is not None:
                    expected = environmental.final_demand
                pd.testing.assert_frame_equal(frame, expected, check_exact=True)
        (exported/'verification.json').write_text(json.dumps(dict(formats=list(formats),
            matrices=list(restored), exact_round_trip=True), indent=2)+'\n')
    print(exported)
    if environmental is not None:
        print(json.dumps({k:environmental.report[k] for k in ['status','accepted_observations','conflicts','maximum_reaggregation_error']}, indent=2))


if __name__ == '__main__':
    main()
