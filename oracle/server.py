"""Локальный режим: FastAPI раздаёт PWA и обновляет данные по расписанию. Только чтение."""
import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config, pipeline

REFRESH = max(120, int(os.getenv("ORACLE_REFRESH_SECONDS", "600")))
PUBLIC = {"forecast", "backtest", "news", "status"}


async def _loop():
    while True:
        try:
            await asyncio.to_thread(pipeline.run)
        except Exception:
            logging.getLogger("oracle").exception("цикл обновления")
        await asyncio.sleep(REFRESH)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(_loop()) if os.getenv("ORACLE_NO_LOOP") != "1" else None
    yield
    if task:
        task.cancel()


app = FastAPI(title="BTC Oracle AI", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def headers(request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cache-Control"] = "no-cache"
    return r


@app.get("/data/{name}.json")
def data_file(name: str):
    path = config.DATA_DIR / f"{name}.json"
    if name not in PUBLIC or not path.exists():
        raise HTTPException(404, "нет данных")
    return FileResponse(path, media_type="application/json")


app.mount("/", StaticFiles(directory=config.ROOT / "web", html=True), name="web")
