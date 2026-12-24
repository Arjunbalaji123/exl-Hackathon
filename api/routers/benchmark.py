"""
api/routers/benchmark.py — DRG price benchmarking (read-only).

No login is required: the figures come from public hospital price files and
hospital names are replaced with labels. Nothing here touches the database.
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response

from pricing import service

router = APIRouter(prefix="/benchmark", tags=["DRG Benchmark"])

PayerClass = Literal["commercial", "medicare_advantage", "medicaid"]


def filters(
    payer_class: PayerClass = "commercial",
    payer: Optional[str] = Query(None, max_length=100),
    state: Optional[str] = Query(None, max_length=2),
    size: Optional[Literal["small", "medium", "large"]] = None,
    teaching: Optional[Literal["major", "minor", "none"]] = None,
) -> dict:
    return dict(payer_class=payer_class, payer=payer or None, state=state or None, size=size, teaching=teaching)


def run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except service.DataMissing as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown FY2026 MS-DRG code.") from exc


@router.get("/options")
def get_options():
    """DRGs, payers and peer-group choices for the filter bar."""
    return run(service.options)


@router.get("/drg/{drg}")
def get_drg(drg: str, f: dict = Depends(filters)):
    """Statistics, hospital and payer comparison, and distribution for one DRG."""
    return run(service.drg_detail, drg.zfill(3), **f)


@router.get("/anomalies")
def get_anomalies(
    f: dict = Depends(filters),
    confidence: Optional[Literal["high", "medium", "low"]] = None,
    direction: Optional[Literal["high", "low"]] = None,
    limit: int = Query(50, ge=1, le=500),
):
    """Prices that differ from other hospitals, strongest evidence first."""
    return run(service.anomalies, **f, confidence=confidence, direction=direction, limit=limit)


@router.get("/severity")
def get_severity(payer_class: PayerClass = "commercial", limit: int = Query(50, ge=1, le=500)):
    """Cases where the more severe DRG is priced below the milder one."""
    return run(service.severity_inversions, payer_class, limit)


@router.get("/quality")
def get_quality():
    """What was read from each hospital file and what was set aside, with reasons."""
    return run(service.quality)


@router.get("/export")
def export(drg: Optional[str] = Query(None, max_length=3), f: dict = Depends(filters)):
    """CSV report: one DRG's hospital comparison, or every flagged price when no DRG is given."""
    if drg:
        d = run(service.drg_detail, drg.zfill(3), **f)
        rows, name = [r | {"drg": d["drg"], "title": d["title"]} for r in d["hospitals"]], f"drg-{d['drg']}-benchmark"
    else:
        rows, name = run(service.anomalies, **f, limit=100_000)["items"], "drg-anomalies"
    return Response(service.export_csv(rows), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})
