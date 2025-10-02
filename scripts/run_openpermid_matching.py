#!/usr/bin/env python3
import os
import sys
import argparse
import pandas as pd
from dotenv import load_dotenv
from OpenPermID import OpenPermID
from rapidfuzz import fuzz, process

REQUIRED_COLS = [
    'LocalID', 'Standard Identifier', 'Name', 'Country', 'Street', 'City', 'PostalCode', 'State', 'Website'
]

def load_input(path: str) -> pd.DataFrame:
    df = pd.read_csv(path)
    # Normalize likely name column variants
    if 'Name' not in df.columns and 'name' in df.columns:
        df = df.rename(columns={'name':'Name'})
    # Ensure required columns exist for API schema; fill if missing
    for c in REQUIRED_COLS:
        if c not in df.columns:
            df[c] = ''
    # Keep required columns in expected order
    cols = [c for c in REQUIRED_COLS if c in df.columns]
    return df[cols]

def select_best_match(candidates: pd.DataFrame, query_name: str):
    if candidates is None or len(candidates)==0:
        return None
    # Try common organization name fields
    for name_col in ['Match OrgName','Name','Organization Name','OrganizationName','Organization','OrgName']:
        if name_col in candidates.columns:
            cand_names = candidates[name_col].astype(str).tolist()
            break
    else:
        cand_names = candidates.astype(str).apply(lambda r: ' '.join(r.values), axis=1).tolist()
    best = process.extractOne(query_name or '', cand_names, scorer=fuzz.WRatio)
    if best is None:
        return None
    best_name, score, idx = best[0], best[1], best[2]
    row = candidates.iloc[idx]
    return {
        'best_name': best_name,
        'fuzzy_score': score,
        'row': row.to_dict()
    }

def read_token(env_path: str) -> str:
    # First try python-dotenv
    try:
        load_dotenv(dotenv_path=env_path)
        token = os.getenv('OPENPERMID_KEY')
        if token:
            return token
    except Exception:
        pass
    # Fallback: manual parse tolerant of stray characters
    try:
        with open(env_path, 'r', encoding='utf-8', errors='ignore') as f:
            for raw in f:
                line = raw.strip().strip('﻿')  # drop BOM
                if not line or line.startswith('#'):
                    continue
                if line.startswith('export '):
                    line = line[len('export '):]
                if line.startswith('OPENPERMID_KEY'):
                    parts = line.split('=', 1)
                    if len(parts)==2:
                        val = parts[1].strip().strip('"').strip("'")
                        if val:
                            return val
    except FileNotFoundError:
        return ''
    return ''

def run_match(input_csv: str, output_csv: str, token: str, num_matches: int = 3):
    opid = OpenPermID()
    opid.set_access_token(token)
    df = load_input(input_csv)
    output, err = opid.match(df, dataType='Organization', numberOfMatchesPerRecord=num_matches)
    if err:
        print(f"OpenPermID error: {err}", file=sys.stderr)
    if output is None:
        raise SystemExit(1)

    results = []
    # Try to find a LocalID column in API output
    local_col = None
    for c in ['Input_LocalID','LocalID','Local Id','localID','localId','RecordID','Record Id','InputID','Input Id']:
        if c in output.columns:
            local_col = c
            break
    if local_col is None:
        output = output.reset_index().rename(columns={'index':'LocalID'})
        local_col = 'LocalID'

    grouped = output.groupby(local_col)
    for local_id, group in grouped:
        try:
            query_name = str(df[df['LocalID'].astype(str)==str(local_id)]['Name'].iloc[0])
        except Exception:
            query_name = ''
        best = select_best_match(group, query_name)
        if not best:
            continue
        row = best['row']
        permid_url = row.get('Match OpenPermID') or row.get('Organization PermID') or row.get('PermID') or row.get('OrganizationPermID') or row.get('ID')
        permid = str(permid_url).rsplit('/',1)[-1] if permid_url else None
        results.append({
            'LocalID': str(local_id),
            'input_name': query_name,
            'selected_permid': permid,
            'selected_permid_url': permid_url,
            'matched_name': best['best_name'],
            'fuzzy_score': best['fuzzy_score']
        })
    out_df = pd.DataFrame(results)
    out_df.to_csv(output_csv, index=False)
    return out_df


def main():
    parser = argparse.ArgumentParser(description='OpenPermID Organization matcher with fuzzy selection')
    parser.add_argument('--input', required=True, help='Path to CSV containing org names. Needs a Name or name column; other columns optional.')
    parser.add_argument('--output', required=True, help='Output CSV path')
    parser.add_argument('--num-matches', type=int, default=3, help='Number of candidates per record to request from API (max 5)')
    parser.add_argument('--env', default='.env', help='Path to .env file containing OPENPERMID_KEY or export OPENPERMID_KEY in your shell')
    args = parser.parse_args()

    token = os.getenv('OPENPERMID_KEY') or read_token(args.env)
    if not token:
        print('Missing OPENPERMID_KEY in environment or .env; set it or provide a valid .env', file=sys.stderr)
        sys.exit(2)

    out_df = run_match(args.input, args.output, token=token, num_matches=args.num_matches)
    print(f'Wrote {len(out_df)} rows to {args.output}')

if __name__ == '__main__':
    main()
