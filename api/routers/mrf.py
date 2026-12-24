from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Query, status
from fastapi.responses import JSONResponse
from fastapi.concurrency import run_in_threadpool

from api.dependencies import get_current_user, get_mrf_service
from api.schemas.mrf import MRFIngestURLRequest
from api.services.mrf_service import MRFService

router = APIRouter(prefix="/mrf", tags=["Hospital MRF Ingestion"])


def _require_ingestion_role(user: dict) -> None:
    if user["user_type"] not in ("admin", "hospital"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only administrators and hospitals may manage MRF ingestion.")


@router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_mrf(
    file: UploadFile = File(...),
    hospital_name: str | None = Form(None),
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    _require_ingestion_role(current_user)
    content = await file.read()
    result = await run_in_threadpool(
        svc.ingest_upload,
        file.filename or "hospital_mrf",
        content,
        hospital_name,
        None,
    )
    payload = result.pop("payload")
    result["file"]["record_count"] = 0
    job = await run_in_threadpool(svc.process, result["file"]["id"])
    result["job"] = job
    return result


@router.post("/ingest-url", status_code=status.HTTP_201_CREATED)
async def ingest_mrf_url(
    body: MRFIngestURLRequest,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    _require_ingestion_role(current_user)
    result = await run_in_threadpool(svc.ingest_url, body.source_url, body.hospital_name)
    result.pop("payload", None)
    job = await run_in_threadpool(svc.process, result["file"]["id"])
    result["job"] = job
    return result


@router.get("/files")
def list_mrf_files(
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> list[dict]:
    return svc.list_files()


@router.get("/files/{file_id}")
def get_mrf_file(
    file_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    return svc.get_file(file_id)


@router.post("/{file_id}/process")
def process_mrf(
    file_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    _require_ingestion_role(current_user)
    return svc.process(file_id)


@router.get("/jobs/{job_id}")
def get_mrf_job(
    job_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    return svc.get_job(job_id)


@router.get("/{file_id}/preview")
def preview_mrf(
    file_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> list[dict]:
    return svc.preview(file_id)


@router.get("/{file_id}/quality")
def mrf_quality(
    file_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    return svc.quality(file_id)


@router.get("/{file_id}/errors")
def mrf_errors(
    file_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> list[dict]:
    return svc.errors(file_id)


@router.post("/{file_id}/reprocess")
def reprocess_mrf(
    file_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    _require_ingestion_role(current_user)
    return svc.reprocess(file_id)


@router.get("/analytics")
def mrf_analytics(
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    return svc.analytics()


@router.get("/records")
def search_mrf_records(
    drg: str | None = Query(None),
    hospital: str | None = Query(None),
    payer: str | None = Query(None),
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> list[dict]:
    return svc.search_records(drg=drg, hospital=hospital, payer=payer)


@router.get("/records/{record_id}")
def get_mrf_record(
    record_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> dict:
    return svc.get_record(record_id)


@router.get("/{file_id}/export")
def export_mrf(
    file_id: str,
    current_user: dict = Depends(get_current_user),
    svc: MRFService = Depends(get_mrf_service),
) -> JSONResponse:
    return JSONResponse(content={"records": svc.export_records(file_id)})
