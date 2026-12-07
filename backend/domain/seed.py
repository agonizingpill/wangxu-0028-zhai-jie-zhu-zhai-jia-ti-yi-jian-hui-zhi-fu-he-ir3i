"""Install a fictional elevator exercise and prior aggregate responses."""
PRIOR = {"lower": [(8, 4), (10, 4), (7, 5), (16, 6)],
         "middle": [(12, 7), (9, 6), (11, 8), (15, 12)],
         "upper": [(8, 6), (14, 11), (16, 12), (9, 7)]}

# 旧楼巡查样本：(label, [(巡查日, 是否曾达标), ...])。
# 前 3 栋在两次巡查之间首次达标（区间删失），末栋末次仍未达标（右删失）。
PATROL = [
    ("PATROL-A", [(3, False), (5, True)]),
    ("PATROL-B", [(4, False), (6, True)]),
    ("PATROL-C", [(2, False), (4, True)]),
    ("PATROL-D", [(5, False), (8, False)]),
]


def seed(conn):
    conn.execute(
        "INSERT INTO elevator_canvasses (code,building_label,quorum_pct) VALUES "
        "('HARBOR-06','溪港六号楼意向演练',75) ON CONFLICT DO NOTHING"
    )
    conn.execute(
        "INSERT INTO residential_units (canvass_code,unit_ref,floor_no,use_kind,eligible,verified_by) VALUES "
        "('HARBOR-06','UNIT-H-201',2,'residential',true,'admin'),"
        "('HARBOR-06','UNIT-H-601',6,'residential',true,'admin'),"
        "('HARBOR-06','STORE-H-01',1,'non_residential',false,'admin') ON CONFLICT DO NOTHING"
    )
    with conn.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO previous_canvass_counts (code,floor_band,eligible,confirmed) VALUES (%s,%s,%s,%s) "
            "ON CONFLICT DO NOTHING",
            [(f"HF-{band.upper()}-{index:02}", band, eligible, confirmed)
             for band, totals in PRIOR.items() for index, (eligible, confirmed) in enumerate(totals, 1)],
        )
        for label, inspections in PATROL:
            conn.execute(
                "INSERT INTO patrol_buildings(label) VALUES (%s) ON CONFLICT (label) DO NOTHING",
                (label,),
            )
            cursor.executemany(
                "INSERT INTO building_inspections(building_id,inspection_day,reached) "
                "SELECT id,%s,%s FROM patrol_buildings WHERE label=%s "
                "ON CONFLICT (building_id,inspection_day) DO NOTHING",
                [(day, reached, label) for day, reached in inspections],
            )
