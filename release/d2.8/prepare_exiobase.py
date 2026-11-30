"""Derive local 2023 cost coefficients from the pinned EXIOBASE monetary IOT."""

import argparse
from collections import defaultdict
from csv import reader, writer
from hashlib import file_digest
from io import TextIOWrapper
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

import numpy as np
from openpyxl import load_workbook


YEAR = 2023
VERSION = '3.10.1'
ARCHIVE_NAME = f'IOT_{YEAR}_ixi.zip'
ARCHIVE_SHA256 = '01d90a8ac773243bb1c41ca31fe483b52280a1709a8584de0883d6d9683729ce'

FACTOR_CODES = {
    'Taxes less subsidies on products purchased: Total': 'PRODTAX',
    'Other net taxes on production': 'OTHTAX',
    "Compensation of employees; wages, salaries, & employers' social contributions: Low-skilled": 'LABLSKL',
    "Compensation of employees; wages, salaries, & employers' social contributions: Medium-skilled": 'LABMSKL',
    "Compensation of employees; wages, salaries, & employers' social contributions: High-skilled": 'LABHSKL',
    'Operating surplus: Consumption of fixed capital': 'FIXCAP',
    'Operating surplus: Rents on land': 'OTHRENT',
    'Operating surplus: Royalties on resources': 'OTHRENT',
    'Operating surplus: Remaining net operating surplus': 'OTHRENT',
}


def read_mapping(path):
    """Read the common sector codes and the 163-region donor map supplied by Purdue."""
    if path.suffix.lower() == '.json':
        data = json.loads(path.read_text(encoding='utf-8'))
        industries, regions = data['industries'], data['regions']
    else:
        industries, regions = read_mapping_workbook(path)
    if not industries or len(regions) != 163:
        raise ValueError('Expected the D2.8 industry and 163-region EXIOBASE concordance.')
    return industries, regions


def read_mapping_workbook(path):
    workbook = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        industries = {
            row[16].strip(): str(row[20]).strip()
            for row in workbook['Sec_mut'].iter_rows(min_row=2, max_col=21, values_only=True)
            if isinstance(row[16], str) and row[20]
        }
        regions = {
            str(row[5]).strip().upper(): str(row[6]).strip().upper()
            for row in workbook['Reg'].iter_rows(min_row=2, max_col=7, values_only=True)
            if row[5] and row[6]
        }
    finally:
        workbook.close()
    return industries, regions


def read_axes(source, labels):
    axes = [source.readline().decode().rstrip('\r\n').split('\t')[labels:] for _ in range(2)]
    source.readline()
    return list(zip(*axes, strict=True))


def coefficients(archive, industries, regions):
    """Aggregate monetary flows first, then divide each column by its aggregate gross output."""
    with ZipFile(archive) as files, files.open('Z.txt') as transactions:
        axis = read_axes(transactions, labels=2)
        missing = {industry for _, industry in axis} - industries.keys()
        if missing:
            raise ValueError(f'Industries missing from the concordance: {sorted(missing)}')
        keys = [(region, industries[industry]) for region, industry in axis]
        groups = {key: i for i, key in enumerate(dict.fromkeys(keys))}
        codes = np.asarray([groups[key] for key in keys])
        size = len(groups)
        flows = defaultdict(lambda: np.zeros(size))
        for line in transactions:
            _, industry, data = line.split(b'\t', 2)
            values = np.fromstring(data, dtype=float, sep='\t')
            flows[industries[industry.decode()]] += np.bincount(codes, values, minlength=size)

        with files.open('factor_inputs/F.txt') as factors:
            if read_axes(factors, labels=1) != axis:
                raise ValueError('EXIOBASE transactions and factor inputs have different columns.')
            for line in factors:
                factor, data = line.split(b'\t', 1)
                values = np.fromstring(data, dtype=float, sep='\t')
                flows[FACTOR_CODES[factor.decode()]] += np.bincount(codes, values, minlength=size)

        with TextIOWrapper(files.open('x.txt'), encoding='utf-8', newline='') as output:
            records = reader(output, delimiter='\t')
            next(records)
            native = {(region, industry): float(value) for region, industry, value in records}
        output = np.bincount(codes, [native[key] for key in axis], minlength=size)

    donor_regions = {region for region, _ in groups}
    if not set(regions.values()).issubset(donor_regions):
        raise ValueError('The regional concordance refers to unavailable EXIOBASE donor regions.')
    for region, donor in regions.items():
        for (source_region, activity), column in groups.items():
            if source_region == donor and output[column] > 0:
                for item, values in flows.items():
                    if values[column]:
                        yield item, activity, region, values[column] / output[column]


def prepare_exiobase(cache, mapping, output):
    """Use an existing archive or fetch it with the staged MARIO downloader."""
    industries, regions = read_mapping(mapping)
    archive = cache / ARCHIVE_NAME
    if output.resolve() in (archive.resolve(), mapping.resolve()):
        raise ValueError('Choose a coefficient output path separate from the archive and concordance.')
    if not archive.is_file():
        from mario.download import download_exiobase3

        download_exiobase3(cache, years=[YEAR], system='ixi', table='IOT',
                           version=VERSION, extract=False)
    with archive.open('rb') as source:
        if file_digest(source, 'sha256').hexdigest() != ARCHIVE_SHA256:
            raise ValueError(f'{archive} differs from the pinned EXIOBASE {VERSION} archive.')

    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, mode='w', encoding='utf-8', newline='',
                            prefix='.exiobase-', delete=False) as temporary:
        name = Path(temporary.name)
        try:
            rows = writer(temporary)
            rows.writerow(['input', 'activity', 'region', 'coefficient'])
            rows.writerows(coefficients(archive, industries, regions))
            temporary.close()
            name.replace(output)
        finally:
            name.unlink(missing_ok=True)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cache', type=Path, required=True, help='Local EXIOBASE archive directory')
    parser.add_argument('--mapping', type=Path, required=True, help='D2.8 EXIOBASE concordance JSON or Purdue workbook')
    parser.add_argument('--output', type=Path, required=True, help='Local coefficient CSV')
    args = parser.parse_args()
    print(prepare_exiobase(args.cache, args.mapping, args.output))
