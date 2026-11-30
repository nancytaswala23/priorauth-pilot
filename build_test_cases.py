import duckdb
import random
from datetime import datetime

random.seed(42)
conn = duckdb.connect('priorauth.duckdb')
max_id = conn.execute('SELECT MAX(CAST(SUBSTRING(claim_id, 2) AS INTEGER)) FROM claims').fetchone()[0]
next_id = max_id + 1

commercial_patients = conn.execute("SELECT DISTINCT p.patient_id FROM patients p WHERE p.insurance = 'SampleCommercial' LIMIT 100").fetchall()
patient_ids = [p[0] for p in commercial_patients]

new_claims = []
new_clinical = []

print('Building Knee Replacement (27447) test cases...')
for i in range(11):
    claim_id = 'C' + str(next_id)
    next_id += 1
    patient_id = random.choice(patient_ids)
    weeks = random.randint(13, 26)
    bmi_val = 32.0 if i < 6 else 36.0
    counseled = False if i < 6 else True
    new_claims.append((claim_id, patient_id, 27447, 'M17.11', '2026-11-29', weeks, False, datetime.now().isoformat(), 'ambulatory_surgery_center'))
    new_clinical.append((claim_id, None, True, True, False, None, None, True, 'severe', True, False, None, None, None, None, None, None, None, None, None, None, True, None, None, bmi_val, counseled, False, None, None))

failing_knee = [('moderate', 15, True, False, 32.0, False), ('mild', 15, True, False, 32.0, False), ('severe', 10, True, False, 32.0, False), ('severe', 15, False, False, 32.0, False), ('severe', 15, True, False, 36.0, False), ('severe', 15, True, True, 32.0, False), ('none', 15, True, False, 32.0, False), ('mild', 15, True, False, 32.0, False), ('severe', 5, True, False, 32.0, False), ('severe', 15, False, False, 32.0, False), ('severe', 15, True, False, 37.0, False)]
for xray, weeks, func_lim, infection, bmi_val, counseled in failing_knee:
    claim_id = 'C' + str(next_id)
    next_id += 1
    patient_id = random.choice(patient_ids)
    new_claims.append((claim_id, patient_id, 27447, 'M17.11', '2026-11-29', weeks, False, datetime.now().isoformat(), 'ambulatory_surgery_center'))
    new_clinical.append((claim_id, None, True, func_lim, False, None, None, True, xray, True, False, None, None, None, None, None, None, None, None, None, None, True, None, None, bmi_val, counseled, infection, None, None))

print('Building Back Injection test cases...')
for i in range(9):
    claim_id = 'C' + str(next_id)
    next_id += 1
    patient_id = random.choice(patient_ids)
    weeks = random.randint(4, 12)
    proc = random.choice([62323, 64483])
    new_claims.append((claim_id, patient_id, proc, 'M54.16', '2026-11-29', weeks, False, datetime.now().isoformat(), 'ambulatory_surgery_center'))
    new_clinical.append((claim_id, True, True, True, False, None, None, False, None, None, False, None, None, None, True, True, 0, None, None, None, None, False, None, None, None, None, False, None, None))

for i in range(9):
    claim_id = 'C' + str(next_id)
    next_id += 1
    patient_id = random.choice(patient_ids)
    weeks = random.randint(4, 12)
    proc = random.choice([62323, 64483])
    sessions = random.randint(1, 3)
    relief_pct = random.randint(50, 100)
    relief_months = random.uniform(3, 12)
    new_claims.append((claim_id, patient_id, proc, 'M54.16', '2026-11-29', weeks, False, datetime.now().isoformat(), 'ambulatory_surgery_center'))
    new_clinical.append((claim_id, True, True, True, False, None, None, False, None, None, False, None, None, None, True, True, sessions, relief_pct, relief_months, None, None, False, None, None, None, None, False, None, None))

failing_esi = [(False, 6, True, True, True, 0, None, None), (True, 2, True, True, True, 0, None, None), (True, 6, False, True, True, 0, None, None), (True, 6, True, False, True, 0, None, None), (True, 6, True, True, False, 0, None, None), (True, 6, True, True, True, 5, 60, 4), (False, 4, True, True, True, 0, None, None), (True, 3, True, True, True, 0, None, None), (True, 6, False, True, True, 0, None, None), (True, 6, True, False, True, 0, None, None), (True, 6, True, True, False, 0, None, None), (True, 6, True, True, True, 1, 40, 4), (False, 2, True, True, True, 0, None, None), (True, 2, True, True, True, 0, None, None), (True, 6, False, True, True, 0, None, None), (True, 6, True, False, True, 0, None, None), (True, 6, True, True, False, 0, None, None), (True, 6, True, True, True, 1, 60, 2)]
for rad, weeks, func, guid, rehab, sessions, relief_pct, relief_mo in failing_esi:
    claim_id = 'C' + str(next_id)
    next_id += 1
    patient_id = random.choice(patient_ids)
    proc = random.choice([62323, 64483])
    new_claims.append((claim_id, patient_id, proc, 'M54.16', '2026-11-29', weeks, False, datetime.now().isoformat(), 'ambulatory_surgery_center'))
    new_clinical.append((claim_id, rad, True, func, False, None, None, False, None, None, False, None, None, None, guid, rehab, sessions, relief_pct, relief_mo, None, None, False, None, None, None, None, False, None, None))

print('Building CPAP test cases...')
for i in range(8):
    claim_id = 'C' + str(next_id)
    next_id += 1
    patient_id = random.choice(patient_ids)
    if i < 4:
        ahi_val = random.uniform(15, 60)
        days_val = random.randint(1, 365)
        sleepy = None
        comorbid = None
    else:
        ahi_val = random.uniform(5, 14)
        days_val = random.randint(1, 365)
        sleepy = True
        comorbid = random.choice([True, False])
    adherent = True if days_val > 90 else None
    new_claims.append((claim_id, patient_id, 601, 'G47.30', '2026-11-29', 0, False, datetime.now().isoformat(), 'home'))
    new_clinical.append((claim_id, None, None, None, False, None, None, False, None, None, False, None, None, None, None, None, None, None, None, None, None, False, True, False, None, sleepy, comorbid, days_val, adherent))

failing_cpap = [(3, False, False, 50, None), (8, False, False, 50, None), (20, None, None, 100, False), (3, False, False, 10, None), (10, False, False, 20, None), (20, None, None, 120, False), (5, False, False, 5, None), (18, None, None, 150, False)]
for ahi, sleepy, comorbid, days, adherent in failing_cpap:
    claim_id = 'C' + str(next_id)
    next_id += 1
    patient_id = random.choice(patient_ids)
    new_claims.append((claim_id, patient_id, 601, 'G47.30', '2026-11-29', 0, False, datetime.now().isoformat(), 'home'))
    new_clinical.append((claim_id, None, None, None, False, None, None, False, None, None, False, None, None, None, None, None, None, None, None, None, None, False, True, False, None, sleepy, comorbid, days, adherent))

print(f'Inserting {len(new_claims)} claims and {len(new_clinical)} clinical rows...')
for claim in new_claims:
    conn.execute('INSERT INTO claims VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)', claim)
for clinical in new_clinical:
    conn.execute('INSERT INTO claim_clinical VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)', clinical)
conn.commit()

print('Verification:')
print(f'  Total claims: {conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]}')
print(f'  Knee: {conn.execute("SELECT COUNT(*) FROM claims WHERE procedure_code = ?", (27447,)).fetchone()[0]}')
print(f'  ESI: {conn.execute("SELECT COUNT(*) FROM claims WHERE procedure_code IN (?, ?)", (62323, 64483)).fetchone()[0]}')
print(f'  CPAP: {conn.execute("SELECT COUNT(*) FROM claims WHERE procedure_code = ?", (601,)).fetchone()[0]}')
conn.close()
print('Done!')
