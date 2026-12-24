"""Run only the benchmark API, without the MediVerify database.

Usage: python -m pricing.serve      (http://127.0.0.1:8000)
"""
import uvicorn
from fastapi import FastAPI

from api.routers import benchmark

app = FastAPI(title="DRG Benchmark API")
app.include_router(benchmark.router, prefix="/api")

if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000)
