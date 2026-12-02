"""Rebuild the JTRAIN panel from the Wooldridge teaching dataset."""

import argparse
from pathlib import Path

import wooldridge

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--output-dir", type=Path, default=Path(__file__).parent)
output_dir = parser.parse_args().output_dir

# Load Wooldridge jtrain dataset
df = wooldridge.data('jtrain')

# Create first_treat variable: first year grant == 1 for each firm
first_treat = df[df['grant'] == 1].groupby('fcode')['year'].min().reset_index()
first_treat = first_treat.rename(columns={'year': 'first_treat'})

# Merge back
df = df.merge(first_treat, on='fcode', how='left')
# The distributed panel uses 0 for a firm that never received a grant.
# Convert these zeros to missing before fitting did_imputation.
df['first_treat'] = df['first_treat'].fillna(0).astype(int)

# Save as Stata .dta
output_dir.mkdir(parents=True, exist_ok=True)
df.to_stata(str(output_dir / 'jtrain_prepared.dta'), write_index=False)

print(f"Saved jtrain_prepared.dta with {df.shape[0]} rows")
print(f"Years: {sorted(df['year'].unique())}")
print(f"Firms: {df['fcode'].nunique()}")
print("First treat distribution:")
print(df.groupby('fcode')['first_treat'].first().value_counts().sort_index())

# Check missing rates for potential outcomes
for col in ['lemploy', 'hrsemp', 'lsales', 'lavgsal']:
    missing = df[col].isna().sum()
    firms = df.dropna(subset=[col])['fcode'].nunique()
    print(f'{col}: missing={missing}, firms={firms}')
