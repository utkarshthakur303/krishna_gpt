from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from routes.chat import router as chat_router

app = FastAPI(
    title="Krishna GPT API",
    description="A spiritual guidance API powered by the Bhagavad Gita and Shri Krishna's wisdom.",
    version="1.0.0",
)

# ── CORS ───────────────────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],          # Restrict to specific origins in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ────────────────────────────────────────────────────────────────────
app.include_router(chat_router, prefix="/api/v1", tags=["Chat"])


# ── Health / root ──────────────────────────────────────────────────────────────
@app.get("/", tags=["Health"])
async def root() -> dict:
    return {"message": "Krishna GPT API is running 🚀"}


@app.get("/health", tags=["Health"])
async def health() -> dict:
    return {"status": "ok"}


# ── Run directly for quick testing ─────────────────────────────────────────────
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)