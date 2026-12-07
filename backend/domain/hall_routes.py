"""议事厅档位：旧楼巡查证据、达标日建议与预订接口。"""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain.hall import (
    BookingInput,
    BuildingInput,
    HallTargetInput,
    InspectionInput,
    add_inspection,
    book_slot,
    build_recommendation,
    create_building,
    current_booking,
    get_recommendation,
    list_evidence,
    register_target,
)

router = APIRouter(tags=["Hall booking"])


@router.post("/patrol-buildings", status_code=201)
def add_building(body: BuildingInput, _actor=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return create_building(conn, body)


@router.get("/patrol-buildings")
def evidence(_actor=Depends(allow())):
    with transaction() as conn:
        buildings, samples = list_evidence(conn)
        return {"buildings": buildings, "interval_samples": samples}


@router.post("/patrol-buildings/{building_id}/inspections", status_code=201)
def inspect(building_id: int, body: InspectionInput, _actor=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return add_inspection(conn, building_id, body)


@router.put("/canvasses/{code}/hall-target", status_code=200)
def target(code: str, body: HallTargetInput, _actor=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return register_target(conn, code, body)


@router.post("/canvasses/{code}/hall-recommendations", status_code=201)
def recommend_slot(code: str, _actor=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return build_recommendation(conn, code)


@router.get("/canvasses/{code}/hall-recommendations/{recommendation_id}")
def read_recommendation(code: str, recommendation_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        return get_recommendation(conn, code, recommendation_id)


@router.post("/canvasses/{code}/hall-bookings", status_code=201)
def book(code: str, body: BookingInput, actor=Depends(allow("admin", "operator"))):
    with transaction() as conn:
        return book_slot(conn, code, body, actor["username"])


@router.get("/canvasses/{code}/hall-booking")
def read_booking(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return current_booking(conn, code)
