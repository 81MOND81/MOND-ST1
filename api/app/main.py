from datetime import datetime, timezone

import requests
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(
    title="MOND AI API",
    description="Personal Local AI Server",
    version="1.1.0",
)

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    model: str = "qwen3:1.7b"


@app.get("/")
def root():
    return {
        "project": "MOND AI",
        "status": "running",
        "message": "MOND AI API Server is ready",
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "service": "mond-ai-api",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/api/chat")
def chat(request: ChatRequest):
    payload = {
        "model": request.model,
        "prompt": request.message,
        "stream": False,
        "options": {
            "num_predict": 512,
        },
        "keep_alive": "5m",
    }

    try:
        response = requests.post(
            OLLAMA_URL,
            json=payload,
            timeout=180,
        )
        response.raise_for_status()
        result = response.json()

        return {
            "model": result.get("model"),
            "response": result.get("response", ""),
            "done": result.get("done", False),
        }

    except requests.Timeout:
        raise HTTPException(
            status_code=504,
            detail="Ollama response timeout",
        )

    except requests.RequestException as error:
        raise HTTPException(
            status_code=502,
            detail=f"Ollama connection error: {error}",
        )


@app.get("/api/models")
def list_models():
    try:
        response = requests.get(
            "http://127.0.0.1:11434/api/tags",
            timeout=10,
        )
        response.raise_for_status()
        result = response.json()

        return {
            "models": [
                {
                    "name": model.get("name"),
                    "size": model.get("size"),
                    "parameter_size": model.get("details", {}).get("parameter_size"),
                    "quantization": model.get("details", {}).get("quantization_level"),
                }
                for model in result.get("models", [])
            ]
        }

    except requests.RequestException as error:
        raise HTTPException(
            status_code=502,
            detail=f"Ollama model list error: {error}",
        )
