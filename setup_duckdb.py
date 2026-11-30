import duckdb
import os

if not os.path.exists("data/patients_sample.csv"):
    raise FileNotFoundError("Run from repo root")

conn = duckdb.connect("priorauth.duckdb")

print("Setting up DuckDB...")

# Drop old tables
for table in ["patients", "claims", "claim_clinical", "policies", "procedures"]:
    conn.execute(f"DROP TABLE IF EXISTS {table}")

# Load each table
print("  Loading patients...")
conn.execute("CREATE TABLE patients AS SELECT * FROM read_csv_auto('data/patients_sample.csv')")

print("  Loading claims...")
conn.execute("CREATE TABLE claims AS SELECT * FROM read_csv_auto('data/claims_sample.csv', types={'procedure_code': 'VARCHAR'})")

print("  Loading claim_clinical...")
conn.execute("CREATE TABLE claim_clinical AS SELECT * FROM read_csv_auto('data/claim_clinical_sample.csv')")

print("  Loading policies...")
conn.execute("CREATE TABLE policies AS SELECT * FROM read_csv_auto('data/policies_sample.csv')")

print("  Loading procedures...")
conn.execute("CREATE TABLE procedures AS SELECT * FROM read_csv_auto('data/procedures_sample.csv', types={'procedure_code': 'VARCHAR'})")

conn.commit()

# Verify
p = conn.execute("SELECT COUNT(*) FROM patients").fetchone()[0]
c = conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
cc = conn.execute("SELECT COUNT(*) FROM claim_clinical").fetchone()[0]
po = conn.execute("SELECT COUNT(*) FROM policies").fetchone()[0]
pr = conn.execute("SELECT COUNT(*) FROM procedures").fetchone()[0]

print(f"\n✓ DuckDB loaded:")
print(f"  Patients: {p}")
print(f"  Claims: {c}")
print(f"  Claim_clinical: {cc}")
print(f"  Policies: {po}")
print(f"  Procedures: {pr}")

if c != cc:
    print(f"\n⚠️  WARNING: {c} claims but only {cc} clinical rows!")

conn.close()
