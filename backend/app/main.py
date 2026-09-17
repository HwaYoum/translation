from fastapi import FastAPI

from backend.app.api.admin_users import router as admin_users_router
from backend.app.api.audit import router as audit_router
from backend.app.api.auth import router as auth_router
from backend.app.api.documents import router as documents_router
from backend.app.api.extraction import router as extraction_router
from backend.app.api.jobs import router as jobs_router
from backend.app.api.projects import router as projects_router
from backend.app.api.system import router as system_router
from backend.app.api.translations import router as translations_router

app = FastAPI()
app.include_router(admin_users_router)
app.include_router(audit_router)
app.include_router(auth_router)
app.include_router(documents_router)
app.include_router(extraction_router)
app.include_router(jobs_router)
app.include_router(projects_router)
app.include_router(system_router)
app.include_router(translations_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
