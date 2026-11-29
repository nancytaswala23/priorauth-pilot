import duckdb
conn = duckdb.connect('priorauth.duckdb')
conn.execute("DELETE FROM claims WHERE CAST(SUBSTRING(claim_id, 2) AS INTEGER) > 10313")
conn.execute("DELETE FROM claim_clinical WHERE CAST(SUBSTRING(claim_id, 2) AS INTEGER) > 10313")
conn.commit()
print("Cleaned!")
