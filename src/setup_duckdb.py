import duckdb

conn = duckdb.connect('priorauth.duckdb')

conn.execute("DROP TABLE IF EXISTS patients")
conn.execute("DROP TABLE IF EXISTS claims")
conn.execute("DROP TABLE IF EXISTS claim_clinical")
conn.execute("DROP TABLE IF EXISTS policies")
conn.execute("DROP TABLE IF EXISTS procedures")

conn.execute("CREATE TABLE patients AS SELECT * FROM read_csv_auto('data/patients_sample.csv')")
conn.execute("CREATE TABLE claims AS SELECT * FROM read_csv_auto('data/claims_sample.csv')")
conn.execute("CREATE TABLE claim_clinical AS SELECT * FROM read_csv_auto('data/claim_clinical_sample.csv')")
conn.execute("CREATE TABLE policies AS SELECT * FROM read_csv_auto('data/policies_sample.csv')")
conn.execute("CREATE TABLE procedures AS SELECT * FROM read_csv_auto('data/procedures_sample.csv')")

print('DuckDB loaded with:')
print('Patients:', conn.execute('SELECT COUNT(*) FROM patients').fetchone()[0])
print('Claims:', conn.execute('SELECT COUNT(*) FROM claims').fetchone()[0])
print('Claim_clinical:', conn.execute('SELECT COUNT(*) FROM claim_clinical').fetchone()[0])
print('Policies:', conn.execute('SELECT COUNT(*) FROM policies').fetchone()[0])
print('Procedures:', conn.execute('SELECT COUNT(*) FROM procedures').fetchone()[0])

conn.close()
