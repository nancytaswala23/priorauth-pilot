import duckdb

conn = duckdb.connect('priorauth.duckdb')

# Add place_of_service column
conn.execute('ALTER TABLE claims ADD COLUMN place_of_service VARCHAR')

# Map procedure codes to place_of_service
mappings = {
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
    99213: None,
    99214: None
}

for proc_code, pos in mappings.items():
    if pos:
        conn.execute(f"UPDATE claims SET place_of_service = '{pos}' WHERE procedure_code = {proc_code}")

conn.commit()
print('place_of_service column added and populated!')
