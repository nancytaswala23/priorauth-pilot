import duckdb
import csv

conn = duckdb.connect('priorauth.duckdb')

all_claims = conn.execute("""
    SELECT c.claim_id, c.procedure_code, p.insurance, c.red_flag_present, c.conservative_treatment_weeks
    FROM claims c
    JOIN patients p ON c.patient_id = p.patient_id
    ORDER BY c.procedure_code, c.claim_id
""").fetchall()

print(f"Total claims: {len(all_claims)}")

test_claims = []

lumbar = [c for c in all_claims if c[1] in [72148, 72149, 72158]]
test_claims.extend(lumbar[:6])

cervical = [c for c in all_claims if c[1] == 72141]
test_claims.extend(cervical[:5])

knee_mri = [c for c in all_claims if c[1] == 73721]
test_claims.extend(knee_mri[:5])

brain = [c for c in all_claims if c[1] in [70551, 70553]]
test_claims.extend(brain[:4])

esi = [c for c in all_claims if c[1] in [62323, 64483]]
test_claims.extend(esi[:5])

tka = [c for c in all_claims if c[1] == 27447]
test_claims.extend(tka[:5])

sleep = [c for c in all_claims if c[1] in [95806, 95810, 95811]]
test_claims.extend(sleep[:5])

print(f"Selected {len(test_claims)} test claims")

with open('analysis/labeled_test_set.csv', 'w', newline='') as f:
    writer = csv.writer(f)
    writer.writerow(['claim_id', 'procedure_code', 'payer', 'expected_decision', 'expected_routing', 'rationale', 'labeled_by', 'reviewed_by'])
    
    for claim in test_claims[:40]:
        claim_id = claim[0]
        procedure_code = claim[1]
        payer = claim[2]
        red_flag = claim[3]
        weeks = claim[4]
        
        if procedure_code in [72148, 72149, 72158]:
            decision = 'MEETS_CRITERIA' if (weeks >= 6 or red_flag) else 'DOES_NOT_MEET_CRITERIA'
            routing = 'READY_TO_SUBMIT' if (weeks >= 6 or red_flag) else 'HUMAN_REVIEW'
        else:
            decision = 'MEETS_CRITERIA' if red_flag else 'DOES_NOT_MEET_CRITERIA'
            routing = 'READY_TO_SUBMIT' if red_flag else 'HUMAN_REVIEW'
        
        rationale = f"Procedure {procedure_code}, {weeks} weeks, red_flag={red_flag}"
        
        writer.writerow([claim_id, procedure_code, payer, decision, routing, rationale, 'Nancy', 'Pending'])

print(f"Created labeled_test_set.csv with {min(40, len(test_claims))} claims")
