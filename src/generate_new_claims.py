import duckdb
import random

random.seed(42)
conn = duckdb.connect('priorauth.duckdb')

patients = conn.execute("SELECT patient_id FROM patients").fetchall()
patient_ids = [p[0] for p in patients]

print(f"Found {len(patient_ids)} existing patients")

max_claim = conn.execute("SELECT MAX(CAST(SUBSTRING(claim_id, 2) AS INTEGER)) FROM claims").fetchone()[0]
next_claim_num = max_claim + 1 if max_claim else 10001

procedures = [
    {'name': 'cervical_mri', 'codes': [72141], 'count': 35},
    {'name': 'knee_mri', 'codes': [73721], 'count': 35},
    {'name': 'brain_mri', 'codes': [70551, 70553], 'count': 30},
    {'name': 'lumbar_esi', 'codes': [62323, 64483], 'count': 35},
    {'name': 'total_knee_arthroplasty', 'codes': [27447], 'count': 35},
    {'name': 'sleep_testing', 'codes': [95806, 95810, 95811], 'count': 40}
]

total = 0

for proc in procedures:
    print(f"Generating {proc['count']} claims for {proc['name']}")
    
    for i in range(proc['count']):
        claim_id = f"C{next_claim_num}"
        next_claim_num += 1
        
        patient_id = random.choice(patient_ids)
        payer = random.choice(['Medicare', 'SampleCommercial'])
        procedure_code = random.choice(proc['codes'])
        
        conn.execute(f"INSERT INTO claims (claim_id, patient_id, procedure_code, diagnosis_code, date_of_service, conservative_treatment_weeks, red_flag_present, created_at) VALUES ('{claim_id}', '{patient_id}', {procedure_code}, 'M54.16', '2026-11-29', {random.randint(2, 12)}, {random.choice([True, False])}, CURRENT_TIMESTAMP)")
        
        clinical_data = {'claim_id': claim_id}
        
        for field in ['radiculopathy', 'surgical_candidate', 'myelopathy_signs', 'xray_done', 'mechanical_symptoms', 'acute_injury', 'headache_warning_features', 'new_seizure', 'focal_deficit', 'functional_limitation', 'imaging_guidance', 'active_rehab', 'weight_counseling_done', 'active_infection', 'osa_symptoms', 'inlab_indication', 'daytime_sleepiness', 'cv_comorbidity', 'cpap_adherent', 'prior_imaging_within_12mo', 'symptom_change']:
            clinical_data[field] = random.choice([True, False, None])
        
        for field in ['esi_sessions_12mo', 'cpap_days', 'prior_esi_relief_pct']:
            clinical_data[field] = random.randint(0, 100) if random.random() > 0.2 else None
        
        for field in ['ahi', 'bmi', 'prior_esi_relief_months']:
            clinical_data[field] = round(random.uniform(0, 60), 1) if random.random() > 0.2 else None
        
        clinical_data['xray_oa_severity'] = random.choice(['none', 'mild', 'moderate', 'severe', None])
        
        cols = ', '.join(clinical_data.keys())
        vals = ', '.join([f"'{v}'" if isinstance(v, str) else str(v) if v is not None else 'NULL' for v in clinical_data.values()])
        conn.execute(f"INSERT INTO claim_clinical ({cols}) VALUES ({vals})")
        
        total += 1

conn.commit()
print(f"Total new claims: {total}")
print("Done!")
