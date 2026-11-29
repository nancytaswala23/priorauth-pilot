import duckdb
import csv
import sys

sys.path.insert(0, '.')
from src.agent.evaluate_claim import evaluate_claim

conn = duckdb.connect('priorauth.duckdb')

expected = {}
with open('analysis/labeled_test_set.csv', 'r') as f:
    reader = csv.DictReader(f)
    for row in reader:
        expected[row['claim_id']] = {'decision': row['expected_decision'], 'routing': row['expected_routing']}

print(f'Testing {len(expected)} labeled claims...')
print('Claim ID       Expected                 Got                      Match')
print('-' * 70)

correct = 0
total = 0

for claim_id, exp_data in expected.items():
    claim = conn.execute(f"SELECT * FROM claims WHERE claim_id = '{claim_id}'").fetchone()
    if claim:
        result = evaluate_claim(claim_id)
        match = result['decision'] == exp_data['decision']
        if match:
            correct += 1
        total += 1
        status = 'OK' if match else 'FAIL'
        exp_decision = exp_data['decision']
        res_decision = result['decision']
        print(f'{claim_id:<10} {exp_decision:<25} {res_decision:<25} {status:<10}')

if total > 0:
    accuracy = 100 * correct / total
    print(f'Accuracy: {correct}/{total} = {accuracy:.1f}%')
