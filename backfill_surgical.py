import duckdb
import random

random.seed(42)
conn = duckdb.connect('priorauth.duckdb')

lumbar_commercial = conn.execute('''
    SELECT c.claim_id
    FROM claims c
    JOIN patients p ON c.patient_id = p.patient_id
    WHERE c.procedure_code IN (72148, 72149, 72158)
    AND p.insurance = 'SampleCommercial'
''').fetchall()

print(f"Found {len(lumbar_commercial)} commercial lumbar MRI claims")

updated = 0
for (claim_id,) in lumbar_commercial:
    surgical_candidate = random.choice([True, False])
    conn.execute(f'UPDATE claim_clinical SET surgical_candidate = {surgical_candidate} WHERE claim_id = {chr(39)}{claim_id}{chr(39)}')
    updated += 1

conn.commit()
print(f'Updated {updated} commercial lumbar claims with surgical_candidate')
