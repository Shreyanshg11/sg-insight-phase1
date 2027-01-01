import os

import pandas as pd
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

from app.core.report_sanitizer import sanitize_report_html
from app.core.rate_limit import limiter
from app.core.session_store import store, DatasetCapacityError, DatasetResourceLimitError
from app.core.persistence import StorageCapacityError
from app.sample_data.registry import SAMPLES, SAMPLES_BY_ID, get_sample_path, get_example_report_path

router = APIRouter(prefix="/api/dataset/samples", tags=["samples"])

# Loading a sample creates a stored session, so it is rate-limited like an upload (per client address).
SAMPLE_LOAD_LIMIT = os.getenv("SG_INSIGHT_SAMPLE_RATE_LIMIT", "").strip() or "20/minute"


@router.get("")
async def list_samples():
    return {"samples": SAMPLES}


@router.post("/{sample_id}/load")
@limiter.limit(SAMPLE_LOAD_LIMIT)
async def load_sample(request: Request, sample_id: str):
    if sample_id not in SAMPLES_BY_ID:
        raise HTTPException(status_code=404, detail=f"No sample '{sample_id}'")
    meta = SAMPLES_BY_ID[sample_id]
    df = pd.read_csv(get_sample_path(sample_id))
    try:
        session = store.create(filename=meta["filename"], df=df, investigation_goal=meta["investigation_goal"])
    except StorageCapacityError as exc:
        raise HTTPException(status_code=507, detail=str(exc)) from exc
    except DatasetCapacityError as exc:
        raise HTTPException(status_code=503, detail=str(exc), headers={"Retry-After": "60"}) from exc
    except DatasetResourceLimitError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    return {
        "dataset_id": session.dataset_id, "filename": session.filename,
        "rows": len(df), "columns": len(df.columns), "version": 1,
        "investigation_goal": session.investigation_goal,
    }


@router.get("/{sample_id}/example-report", response_class=HTMLResponse)
async def example_report(sample_id: str):
    if sample_id not in SAMPLES_BY_ID:
        raise HTTPException(status_code=404, detail=f"No sample '{sample_id}'")
    path = get_example_report_path(sample_id)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Example report not generated yet.")

    # Reports are isolated documents: preserve their inline CSS, but prevent
    # scripts, same-origin access, forms, plugins and top-level navigation.
    return HTMLResponse(
        content=sanitize_report_html(path.read_text(encoding="utf-8")),
        headers={
            "Content-Security-Policy": (
                "sandbox; default-src 'none'; style-src 'unsafe-inline'; "
                "img-src data:; font-src data:"
            ),
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store",
        },
    )
