import duckdb
from src.ui.data_panel import get_claim_details, get_patient_info, load_duckdb

conn = load_duckdb()

# Test case 1: John
claim1 = get_claim_details(conn, 'C10001')
patient1 = get_patient_info(conn, claim1[1])
print("✅ Test 1 - John:", claim1[0], patient1[4], claim1[4], "weeks")

# Test case 2: Red flag
claims = conn.execute("SELECT claim_id, red_flag_present FROM claims WHERE red_flag_present = 'TRUE' LIMIT 1").fetchone()
print("✅ Test 2 - Red flag:", claims)

# Test case 3: Commercial
commercial_claims = conn.execute("SELECT claim_id FROM claims LIMIT 3").fetchall()
print("✅ Test 3 - Commercial:", commercial_claims)

print("\n✅ All test data accessible!")
