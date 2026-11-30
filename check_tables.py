import duckdb

conn = duckdb.connect('priorauth.duckdb')
tables = conn.execute('SELECT table_name FROM information_schema.tables').fetchall()
print([t[0] for t in tables])
