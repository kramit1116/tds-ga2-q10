import time
import uuid
from collections import defaultdict, deque
from threading import Lock

from fastapi import FastAPI, Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

EMAIL = "24f1000489@ds.study.iitm.ac.in" 

ASSIGNED_ORIGIN = "https://app-9tbp3f.example.com"
EXAM_PAGE_ORIGIN = "https://exam.sanand.workers.dev"  

ALLOWED_ORIGINS = {ASSIGNED_ORIGIN, EXAM_PAGE_ORIGIN}

RATE_LIMIT = 11
WINDOW_SECONDS = 10

app = FastAPI()

# ---------- Rate limiter state ----------
_rate_lock = Lock()
CLIENT_BUCKETS = defaultdict(deque)


def check_rate_limit(client_id: str):
    now = time.time()
    with _rate_lock:
        bucket = CLIENT_BUCKETS[client_id]
        while bucket and now - bucket[0] > WINDOW_SECONDS:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT:
            oldest = bucket[0]
            retry_after = max(1, int(WINDOW_SECONDS - (now - oldest)) + 1)
            return False, retry_after
        bucket.append(now)
        return True, 0


class RequestContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = request_id
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.method == "OPTIONS":
            return await call_next(request)

        client_id = request.headers.get("X-Client-Id", "anonymous")
        allowed, retry_after = check_rate_limit(client_id)
        if not allowed:
            return JSONResponse(
                status_code=429,
                content={"error": "rate limit exceeded"},
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)


class ScopedCORSMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        origin = request.headers.get("origin")

        # Handle preflight directly
        if request.method == "OPTIONS":
            headers = {
                "Access-Control-Allow-Methods": "GET, OPTIONS",
                "Access-Control-Allow-Headers": "*",
            }
            if origin in ALLOWED_ORIGINS:
                headers["Access-Control-Allow-Origin"] = origin
                headers["Vary"] = "Origin"
            return JSONResponse(status_code=200, content={}, headers=headers)

        response = await call_next(request)

        if origin in ALLOWED_ORIGINS:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Vary"] = "Origin"
        response.headers["Access-Control-Expose-Headers"] = "X-Request-ID, Retry-After"

        return response


# Order matters: outermost added LAST. We want CORS outermost so it wraps
# both the rate limiter's 429s and the context middleware's normal responses.
app.add_middleware(RequestContextMiddleware)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(ScopedCORSMiddleware)


@app.get("/ping")
async def ping(request: Request):
    return {"email": EMAIL, "request_id": request.state.request_id}
