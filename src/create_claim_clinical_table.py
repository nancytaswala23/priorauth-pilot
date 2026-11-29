import duckdb
import random

conn = duckdb.connect('priorauth.duckdb')

# Create CLAIM_CLINICAL table with 28 nullable fields
create_table_sql = """
CREATE OR REPLACE TABLE claim_clinical (
    claim_id VARCHAR PRIMARY KEY,
    radiculopathy BOOLEAN,
    surgical_candidate BOOLEAN,
    functional_limitation BOOLEAN,
    prior_imaging_within_12mo BOOLEAN,
    symptom_change BOOLEAN,
    myelopathy_signs BOOLEAN,
    xray_done BOOLEAN,
    xray_oa_severity VARCHAR,
    mechanical_symptoms BOOLEAN,
    acute_injury BOOLEAN,
    headache_warning_features BOOLEAN,
    new_seizure BOOLEAN,
    focal_deficit BOOLEAN,
    imaging_guidance BOOLEAN,
    active_rehab BOOLEAN,
    esi_sessions_12mo INTEGER,
    prior_esi_relief_pct INTEGER,
    prior_esi_relief_months DOUBLE,
    bmi DOUBLE,
    weight_counseling_done BOOLEAN,
    active_infection BOOLEAN,
    osa_symptoms BOOLEAN,
    inlab_indication BOOLEAN,
    ahi DOUBLE,
    daytime_sleepiness BOOLEAN,
    cv_comorbidity BOOLEAN,
    cpap_days INTEGER,
    cpap_adherent BOOLEAN
)
"""

conn.execute(create_table_sql)
print("✅ Created claim_clinical table with 28 fields")

# Get all existing claims
claims = conn.execute("SELECT claim_id FROM claims").fetchall()
print(f"✅ Found {len(claims)} existing claims")

# Insert empty rows for all existing claims (fields will be NULL)
for (claim_id,) in claims:
    conn.execute(f"INSERT INTO claim_clinical (claim_id) VALUES ('{claim_id}')")

conn.commit()
print(f"✅ Inserted {len(claims)} empty rows into claim_clinical")
print("✅ Done! Now populate the fields with data for new procedures")
