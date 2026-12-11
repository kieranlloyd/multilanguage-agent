"""Shared embedding helper: build_index.py and tools.py (search_knowledge) both use this,
so documents and queries are always embedded the same way.

Keyless: Entra ID token from DefaultAzureCredential (az login locally). No API keys.

Config (spike/.env):
  AOAI_ENDPOINT          https://<foundry-resource>.openai.azure.com/
  EMBEDDING_DEPLOYMENT   deployment name, e.g. text-embedding-3-small
  AOAI_API_VERSION       optional, defaults to a GA version
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from azure.identity import DefaultAzureCredential, get_bearer_token_provider
from dotenv import load_dotenv
from openai import AzureOpenAI

load_dotenv(Path(__file__).resolve().parent / ".env")

DEFAULT_API_VERSION = "2024-10-21"  # GA data-plane version
EMBEDDING_DIMENSIONS = 1536  # text-embedding-3-small
BATCH_SIZE = 16
COGNITIVE_SCOPE = "https://cognitiveservices.azure.com/.default"


def _require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to spike/.env (see .env.example).")
    return value


def deployment_name() -> str:
    return _require("EMBEDDING_DEPLOYMENT")


@lru_cache(maxsize=1)
def get_client() -> AzureOpenAI:
    """One AzureOpenAI client per process, authenticated with an Entra ID token provider."""
    token_provider = get_bearer_token_provider(DefaultAzureCredential(), COGNITIVE_SCOPE)
    return AzureOpenAI(
        azure_endpoint=_require("AOAI_ENDPOINT"),
        api_version=os.getenv("AOAI_API_VERSION", "").strip() or DEFAULT_API_VERSION,
        azure_ad_token_provider=token_provider,
    )


def embed(texts: list[str], batch_size: int = BATCH_SIZE) -> list[list[float]]:
    """Embed texts in batches; returns one vector per input, in input order."""
    client = get_client()
    model = deployment_name()
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]
        response = client.embeddings.create(model=model, input=batch)
        # The API returns items with an index; sort so order always matches the input.
        vectors.extend(item.embedding for item in sorted(response.data, key=lambda d: d.index))
    for i, vector in enumerate(vectors):
        if len(vector) != EMBEDDING_DIMENSIONS:
            raise ValueError(
                f"Embedding {i} has {len(vector)} dimensions, expected {EMBEDDING_DIMENSIONS}. "
                f"Is {model!r} really a text-embedding-3-small deployment?"
            )
    return vectors


def embed_one(text: str) -> list[float]:
    return embed([text])[0]
