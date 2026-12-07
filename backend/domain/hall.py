"""旧楼巡查证据、议事厅达标日估计与档位预订。

巡查只回答"截至巡查当天有没有达过标"，因此每栋旧楼给出的是
区间删失 (L, R] 或右删失 (L, None) 观测；晚到的巡查按巡查日补回原楼，
补录后未订建议失效，需要重算才能订场。
"""
from datetime import date
from hashlib import sha256
import json

from pydantic import BaseModel, Field
from psycopg.types.json import Jsonb

from core.errors import DomainError
from domain.hall_stats import DomainStatsError, recommend
from domain.roster import Ref, canvass


class BuildingInput(BaseModel):
    label: Ref
    note: str | None = Field(default=None, max_length=200)


class InspectionInput(BaseModel):
    inspection_day: int = Field(ge=1, le=3650)
    reached: bool


class HallTargetInput(BaseModel):
    open_date: date


class BookingInput(BaseModel):
    recommendation_id: int = Field(gt=0)
    slot_day: int = Field(ge=1, le=3650)
    slot_kind: str = Field(pattern="^(morning|evening)$")


# ---------- 旧楼与巡查证据 ----------

def create_building(conn, body):
    return conn.execute(
        "INSERT INTO patrol_buildings(label,note) VALUES (%s,%s) RETURNING *",
        (body.label, body.note),
    ).fetchone()


def _building(conn, building_id, *, lock=False):
    row = conn.execute(
        "SELECT * FROM patrol_buildings WHERE id=%s" + (" FOR UPDATE" if lock else ""),
        (building_id,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "Patrol building not found")
    return row


def add_inspection(conn, building_id, body):
    _building(conn, building_id, lock=True)
    rows = conn.execute(
        "SELECT inspection_day,reached FROM building_inspections WHERE building_id=%s ORDER BY inspection_day",
        (building_id,),
    ).fetchall()
    by_day = {row["inspection_day"]: row["reached"] for row in rows}
    if body.inspection_day in by_day:
        raise DomainError(409, "该巡查日已登记，同一栋楼同一天只能补一条记录")

    # 一旦达过标，后续巡查不可能再变回未达标；"截至当天"状态必须单调。
    prior_reached = any(reached for day, reached in by_day.items() if day < body.inspection_day)
    later_reached = any(reached for day, reached in by_day.items() if day > body.inspection_day)
    if body.reached and later_reached:
        raise DomainError(422, "晚到的补录不能早于已记录的首次达标")
    if not body.reached and prior_reached:
        raise DomainError(422, "已达标楼栋的后续巡查必须仍记录为已达标")

    row = conn.execute(
        "INSERT INTO building_inspections(building_id,inspection_day,reached) "
        "VALUES (%s,%s,%s) RETURNING *",
        (building_id, body.inspection_day, body.reached),
    ).fetchone()
    # 新证据（含晚到补录）使所有未订建议失效；已订单据不受影响。
    conn.execute("UPDATE hall_recommendations SET status='superseded' WHERE status='active'")
    return row


def list_evidence(conn):
    buildings = conn.execute(
        "SELECT b.id,b.label,b.note,"
        "COALESCE(jsonb_agg(jsonb_build_object("
        "'inspection_day',i.inspection_day,'reached',i.reached,'recorded_at',i.recorded_at) "
        "ORDER BY i.inspection_day) FILTER (WHERE i.id IS NOT NULL),'[]') AS inspections "
        "FROM patrol_buildings b LEFT JOIN building_inspections i ON i.building_id=b.id "
        "GROUP BY b.id ORDER BY b.id"
    ).fetchall()
    samples = []
    for building in buildings:
        inspections = building["inspections"]
        if not inspections:
            continue
        first_reach = next((row["inspection_day"] for row in inspections if row["reached"]), None)
        if first_reach is None:
            # 末次仍未达标 -> 右删失，删失点为末次巡查日。
            samples.append((inspections[-1]["inspection_day"], None))
        else:
            # 首次达标落在"上一次巡查之后、本次巡查当天" -> 区间 (L, R]；
            # 没有更早巡查（首巡即达）时 L=0。
            prior = [row["inspection_day"] for row in inspections
                     if row["inspection_day"] < first_reach]
            left = max(prior) if prior else 0
            if left >= first_reach:
                raise DomainError(409, f"楼栋 {building['label']} 的巡查记录无法构成有效区间")
            samples.append((left, first_reach))
    return buildings, samples


def evidence_digest(samples):
    payload = json.dumps(samples, sort_keys=True)
    return sha256(payload.encode()).hexdigest()


# ---------- 新楼开访与建议 ----------

def register_target(conn, code, body):
    canvass(conn, code)
    return conn.execute(
        "INSERT INTO hall_targets(canvass_code,open_date) VALUES (%s,%s) "
        "ON CONFLICT (canvass_code) DO UPDATE SET open_date=EXCLUDED.open_date "
        "RETURNING *",
        (code, body.open_date),
    ).fetchone()


def _target(conn, code):
    row = conn.execute("SELECT * FROM hall_targets WHERE canvass_code=%s", (code,)).fetchone()
    if row is None:
        raise DomainError(404, "先登记该新楼的开访日，才能估算议事厅档位")
    return row


def build_recommendation(conn, code):
    target = _target(conn, code)
    _buildings, samples = list_evidence(conn)
    if not samples:
        raise DomainError(409, "至少要有一栋旧楼的巡查记录，才能估计首次达标天数")
    digest = evidence_digest(samples)
    try:
        model = recommend(samples)
    except DomainStatsError as exc:
        raise DomainError(409, str(exc)) from None

    # 同一份证据只保留一份 active 建议；重算前先作废旧建议。
    conn.execute(
        "UPDATE hall_recommendations SET status='superseded' "
        "WHERE canvass_code=%s AND status='active'", (code,),
    )
    row = conn.execute(
        "INSERT INTO hall_recommendations(canvass_code,evidence_digest,sample_size,model) "
        "VALUES (%s,%s,%s,%s) RETURNING *",
        (code, digest, len(samples), Jsonb(model)),
    ).fetchone()
    row["open_date"] = target["open_date"]
    return row


def get_recommendation(conn, code, recommendation_id):
    row = conn.execute(
        "SELECT * FROM hall_recommendations WHERE canvass_code=%s AND id=%s",
        (code, recommendation_id),
    ).fetchone()
    if row is None:
        raise DomainError(404, "议事厅建议不存在")
    target = conn.execute(
        "SELECT open_date FROM hall_targets WHERE canvass_code=%s", (code,),
    ).fetchone()
    if target:
        row["open_date"] = target["open_date"]
    return row


# ---------- 预订 ----------

def book_slot(conn, code, body, actor):
    canvass(conn, code)
    target = _target(conn, code)
    if conn.execute(
        "SELECT 1 FROM hall_bookings WHERE canvass_code=%s", (code,),
    ).fetchone():
        raise DomainError(409, "该新楼已有预订，一登一订")

    rec = conn.execute(
        "SELECT * FROM hall_recommendations WHERE canvass_code=%s AND id=%s FOR UPDATE",
        (code, body.recommendation_id),
    ).fetchone()
    if rec is None:
        raise DomainError(404, "议事厅建议不存在")
    if rec["status"] == "superseded":
        raise DomainError(409, "该建议已因巡查补录失效，请重算后再订场")
    if rec["status"] == "booked":
        raise DomainError(409, "该建议已用于预订")

    slot = next((item for item in rec["model"]["schedule"]
                 if item["day"] == body.slot_day and item["slot"] == body.slot_kind), None)
    if slot is None:
        raise DomainError(422, "所选档位超出建议覆盖范围，请重算并在范围内选档")

    booking = conn.execute(
        "INSERT INTO hall_bookings(canvass_code,recommendation_id,slot_day,slot_kind,"
        "reach_probability,expected_wait_days,evidence_digest,booked_by) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
        (code, rec["id"], body.slot_day, body.slot_kind,
         slot["reach_probability"], slot["expected_wait_days"],
         rec["evidence_digest"], actor),
    ).fetchone()
    conn.execute(
        "UPDATE hall_recommendations SET status='booked' WHERE id=%s", (rec["id"],),
    )
    booking["open_date"] = target["open_date"]
    return booking


def current_booking(conn, code):
    row = conn.execute(
        "SELECT * FROM hall_bookings WHERE canvass_code=%s", (code,),
    ).fetchone()
    if row is None:
        raise DomainError(404, "该新楼尚无预订")
    target = conn.execute(
        "SELECT open_date FROM hall_targets WHERE canvass_code=%s", (code,),
    ).fetchone()
    if target:
        row["open_date"] = target["open_date"]
    return row
