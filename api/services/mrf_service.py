from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import re
import time
import uuid
import zipfile
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from fastapi import HTTPException, status

MAX_MRF_SIZE = 250 * 1024 * 1024
MAX_DOWNLOAD_SIZE = 500 * 1024 * 1024


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def clean_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def normalize_hospital(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    text = re.sub(r"\s+", " ", value).strip()
    replacements = [
        (r"\bHOSPITAL\b", "Hospital"),
        (r"\bHOSP\.", "Hospital"),
        (r"\bGENERAL\b", "General"),
    ]
    for pattern, replacement in replacements:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text


def normalize_payer(value: Optional[str]) -> Optional[str]:
    value = clean_text(value)
    if not value:
        return None
    compact = re.sub(r"[^a-z0-9]", "", value.lower())
    aliases = {
        "uhc": "UnitedHealthcare",
        "unitedhealth": "UnitedHealthcare",
        "unitedhealthcare": "UnitedHealthcare",
        "aetna": "Aetna",
        "bcbs": "Blue Cross Blue Shield",
        "bluecrossblueshield": "Blue Cross Blue Shield",
        "cigna": "Cigna",
        "humana": "Humana",
    }
    return aliases.get(compact, re.sub(r"\s+", " ", value).strip())


def parse_decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace("$", "").replace(",", "")
    if text in ("", "-1", "N/A", "NA", "null"):
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


class MRFService:
    _memory_files: dict[str, dict] = {}
    _memory_jobs: dict[str, dict] = {}
    _memory_records: dict[str, list[dict]] = {}
    _memory_payloads: dict[str, bytes] = {}

    def __init__(self, db: Any) -> None:
        self.db = db

    def ingest_upload(self, filename: str, content: bytes, hospital_name: Optional[str], source_url: Optional[str] = None) -> dict:
        if len(content) > MAX_MRF_SIZE:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "MRF exceeds the 250 MB upload limit.")
        self._current_upload_content = content
        file_hash = hashlib.sha256(content).hexdigest()
        existing = self._db_find_file_by_hash(file_hash)
        if existing:
            raise HTTPException(status.HTTP_409_CONFLICT, "This MRF file was already imported.")

        file_type, payload = classify_and_extract(filename, content)
        metadata = extract_metadata(payload, filename, hospital_name)
        file_id = f"MRF-{uuid.uuid4().hex[:12]}"
        record = {
            "id": file_id,
            "file_name": filename,
            "file_type": file_type,
            "hospital_name": normalize_hospital(metadata["hospital_name"]),
            "schema_version": metadata["schema_version"],
            "source_type": "PUBLIC_URL" if source_url else "MANUAL_UPLOAD",
            "source_url": source_url,
            "file_hash": file_hash,
            "file_size": len(content),
            "record_count": 0,
            "processing_status": "DETECTED",
            "created_at": utcnow(),
            "raw_payload": content,
        }
        self._db_insert_file(record)
        job = self._create_job(file_id)
        return {"file": record, "job": job, "payload": payload}

    def ingest_url(self, source_url: str, hospital_name: Optional[str] = None) -> dict:
        parsed = urlparse(source_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Only public HTTP(S) MRF URLs are supported.")
        try:
            request = Request(source_url, headers={"User-Agent": "MediVerify-MRF-Ingestion/1.0"})
            with urlopen(request, timeout=30) as response:
                content = response.read(MAX_DOWNLOAD_SIZE + 1)
        except Exception as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Unable to download MRF URL: {exc}") from exc
        if len(content) > MAX_DOWNLOAD_SIZE:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "MRF download exceeds the 500 MB limit.")
        filename = os.path.basename(parsed.path) or "hospital_mrf.json"
        return self.ingest_upload(filename, content, hospital_name, source_url)

    def process(self, file_id: str) -> dict:
        file_record = self._db_find_file(file_id)
        if not file_record:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "MRF file not found.")

        job = self._db_find_job_for_file(file_id)
        if not job:
            job = self._create_job(file_id)
        job["status"] = "PROCESSING"
        job["progress"] = 10
        job["message"] = "Parsing source file"
        self._db_update_job(job)

        file_record["processing_status"] = "PROCESSING"
        self._db_update_file(file_record)
        content = self._db_get_file_content(file_id)
        if content is None:
            content = self._memory_payloads.get(file_id) if hasattr(self, "_memory_payloads") else None
        if content is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "The original MRF payload is unavailable for reprocessing.")

        file_type, payload = classify_and_extract(file_record["file_name"], content)
        normalized, quality = parse_and_normalize(payload, file_record, file_type)

        job["progress"] = 85
        job["records_processed"] = len(normalized)
        job["records_normalized"] = sum(1 for r in normalized if r["validation_status"] != "REJECTED")
        job["errors"] = len([e for r in normalized for e in r["errors"]])
        job["warnings"] = len([w for r in normalized for w in r["warnings"]])
        job["status"] = "COMPLETED"
        job["progress"] = 100
        job["message"] = "Ingestion completed"
        job["completed_at"] = utcnow()
        file_record["processing_status"] = "COMPLETED"
        file_record["record_count"] = len(normalized)
        self._db_save_records(file_id, normalized)
        self._db_save_quality(file_id, quality)
        self._db_update_job(job)
        self._db_update_file(file_record)
        return job

    def list_files(self) -> list[dict]:
        return self._db_list_files()

    def get_file(self, file_id: str) -> dict:
        record = self._db_find_file(file_id)
        if not record:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "MRF file not found.")
        return record

    def get_job(self, job_id: str) -> dict:
        if hasattr(self.db, "find_mrf_job"):
            job = self.db.find_mrf_job(job_id)
        else:
            job = MRFService._memory_jobs.get(job_id)
        if not job:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "MRF ingestion job not found.")
        return job

    def preview(self, file_id: str) -> list[dict]:
        return self._db_list_records(file_id)[:100]

    def quality(self, file_id: str) -> dict:
        result = self._db_get_quality(file_id)
        if result:
            return result
        records = self._db_list_records(file_id)
        return build_quality(file_id, records)

    def errors(self, file_id: str) -> list[dict]:
        records = self._db_list_records(file_id)
        output = []
        for record in records:
            for error in record.get("errors", []):
                output.append({"record_id": record["id"], "category": "ERROR", "code": error, "original_value": record.get("original_record")})
            for warning in record.get("warnings", []):
                output.append({"record_id": record["id"], "category": "WARNING", "code": warning, "original_value": record.get("original_record")})
        return output

    def reprocess(self, file_id: str) -> dict:
        return self.process(file_id)

    def search_records(self, drg: str | None = None, hospital: str | None = None, payer: str | None = None) -> list[dict]:
        records = self._db_list_all_records()
        if drg:
            records = [r for r in records if drg.lower() in str(r.get("drg_code", "")).lower()]
        if hospital:
            records = [r for r in records if hospital.lower() in str(r.get("hospital_name", "")).lower()]
        if payer:
            records = [r for r in records if payer.lower() in str(r.get("payer_name", "")).lower()]
        return records[:500]

    def get_record(self, record_id: str) -> dict:
        record = self._db_find_record(record_id)
        if not record:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Pricing record not found.")
        return record

    def export_records(self, file_id: str) -> list[dict]:
        return self._db_list_records(file_id)

    def analytics(self) -> dict:
        files = self._db_list_files()
        records = self._db_list_all_records()
        return {
            "total_hospitals": len({f.get("hospital_name") for f in files if f.get("hospital_name")}),
            "total_files": len(files),
            "total_records": len(records),
            "normalized_records": len(records),
            "valid_records": sum(r["validation_status"] == "VALID" for r in records),
            "rejected_records": sum(r["validation_status"] == "REJECTED" for r in records),
            "processing_failures": sum(f["processing_status"] == "FAILED" for f in files),
        }

    def _create_job(self, file_id: str) -> dict:
        job = {
            "id": f"JOB-{uuid.uuid4().hex[:12]}",
            "mrf_file_id": file_id,
            "status": "QUEUED",
            "progress": 0,
            "records_processed": 0,
            "records_normalized": 0,
            "errors": 0,
            "warnings": 0,
            "message": "Waiting for processing",
            "started_at": utcnow(),
            "completed_at": None,
        }
        self._db_insert_job(job)
        return job

    def _db_insert_file(self, record: dict) -> None:
        if hasattr(self.db, "insert_mrf_file"):
            self.db.insert_mrf_file(record)
        else:
            MRFService._memory_files[record["id"]] = record
            MRFService._memory_payloads[record["id"]] = getattr(self, "_current_upload_content", b"")

    def _db_find_file_by_hash(self, file_hash: str) -> dict | None:
        if hasattr(self.db, "find_mrf_file_by_hash"):
            return self.db.find_mrf_file_by_hash(file_hash)
        return next((f for f in MRFService._memory_files.values() if f["file_hash"] == file_hash), None)

    def _db_find_file(self, file_id: str) -> dict | None:
        if hasattr(self.db, "find_mrf_file"):
            return self.db.find_mrf_file(file_id)
        return MRFService._memory_files.get(file_id)

    def _db_update_file(self, record: dict) -> None:
        if hasattr(self.db, "update_mrf_file"):
            self.db.update_mrf_file(record)
        else:
            MRFService._memory_files[record["id"]] = record

    def _db_list_files(self) -> list[dict]:
        if hasattr(self.db, "list_mrf_files"):
            return self.db.list_mrf_files()
        return list(MRFService._memory_files.values())

    def _db_insert_job(self, job: dict) -> None:
        if hasattr(self.db, "insert_mrf_job"):
            self.db.insert_mrf_job(job)
        else:
            MRFService._memory_jobs[job["id"]] = job

    def _db_find_job_for_file(self, file_id: str) -> dict | None:
        if hasattr(self.db, "find_mrf_job_for_file"):
            return self.db.find_mrf_job_for_file(file_id)
        return next((j for j in MRFService._memory_jobs.values() if j["mrf_file_id"] == file_id), None)

    def _db_update_job(self, job: dict) -> None:
        if hasattr(self.db, "update_mrf_job"):
            self.db.update_mrf_job(job)
        else:
            MRFService._memory_jobs[job["id"]] = job

    def _db_get_file_content(self, file_id: str) -> bytes | None:
        if hasattr(self.db, "get_mrf_file_content"):
            return self.db.get_mrf_file_content(file_id)
        return getattr(self, "_memory_payloads", {}).get(file_id)

    def _db_save_records(self, file_id: str, records: list[dict]) -> None:
        if hasattr(self.db, "save_mrf_records"):
            self.db.save_mrf_records(file_id, records)
        else:
            MRFService._memory_records[file_id] = records

    def _db_save_quality(self, file_id: str, quality: dict) -> None:
        if hasattr(self.db, "save_mrf_quality"):
            self.db.save_mrf_quality(file_id, quality)
        else:
            MRFService._memory_quality = getattr(MRFService, "_memory_quality", {})
            MRFService._memory_quality[file_id] = quality

    def _db_list_records(self, file_id: str) -> list[dict]:
        if hasattr(self.db, "list_mrf_records"):
            return self.db.list_mrf_records(file_id)
        return MRFService._memory_records.get(file_id, [])

    def _db_list_all_records(self) -> list[dict]:
        if hasattr(self.db, "list_all_mrf_records"):
            return self.db.list_all_mrf_records()
        return [r for records in MRFService._memory_records.values() for r in records]

    def _db_find_record(self, record_id: str) -> dict | None:
        if hasattr(self.db, "find_mrf_record"):
            return self.db.find_mrf_record(record_id)
        return next((r for records in MRFService._memory_records.values() for r in records if r["id"] == record_id), None)

    def _db_get_quality(self, file_id: str) -> dict | None:
        if hasattr(self.db, "get_mrf_quality"):
            return self.db.get_mrf_quality(file_id)
        return getattr(MRFService, "_memory_quality", {}).get(file_id)


def classify_and_extract(filename: str, content: bytes) -> tuple[str, Any]:
    lower = filename.lower()
    data = content

    if lower.endswith(".zip") or content.startswith(b"PK\x03\x04"):
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            candidates = [
                name for name in archive.namelist()
                if not name.endswith("/") and name.lower().endswith((".json", ".csv"))
            ]
            if not candidates:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "ZIP archive does not contain a supported JSON or CSV MRF.")
            name = candidates[0]
            data = archive.read(name)
            lower = name.lower()
    elif lower.endswith(".gz") or content.startswith(b"\x1f\x8b"):
        data = gzip.decompress(content)
        lower = lower[:-3] if lower.endswith(".gz") else lower

    if lower.endswith(".json") or data.lstrip().startswith((b"{", b"[")):
        try:
            return "JSON", json.loads(data.decode("utf-8-sig"))
        except json.JSONDecodeError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Malformed JSON MRF: {exc.msg}") from exc

    if lower.endswith(".csv") or b"," in data[:4096]:
        try:
            text = data.decode("utf-8-sig")
            sample = text[:4096]
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            reader = csv.DictReader(io.StringIO(text), dialect=dialect)
            rows = [dict(row) for row in reader]
            return "CSV", rows
        except csv.Error as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Malformed CSV MRF: {exc}") from exc

    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unsupported MRF format. Supported formats are JSON, CSV, ZIP, and GZIP.")


def extract_metadata(payload: Any, filename: str, hospital_name: Optional[str]) -> dict:
    result = {"hospital_name": hospital_name, "schema_version": None}
    if isinstance(payload, dict):
        result["hospital_name"] = (
            clean_text(payload.get("hospital_name"))
            or clean_text(payload.get("hospital"))
            or clean_text((payload.get("hospital") or {}).get("name") if isinstance(payload.get("hospital"), dict) else None)
            or hospital_name
        )
        result["schema_version"] = (
            clean_text(payload.get("schema_version"))
            or clean_text(payload.get("version"))
            or clean_text(payload.get("data_dictionary_version"))
        )
    elif isinstance(payload, list) and payload:
        first = payload[0] if isinstance(payload[0], dict) else {}
        result["hospital_name"] = (
            clean_text(first.get("hospital_name"))
            or clean_text(first.get("hospital"))
            or hospital_name
        )
    return result


def find_key(record: dict, names: Iterable[str]) -> Any:
    lower = {str(k).lower().replace("-", "_").replace(" ", "_"): v for k, v in record.items()}
    for name in names:
        key = name.lower().replace("-", "_").replace(" ", "_")
        if key in lower:
            return lower[key]
    return None


def normalize_setting(value: Any) -> str:
    text = clean_text(value)
    if not text:
        return "UNKNOWN"
    compact = re.sub(r"[^a-z]", "", text.lower())
    if "inpatient" in compact:
        return "INPATIENT"
    if "outpatient" in compact:
        return "OUTPATIENT"
    if compact in ("both", "all"):
        return "BOTH"
    return "UNKNOWN"


def is_drg_code(code_type: Optional[str]) -> bool:
    if not code_type:
        return False
    compact = re.sub(r"[^a-z]", "", code_type.lower())
    return "drg" in compact


def cms_json_records(payload: dict, file_record: dict) -> list[dict]:
    records: list[dict] = []
    hospital = normalize_hospital(
        clean_text(payload.get("hospital_name"))
        or clean_text(payload.get("hospital"))
        or file_record.get("hospital_name")
    )

    def add_record(original: dict, context: dict, payer: Any = None, plan: Any = None) -> None:
        code = find_key(original, ("billing_code", "code", "service_code"))
        code_type = find_key(original, ("billing_code_type", "code_type"))
        description = find_key(original, ("description", "service_description", "billing_description"))
        if not code:
            code = find_key(context, ("billing_code", "code", "service_code"))
        if not code_type:
            code_type = find_key(context, ("billing_code_type", "code_type"))
        if not description:
            description = find_key(context, ("description", "service_description"))

        price_fields = [
            ("gross_charge", "gross_charge", "gross"),
            ("discounted_cash", "discounted_cash", "discounted_cash"),
            ("minimum_negotiated_charge", "minimum_negotiated_charge", "minimum"),
            ("maximum_negotiated_charge", "maximum_negotiated_charge", "maximum"),
            ("negotiated_dollar", "payer_negotiated", "dollar"),
            ("negotiated_amount", "payer_negotiated", "dollar"),
        ]
        found = False
        for key, price_type, representation in price_fields:
            value = find_key(original, (key,))
            if value is None:
                continue
            amount = parse_decimal(value)
            if amount is not None:
                records.append(make_record(
                    hospital, payer, plan, code, code_type, description, original,
                    price_type, representation, amount=amount,
                    setting=find_key(original, ("setting", "service_setting")),
                ))
                found = True

        pct = find_key(original, ("percentage", "negotiated_percentage"))
        if pct is not None:
            percentage = parse_decimal(pct)
            if percentage is not None:
                records.append(make_record(
                    hospital, payer, plan, code, code_type, description, original,
                    "payer_negotiated", "percentage", percentage=percentage,
                    setting=find_key(original, ("setting", "service_setting")),
                ))
                found = True

        algorithm = find_key(original, ("algorithm", "negotiated_algorithm", "methodology"))
        if clean_text(algorithm):
            records.append(make_record(
                hospital, payer, plan, code, code_type, description, original,
                "payer_negotiated", "algorithm", algorithm=clean_text(algorithm),
                setting=find_key(original, ("setting", "service_setting")),
            ))
            found = True

        if not found:
            records.append(make_record(
                hospital, payer, plan, code, code_type, description, original,
                "unknown", "unknown",
                setting=find_key(original, ("setting", "service_setting")),
            ))

    def walk(obj: Any, context: dict | None = None) -> None:
        context = context or {}
        if isinstance(obj, dict):
            payer = find_key(obj, ("payer_name", "payer"))
            plan = find_key(obj, ("plan_name", "plan"))
            local_context = {**context}
            if payer:
                local_context["payer_name"] = payer
            if plan:
                local_context["plan_name"] = plan
            code = find_key(obj, ("billing_code", "code", "service_code"))
            code_type = find_key(obj, ("billing_code_type", "code_type"))
            description = find_key(obj, ("description", "service_description"))
            if code:
                local_context["billing_code"] = code
            if code_type:
                local_context["billing_code_type"] = code_type
            if description:
                local_context["description"] = description

            has_nested_negotiated_data = any(
                key.lower() in ("negotiated_rates", "negotiated_prices", "standard_charges")
                for key in obj
            )
            has_direct_record = (
                find_key(obj, ("billing_code", "code", "service_code")) is not None
                or find_key(obj, (
                    "gross_charge", "discounted_cash", "minimum_negotiated_charge",
                    "maximum_negotiated_charge", "negotiated_amount", "negotiated_dollar",
                )) is not None
            )
            if not has_nested_negotiated_data and has_direct_record:
                add_record(obj, local_context,
                           payer=payer or context.get("payer_name"),
                           plan=plan or context.get("plan_name"))

            for key, value in obj.items():
                if isinstance(value, (dict, list)):
                    if key.lower().endswith(("plans", "plan")) and isinstance(value, dict):
                        payer_context = local_context
                    walk(value, local_context)
        elif isinstance(obj, list):
            for item in obj:
                walk(item, context)

    walk(payload)
    return records


def csv_records(payload: list[dict], file_record: dict) -> list[dict]:
    records: list[dict] = []
    if not payload:
        return records

    for original in payload:
        code = find_key(original, ("billing_code", "code", "service_code", "drg_code"))
        code_type = find_key(original, ("billing_code_type", "code_type"))
        description = find_key(original, ("description", "service_description", "billing_description"))
        hospital = normalize_hospital(
            find_key(original, ("hospital_name", "hospital"))
            or file_record.get("hospital_name")
        )
        payer = normalize_payer(find_key(original, ("payer_name", "payer", "insurance")))
        plan = clean_text(find_key(original, ("plan_name", "plan")))

        price_name = clean_text(find_key(original, ("price_type", "charge_type", "standard_charge")))
        price_type = (price_name.lower().replace(" ", "_") if price_name else "unknown")
        amount = parse_decimal(find_key(original, ("price", "price_amount", "amount", "charge")))
        percentage = parse_decimal(find_key(original, ("price_percentage", "percentage")))
        algorithm = clean_text(find_key(original, ("price_algorithm", "algorithm")))

        found = False
        if amount is not None:
            records.append(make_record(
                hospital, payer, plan, code, code_type, description, original,
                price_type, "dollar", amount=amount,
                setting=find_key(original, ("setting", "service_setting")),
            ))
            found = True
        if percentage is not None:
            records.append(make_record(
                hospital, payer, plan, code, code_type, description, original,
                price_type, "percentage", percentage=percentage,
                setting=find_key(original, ("setting", "service_setting")),
            ))
            found = True
        if algorithm:
            records.append(make_record(
                hospital, payer, plan, code, code_type, description, original,
                price_type, "algorithm", algorithm=algorithm,
                setting=find_key(original, ("setting", "service_setting")),
            ))
            found = True

        if not found:
            wide_fields = [
                ("gross_charge", "gross_charge", "dollar"),
                ("discounted_cash", "discounted_cash", "dollar"),
                ("minimum_negotiated_charge", "minimum_negotiated_charge", "dollar"),
                ("maximum_negotiated_charge", "maximum_negotiated_charge", "dollar"),
                ("negotiated_dollar", "payer_negotiated", "dollar"),
                ("negotiated_amount", "payer_negotiated", "dollar"),
            ]
            for key, price_type_value, representation in wide_fields:
                value = find_key(original, (key,))
                amount = parse_decimal(value)
                if amount is not None:
                    records.append(make_record(
                        hospital, payer, plan, code, code_type, description, original,
                        price_type_value, representation, amount=amount,
                        setting=find_key(original, ("setting", "service_setting")),
                    ))
                    found = True
        if not found:
            records.append(make_record(
                hospital, payer, plan, code, code_type, description, original,
                "unknown", "unknown",
                setting=find_key(original, ("setting", "service_setting")),
            ))
    return records


def make_record(
    hospital: Optional[str],
    payer: Optional[str],
    plan: Optional[str],
    code: Any,
    code_type: Any,
    description: Any,
    original: dict,
    price_type: str,
    representation: str,
    amount: Decimal | None = None,
    percentage: Decimal | None = None,
    algorithm: str | None = None,
    setting: Any = None,
) -> dict:
    code = clean_text(code)
    code_type = clean_text(code_type)
    drg_code = code if is_drg_code(code_type) else None
    errors: list[str] = []
    warnings: list[str] = []

    if not code:
        errors.append("MISSING_BILLING_CODE")
    if not code_type:
        warnings.append("MISSING_CODE_TYPE")
    if representation == "dollar" and amount is not None and amount <= 0:
        errors.append("INVALID_OR_NONPOSITIVE_PRICE")
    if representation == "percentage" and percentage is not None and (percentage < 0 or percentage > 100):
        errors.append("INVALID_PERCENTAGE")
    if price_type in ("payer_negotiated", "negotiated") and not payer:
        errors.append("NEGOTIATED_CHARGE_MISSING_PAYER")
    if representation == "unknown":
        warnings.append("UNKNOWN_PRICING_REPRESENTATION")
    if payer and payer in ("United Health", "UHC"):
        warnings.append("PAYER_ALIAS_REQUIRES_REVIEW")

    duplicate_key = "|".join([
        hospital or "", code or "", code_type or "", payer or "", plan or "",
        normalize_setting(setting), price_type, representation,
    ])
    record_id = f"MRF-{hashlib.sha256(duplicate_key.encode()).hexdigest()[:16].upper()}"
    applicable = 0
    passed = 0
    checks = [
        (True, bool(code)),
        (True, bool(code_type)),
        (True, representation != "unknown"),
        (price_type in ("payer_negotiated", "negotiated"), bool(payer)),
        (representation == "dollar", amount is not None and amount > 0),
        (representation == "percentage", percentage is not None and 0 <= percentage <= 100),
        (representation == "algorithm", bool(algorithm)),
    ]
    for applicable_check, passed_check in checks:
        if applicable_check:
            applicable += 1
            if passed_check:
                passed += 1
    quality_score = int(round((passed / applicable) * 100)) if applicable else 100

    validation_status = "REJECTED" if errors else ("WARNING" if warnings else "VALID")
    benchmark_eligible = (
        bool(drg_code)
        and validation_status != "REJECTED"
        and representation in ("dollar", "percentage", "algorithm")
    )
    currency = "USD" if representation in ("dollar", "percentage") else "USD"
    if representation in ("percentage", "algorithm"):
        currency = "N/A"

    return {
        "id": record_id,
        "hospital_name": hospital,
        "payer_name": normalize_payer(payer),
        "plan_name": clean_text(plan),
        "billing_code": code,
        "billing_code_type": code_type,
        "drg_code": drg_code,
        "service_description": clean_text(description),
        "setting": normalize_setting(setting),
        "price_type": price_type,
        "price_representation": representation,
        "price_amount": float(amount) if amount is not None else None,
        "price_percentage": float(percentage) if percentage is not None else None,
        "price_algorithm": algorithm,
        "currency": currency,
        "validation_status": validation_status,
        "quality_score": quality_score,
        "is_benchmark_eligible": benchmark_eligible,
        "errors": errors,
        "warnings": warnings,
        "source_record_index": 0,
        "original_record": original,
    }


def parse_and_normalize(payload: Any, file_record: dict, file_type: str) -> tuple[list[dict], dict]:
    if file_type == "CSV" and isinstance(payload, list):
        records = csv_records(payload, file_record)
    elif isinstance(payload, dict):
        records = cms_json_records(payload, file_record)
    elif isinstance(payload, list):
        records = cms_json_records({"standard_charge_information": payload}, file_record)
    else:
        records = []

    seen: set[str] = set()
    deduplicated: list[dict] = []
    for index, record in enumerate(records, start=1):
        record["source_record_index"] = index
        key = "|".join([
            record["hospital_name"] or "", record["billing_code"] or "", record["billing_code_type"] or "",
            record["payer_name"] or "", record["plan_name"] or "", record["setting"], record["price_type"],
            record["price_representation"], str(record["price_amount"]), str(record["price_percentage"]),
        ])
        if key in seen:
            record["warnings"].append("EXACT_DUPLICATE")
            record["validation_status"] = "WARNING" if not record["errors"] else "REJECTED"
            continue
        seen.add(key)
        deduplicated.append(record)

    quality = build_quality(file_record["id"], deduplicated)
    return deduplicated, quality


def build_quality(file_id: str, records: list[dict]) -> dict:
    total = len(records)
    valid = sum(r["validation_status"] == "VALID" for r in records)
    warning = sum(r["validation_status"] == "WARNING" for r in records)
    rejected = sum(r["validation_status"] == "REJECTED" for r in records)

    def quality_for(predicate: Any) -> int:
        applicable = [r["quality_score"] for r in records if predicate(r)]
        return int(round(sum(applicable) / len(applicable))) if applicable else 100

    overall = int(round(sum(r["quality_score"] for r in records) / total)) if total else 100
    errors = []
    warnings = []
    for record in records:
        for code in record.get("errors", []):
            errors.append({"record_id": record["id"], "code": code, "original_value": record.get("original_record")})
        for code in record.get("warnings", []):
            warnings.append({"record_id": record["id"], "code": code, "original_value": record.get("original_record")})

    return {
        "file_id": file_id,
        "total_records": total,
        "valid_records": valid,
        "warning_records": warning,
        "rejected_records": rejected,
        "overall_quality": overall,
        "structural_quality": quality_for(lambda r: True),
        "financial_quality": quality_for(lambda r: r["price_representation"] in ("dollar", "percentage", "algorithm")),
        "code_quality": quality_for(lambda r: r["billing_code_type"]),
        "payer_quality": quality_for(lambda r: r["payer_name"]),
        "errors": errors,
        "warnings": warnings,
    }
