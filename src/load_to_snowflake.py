import duckdb
import snowflake.connector
import pandas as pd

duckdb_conn = duckdb.connect('priorauth.duckdb')
snowflake_conn = snowflake.connector.connect(
    user='Nancy.taswala',
    password='temp123Pass!',
    account='RA13946',
    warehouse='SNOWFLAKE_LEARNING_WH',
    database='priorauth_db',
    schema='public'
)

cursor = snowflake_conn.cursor()

tables = {
    'patients': 'SELECT * FROM patients',
    'claims': 'SELECT * FROM claims',
    'claim_clinical': 'SELECT * FROM claim_clinical',
    'procedures': 'SELECT * FROM procedures',
    'policies': 'SELECT * FROM policies'
}

for table_name, query in tables.items():
    print(f"Loading {table_name}...")
    df = duckdb_conn.execute(query).fetchdf()
    
    cursor.execute(f"DROP TABLE IF EXISTS {table_name}")
    
    df.to_sql(table_name, snowflake_conn, if_exists='replace', index=False)
    
    print(f"✅ {table_name}: {len(df)} rows")

cursor.close()
snowflake_conn.close()
print("✅ All data loaded to Snowflake!")
