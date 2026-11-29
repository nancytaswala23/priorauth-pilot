import duckdb
import random

random.seed(42)
conn = duckdb.connect('priorauth.duckdb')

non_jk_states = ['CA', 'NY', 'TX', 'FL', 'IL']
state_list = ','.join([f"'{s}'" for s in non_jk_states])

non_jk_medicare = conn.execute(f"SELECT patient_id FROM patients WHERE insurance = 'Medicare' AND state IN ({state_list})").fetchall()

print(f'Found {len(non_jk_medicare)} Medicare patients in non-JK states')

max_id = conn.execute('SELECT MAX(CAST(SUBSTRING(claim_id, 2) AS INTEGER)) FROM claims').fetchone()[0]
procedures = [72148, 72149, 72158, 72141, 73721]
created = 0

for (patient_id,) in non_jk_medicare[:20]:
    claim_id = f'C{max_id + created + 1}'
    procedure_code = random.choice(procedures)
    conn.execute(f"INSERT INTO claims (claim_id, patient_id, procedure_code, diagnosis_code, date_of_service, conservative_treatment_weeks, red_flag_present, created_at) VALUES ('{claim_id}', '{patient_id}', {procedure_code}, 'M54.16', '2026-11-29', {random.randint(2, 12)}, {random.choice([True, False])}, CURRENT_TIMESTAMP)")
    conn.execute(f"INSERT INTO claim_clinical (claim_id) VALUES ('{claim_id}')")
    created += 1

conn.commit()
print(f'Created {created} Medicare no-policy test cases')
