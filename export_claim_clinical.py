import duckdb
import pandas as pd

conn = duckdb.connect('priorauth.duckdb')

# Export claim_clinical
claim_clinical = conn.execute('SELECT * FROM claim_clinical ORDER BY claim_id').fetchdf()
print(f'Read {len(claim_clinical)} rows from claim_clinical')
claim_clinical.to_csv('data/claim_clinical_sample.csv', index=False)
print(f'Exported to data/claim_clinical_sample.csv')
print(f'Columns: {list(claim_clinical.columns)}')
