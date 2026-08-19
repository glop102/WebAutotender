#!/usr/bin/env python3

from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from pipeline_backend import *
import pipeline_backend.event_callbacks

@asynccontextmanager
async def lifespan(app:FastAPI):
    print("Starting Pipeline")
    pipelineManager.restore_state()
    pipelineManager.restore_secrets()
    await pipelineManager.start()

    app.include_router(
        pipeline_backend.event_callbacks.router,
        prefix="/api"
        )

    for module in pipelineManager.import_addons():
        if hasattr(module,"router"):
            app.include_router(module.router)

    yield

    print("Shutting down Pipeline")
    await pipelineManager.stop()

app = FastAPI(lifespan=lifespan)

@app.get("/", include_in_schema=False)
def get_root():
    return RedirectResponse("/ui", status_code=307)

@app.get("/favicon.ico", include_in_schema=False)
def get_favicon():
    return RedirectResponse("/ui/static/favicon.ico", status_code=307)
