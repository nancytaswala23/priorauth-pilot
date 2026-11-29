import duckdb

conn = duckdb.connect('priorauth.duckdb')

knee_mri = conn.execute('SELECT claim_id FROM claims WHERE procedure_code = 73721 LIMIT 10').fetchall()

print(f'Found {len(knee_mri)} knee MRI claims')

updated = 0
for (claim_id,) in knee_mri:
    conn.execute(f"UPDATE claim_clinical SET mechanical_symptoms = true, xray_oa_severity = 'moderate' WHERE claim_id = '{claim_id}'")
    updated += 1

conn.commit()
print(f'Updated {updated} knee MRI claims with judgment case pattern')
