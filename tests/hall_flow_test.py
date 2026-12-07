"""用内存 fake 连接端到端验证 domain/hall.py 的业务规则（无需 PostgreSQL）。

运行：python /workspace/tests/hall_flow_test.py
"""
import sys
from datetime import date

sys.path.insert(0, "/workspace/backend")

from core.errors import DomainError  # noqa: E402
from domain import hall  # noqa: E402


class Result:
    def __init__(self, rows):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows


class FakeConn:
    """实现 hall.py 用到的 psycopg 连接子集，数据存于内存字典。"""

    def __init__(self):
        self.buildings = {}          # id -> dict
        self.inspections = {}        # id -> dict
        self.canvasses = {"HARBOR-06": {"code": "HARBOR-06"}}
        self.targets = {}            # canvass_code -> dict
        self.recommendations = {}    # id -> dict
        self.bookings = {}           # id -> dict
        self._bseq = self._iseq = self._rseq = self._bkseq = 0

    def execute(self, sql, params=None):
        params = params or ()
        compact = " ".join(sql.split())

        if compact.startswith("INSERT INTO patrol_buildings"):
            self._bseq += 1
            row = {"id": self._bseq, "label": params[0], "note": params[1]}
            self.buildings[self._bseq] = row
            return Result([row])

        if "FROM patrol_buildings WHERE id" in compact:
            return Result([self.buildings.get(params[0])] if params[0] in self.buildings else [])

        if "FROM building_inspections WHERE building_id" in compact and "GROUP BY" not in compact:
            bid = params[0]
            rows = [r for r in self.inspections.values() if r["building_id"] == bid]
            return Result(sorted(rows, key=lambda r: r["inspection_day"]))

        if compact.startswith("INSERT INTO building_inspections"):
            self._iseq += 1
            row = {"id": self._iseq, "building_id": params[0],
                   "inspection_day": params[1], "reached": params[2],
                   "recorded_at": "t0"}
            self.inspections[self._iseq] = row
            return Result([row])

        if compact.startswith("UPDATE hall_recommendations SET status='superseded' WHERE status='active'"):
            for rec in self.recommendations.values():
                if rec["status"] == "active":
                    rec["status"] = "superseded"
            return Result([])

        if "FROM patrol_buildings b LEFT JOIN building_inspections" in compact:
            out = []
            for bid, building in sorted(self.buildings.items()):
                insp = [{"inspection_day": r["inspection_day"], "reached": r["reached"],
                         "recorded_at": r["recorded_at"]}
                        for r in self.inspections.values() if r["building_id"] == bid]
                out.append({"id": bid, "label": building["label"], "note": building["note"],
                            "inspections": sorted(insp, key=lambda r: r["inspection_day"])})
            return Result(out)

        if "FROM elevator_canvasses WHERE code" in compact:
            return Result([self.canvasses[params[0]]] if params[0] in self.canvasses else [])

        if compact.startswith("INSERT INTO hall_targets"):
            row = {"canvass_code": params[0], "open_date": params[1]}
            self.targets[params[0]] = row
            return Result([row])

        if "FROM hall_targets WHERE canvass_code" in compact:
            return Result([self.targets[params[0]]] if params[0] in self.targets else [])

        if "UPDATE hall_recommendations SET status='superseded'" in compact:
            for rec in self.recommendations.values():
                if rec["canvass_code"] == params[0] and rec["status"] == "active":
                    rec["status"] = "superseded"
            return Result([])

        if compact.startswith("INSERT INTO hall_recommendations"):
            self._rseq += 1
            row = {"id": self._rseq, "canvass_code": params[0], "evidence_digest": params[1],
                   "sample_size": params[2], "status": "active",
                   "model": params[3].obj if hasattr(params[3], "obj") else params[3],
                   "created_at": "t0"}
            self.recommendations[self._rseq] = row
            return Result([row])

        if "FROM hall_recommendations WHERE canvass_code" in compact and "FOR UPDATE" in compact:
            rec = self.recommendations.get(params[1])
            return Result([rec] if rec and rec["canvass_code"] == params[0] else [])

        if "FROM hall_recommendations WHERE canvass_code" in compact:
            rec = self.recommendations.get(params[1])
            return Result([rec] if rec and rec["canvass_code"] == params[0] else [])

        if "SELECT 1 FROM hall_bookings WHERE canvass_code" in compact:
            return Result([1] if any(b["canvass_code"] == params[0] for b in self.bookings.values()) else [])

        if compact.startswith("INSERT INTO hall_bookings"):
            self._bkseq += 1
            row = {"id": self._bkseq, "canvass_code": params[0], "recommendation_id": params[1],
                   "slot_day": params[2], "slot_kind": params[3], "reach_probability": params[4],
                   "expected_wait_days": params[5], "evidence_digest": params[6],
                   "booked_by": params[7], "booked_at": "t0"}
            self.bookings[self._bkseq] = row
            return Result([row])

        if "UPDATE hall_recommendations SET status='booked'" in compact:
            self.recommendations[params[0]]["status"] = "booked"
            return Result([])

        if "FROM hall_bookings WHERE canvass_code" in compact:
            rows = [b for b in self.bookings.values() if b["canvass_code"] == params[0]]
            return Result(rows)

        raise AssertionError(f"未模拟的 SQL: {compact}")


def expect_error(status, fn, *args):
    try:
        fn(*args)
    except DomainError as exc:
        assert exc.status == status, f"想要 {status}，得到 {exc.status}: {exc.detail}"
        return exc
    raise AssertionError("应当抛出 DomainError")


def run():
    conn = FakeConn()

    # 两栋旧楼：B1 在第5天首达（区间 (3,5]），B2 末次第7天仍未达标（右删失）。
    b1 = hall.create_building(conn, hall.BuildingInput(label="BLD-001"))
    b2 = hall.create_building(conn, hall.BuildingInput(label="BLD-002"))
    hall.add_inspection(conn, b1["id"], hall.InspectionInput(inspection_day=3, reached=False))
    hall.add_inspection(conn, b1["id"], hall.InspectionInput(inspection_day=5, reached=True))
    hall.add_inspection(conn, b2["id"], hall.InspectionInput(inspection_day=7, reached=False))

    _buildings, samples = hall.list_evidence(conn)
    assert (3, 5) in samples and (7, None) in samples, samples

    # 未登记开访日不能估算。
    expect_error(404, hall.build_recommendation, conn, "HARBOR-06")
    hall.register_target(conn, "HARBOR-06", hall.HallTargetInput(open_date=date(2026, 12, 7)))

    rec1 = hall.build_recommendation(conn, "HARBOR-06")
    assert rec1["status"] == "active"
    assert rec1["sample_size"] == 2
    selected = rec1["model"]["selected"]
    # 接口给出两档概率：选中日的早/晚档都在 schedule 里。
    day_slots = [s for s in rec1["model"]["schedule"] if s["day"] == selected["day"]]
    assert {s["slot"] for s in day_slots} == {"morning", "evening"}

    # 晚到的巡查按巡查日补回原楼：B2 补一条更早的第4天未达标，不改变其右删失性质。
    hall.add_inspection(conn, b2["id"], hall.InspectionInput(inspection_day=4, reached=False))
    # 补录后未订建议失效。
    assert conn.recommendations[rec1["id"]]["status"] == "superseded"
    # 失效建议不能订场，必须重算。
    bad = hall.BookingInput(recommendation_id=rec1["id"],
                            slot_day=selected["day"], slot_kind=selected["slot"])
    expect_error(409, hall.book_slot, conn, "HARBOR-06", bad, "operator")

    rec2 = hall.build_recommendation(conn, "HARBOR-06")
    assert rec2["status"] == "active" and rec2["id"] != rec1["id"]
    pick = rec2["model"]["selected"]
    booking_body = hall.BookingInput(recommendation_id=rec2["id"],
                                     slot_day=pick["day"], slot_kind=pick["slot"])
    booking = hall.book_slot(conn, "HARBOR-06", booking_body, "operator")
    assert booking["slot_day"] == pick["day"]
    assert booking["reach_probability"] == pick["reach_probability"]
    assert booking["booked_by"] == "operator"
    assert conn.recommendations[rec2["id"]]["status"] == "booked"

    # 已订后再补录巡查：原单的日期和把握照原单查，不被重算改动。
    hall.add_inspection(conn, b2["id"], hall.InspectionInput(inspection_day=9, reached=False))
    kept = hall.current_booking(conn, "HARBOR-06")
    assert kept["id"] == booking["id"]
    assert kept["slot_day"] == booking["slot_day"]
    assert kept["reach_probability"] == booking["reach_probability"]
    # 一栋楼只能有一张订单。
    rec3 = hall.build_recommendation(conn, "HARBOR-06")
    again = hall.BookingInput(recommendation_id=rec3["id"], slot_day=1, slot_kind="morning")
    expect_error(409, hall.book_slot, conn, "HARBOR-06", again, "operator")

    # 单调性校验：已达标楼补一条更晚的"未达标"应被拒绝。
    expect_error(422, hall.add_inspection, conn, b1["id"],
                 hall.InspectionInput(inspection_day=6, reached=False))
    # 同一天重复登记应被拒绝。
    expect_error(409, hall.add_inspection, conn, b1["id"],
                 hall.InspectionInput(inspection_day=5, reached=True))

    # 首巡即达标（第1天）：区间应为 (0,1]，不能误判为非法区间。
    b3 = hall.create_building(conn, hall.BuildingInput(label="BLD-003"))
    hall.add_inspection(conn, b3["id"], hall.InspectionInput(inspection_day=1, reached=True))
    _, samples3 = hall.list_evidence(conn)
    assert (0, 1) in samples3, samples3

    print("PASS hall 端到端流程（补录失效、重算、预订、原单不变、单调校验、一登一订、首巡即达）")


if __name__ == "__main__":
    run()
