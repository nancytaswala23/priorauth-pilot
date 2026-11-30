import duckdb
conn = duckdb.connect('priorauth.duckdb')
print("=== CLAIMS COLUMNS ===")
print(conn.execute("DESCRIBE claims").fetchall())
print("\n=== PATIENTS COLUMNS ===")
print(conn.execute("DESCRIBE patients").fetchall())
