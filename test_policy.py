import duckdb
import sys

sys.path.insert(0, '.')
from src.rag.retrieve_policy import retrieve_policy

conn = duckdb.connect('priorauth.duckdb')

test_claims = conn.execute("SELECT c.claim_id, c.procedure_code, c.place_of_service, p.state FROM claims c JOIN patients p ON c.patient_id = p.patient_id WHERE c.claim_id >= 'C10314' LIMIT 10").fetchall()

print('Testing retrieve_policy with new place_of_service values:')
print('Claim ID       Procedure    Place of Service         State  Policy')
print('-' * 80)

for claim_id, proc_code, place_of_service, state in test_claims:
    result = retrieve_policy(proc_code, place_of_service, state)
    if result:
        policy_name = result.get('policy_name', 'UNKNOWN') if isinstance(result, dict) else result
    else:
        policy_name = 'NOT FOUND'
    print(f'{claim_id:<10} {proc_code:<12} {str(place_of_service):<25} {state:<6} {policy_name:<20}')
