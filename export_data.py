import duckdb
import pandas as pd

conn = duckdb.connect('priorauth.duckdb')

claims = conn.execute('SELECT * FROM claims ORDER BY claim_id').fetchdf()
print(f'Read {len(claims)} claims from DuckDB')
claims.to_csv('data/claims_sample.csv', index=False)
print(f'Exported {len(claims)} claims to data/claims_sample.csv')

first_id = claims.iloc[0]['claim_id']
last_id = claims.iloc[-1]['claim_id']
print(f'First claim: {first_id}')
print(f'Last claim: {last_id}')

cols = list(claims.columns)
print(f'Columns: {cols}')
