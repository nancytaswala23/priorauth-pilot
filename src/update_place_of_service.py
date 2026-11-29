import duckdb

conn = duckdb.connect('priorauth.duckdb')

try:
    conn.execute("ALTER TABLE claims ADD COLUMN place_of_service VARCHAR")
    print("✅ Added place_of_service column")
except Exception as e:
    print(f"⚠️ Column might already exist: {e}")

updates = {
    72148: 'outpatient_imaging',
    72149: 'outpatient_imaging',
    72158: 'outpatient_imaging',
    72141: 'outpatient_imaging',
    73721: 'outpatient_imaging',
    70551: 'outpatient_imaging',
    70553: 'outpatient_imaging',
    62323: 'ambulatory_surgery_center',
    64483: 'ambulatory_surgery_center',
    27447: 'inpatient',
    95806: 'home',
    95810: 'hospital_outpatient',
    95811: 'hospital_outpatient',
}

for code, location in updates.items():
    conn.execute(f"UPDATE claims SET place_of_service = '{location}' WHERE procedure_code = {code}")
    print(f"✅ Procedure {code} -> {location}")

conn.close()
print("✅ Done!")
