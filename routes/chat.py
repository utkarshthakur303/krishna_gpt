from fastapi import APIRouter, HTTPException

from models.request import ChatRequest
from models.response import ChatResponse
from services.retrieval import get_relevant_passages
from services.llm_gemini import generate_response
from services.conversation import (
    classify_intent, detect_language, should_retrieve, is_crisis,
)

router = APIRouter()


@router.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest) -> ChatResponse:
    """
    Accepts a user message, retrieves semantically relevant Gita passages via
    ChromaDB, and returns a Krishna-style response from Gemini.
    """
    try:
        context = ""
        if should_retrieve(request.message):
            context = get_relevant_passages(request.message, k=1)
        reply = await generate_response(
            request.message, context,
            language=detect_language(request.message),
            intent=classify_intent(request.message),
            crisis=is_crisis(request.message),
        )
        return ChatResponse(response=reply)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"LLM error: {exc}") from exc
