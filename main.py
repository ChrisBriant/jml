from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from routes.directory import router as directory_router
from routes.hr import router as hr_router
from routes.jml import router as jml_router
from pathlib import Path
import requests
# import dotenv
# import os

# ROOT_DIR = Path(__file__).resolve().parents[2]
# dotenv.load_dotenv(ROOT_DIR / ".env")

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://localhost:3000",
        "http://localhost:3001",
    ],  # React app origin
    allow_credentials=True,                   # must be True for cookies
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(directory_router, prefix="/directory")
#The HR backend which is going to be called "Perso"
app.include_router(hr_router, prefix="/hr")
#Routes for the JML interactive application to use
app.include_router(jml_router, prefix="/jml")


@app.exception_handler(requests.RequestException)
async def external_service_exception_handler(
    request: Request,
    exc: requests.RequestException,
):
    if isinstance(exc, requests.ConnectionError):
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": f"External service is unreachable: {exc}"},
        )

    if isinstance(exc, requests.Timeout):
        return JSONResponse(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            content={"detail": "Timed out waiting for external service"},
        )

    if isinstance(exc, requests.HTTPError):
        upstream_code = (
            exc.response.status_code if exc.response is not None else "unknown"
        )
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": f"External service returned HTTP {upstream_code}"},
        )

    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={"detail": f"External service request failed: {exc}"},
    )
