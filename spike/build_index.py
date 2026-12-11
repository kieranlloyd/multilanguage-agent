"""Build (or rebuild) the kvc-knowledge Azure AI Search index from ../knowledge/*.md.

Phase 1, step 2b. Works on the Free tier: no indexer, no vectorizer, no managed identity.
This script chunks the markdown, embeds the chunks itself and uploads them.
Keyless: DefaultAzureCredential for Search and Azure OpenAI (az login locally). No API keys.

Usage (from spike/):
  python build_index.py                     full rebuild + self-test
  python build_index.py --semantic          also add the kvc-semantic configuration
  python build_index.py --dry-run           load and chunk only; no Azure calls
  python build_index.py --query "text"      self-test with a different question

Config (spike/.env): AOAI_ENDPOINT, EMBEDDING_DEPLOYMENT, SEARCH_ENDPOINT, SEARCH_INDEX
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

SPIKE_DIR = Path(__file__).resolve().parent
KNOWLEDGE_DIR = SPIKE_DIR.parent / "knowledge"
load_dotenv(SPIKE_DIR / ".env")

MAX_CHARS = 1500
OVERLAP_CHARS = 200
UPLOAD_BATCH = 100
DEFAULT_QUERY = "How do I report a missed bin?"

VECTOR_FIELD = "text_vector"
HNSW_NAME = "kvc-hnsw"
PROFILE_NAME = "kvc-hnsw-profile"
SEMANTIC_NAME = "kvc-semantic"


class FriendlyError(Exception):
    """An error we have already explained in plain English."""


# --------------------------------------------------------------------------- 1. Load


@dataclass
class SourceFile:
    stem: str
    name: str
    title: str
    text: str


def load_files(folder: Path) -> list[SourceFile]:
    paths = sorted(folder.glob("*.md"))
    if not paths:
        raise FriendlyError(f"No .md files found in {folder}. Add the knowledge files from step 2a first.")
    files = []
    for path in paths:
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        match = re.search(r"^# +(.+?)\s*$", text, flags=re.MULTILINE)
        title = match.group(1).strip() if match else path.stem
        files.append(SourceFile(stem=path.stem, name=path.name, title=title, text=text))
    return files


# --------------------------------------------------------------------------- 2. Chunk


def split_sections(text: str, title: str) -> list[tuple[str, str]]:
    """Return (heading, body) pairs: one per '## ' section, plus any non-empty preamble."""
    parts = re.split(r"^## +(.+?)\s*$", text, flags=re.MULTILINE)
    # parts = [preamble, heading1, body1, heading2, body2, ...]
    preamble = re.sub(r"^# +.*$", "", parts[0], count=1, flags=re.MULTILINE).strip()
    sections = []
    if preamble:
        sections.append((title, preamble))
    for i in range(1, len(parts), 2):
        heading, body = parts[i].strip(), parts[i + 1].strip()
        if body:
            sections.append((heading, body))
    return sections


def _hard_split(paragraph: str, size: int) -> list[str]:
    """Split one over-long paragraph at word boundaries (only used when a paragraph alone is too big)."""
    pieces, rest = [], paragraph
    while len(rest) > size:
        cut = rest.rfind(" ", 0, size)
        cut = cut if cut > size // 2 else size
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return pieces


def _tail(text: str, size: int) -> str:
    """The last ~size characters of text, starting at a word boundary."""
    if len(text) <= size:
        return text
    tail = text[-size:]
    space = tail.find(" ")
    return tail[space + 1 :] if 0 <= space < size // 2 else tail


def split_long(body: str, max_chars: int = MAX_CHARS, overlap: int = OVERLAP_CHARS) -> list[str]:
    """Split at blank lines into ~max_chars pieces, each starting with ~overlap chars of the previous one."""
    if len(body) <= max_chars:
        return [body]
    paragraphs = []
    for para in re.split(r"\n\s*\n", body):
        para = para.strip()
        if para:
            paragraphs.extend(_hard_split(para, max_chars - overlap))

    pieces: list[str] = []
    current: list[str] = []
    for para in paragraphs:
        candidate = "\n\n".join(current + [para])
        if current and len(candidate) > max_chars:
            piece = "\n\n".join(current)
            pieces.append(piece)
            current = [_tail(piece, overlap), para]
        else:
            current.append(para)
    if current:
        pieces.append("\n\n".join(current))
    return pieces


def make_id(stem: str, n: int) -> str:
    # Azure Search keys: letters, digits, '_', '-', '=' only, and must not start with '_'.
    return re.sub(r"[^A-Za-z0-9_\-=]", "_", f"{stem}-{n}").lstrip("_") or f"doc-{n}"


def chunk_files(files: list[SourceFile]) -> list[dict]:
    chunks = []
    for f in files:
        n = 0
        for heading, body in split_sections(f.text, f.title):
            for piece in split_long(body):
                chunks.append(
                    {
                        "id": make_id(f.stem, n),
                        "title": f.title,
                        "chunk": f"{heading}: {piece}",
                        "source_file": f.name,
                    }
                )
                n += 1
    ids = [c["id"] for c in chunks]
    if len(ids) != len(set(ids)):
        raise FriendlyError("Two chunks ended up with the same id. Rename files whose names differ only by punctuation.")
    return chunks


# --------------------------------------------------------------------------- Azure helpers


def require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise FriendlyError(f"{name} is not set. Add it to spike/.env (see .env.example).")
    return value


def explain_search_error(exc: Exception, action: str) -> FriendlyError:
    from azure.core.exceptions import ClientAuthenticationError, HttpResponseError

    status = getattr(exc, "status_code", None)
    if status == 403 or (isinstance(exc, ClientAuthenticationError) and status in (401, 403)):
        return FriendlyError(
            f"Azure AI Search refused access while trying to {action} (HTTP {status}).\n"
            "  Likely causes:\n"
            "  - your role assignments (Search Service Contributor, Search Index Data Contributor,\n"
            "    Search Index Data Reader) haven't taken effect yet: wait 5-10 minutes and retry;\n"
            "  - the search service's Settings > Keys page is still on 'API keys': switch it to\n"
            "    'Role-based access control' (or 'Both')."
        )
    if isinstance(exc, ClientAuthenticationError):
        return FriendlyError(
            f"Couldn't get an Entra ID token for Azure AI Search while trying to {action}.\n"
            f"  Run 'az login' (and 'az account set' for the right subscription), then retry.\n  Detail: {exc}"
        )
    if isinstance(exc, HttpResponseError):
        return FriendlyError(f"Azure AI Search returned HTTP {status} while trying to {action}:\n  {exc.message}")
    return FriendlyError(f"Unexpected error while trying to {action}: {exc!r}")


def explain_openai_error(exc: Exception) -> FriendlyError:
    import openai
    from azure.core.exceptions import ClientAuthenticationError

    deployment = os.getenv("EMBEDDING_DEPLOYMENT", "?")
    if isinstance(exc, (openai.AuthenticationError, openai.PermissionDeniedError)):
        return FriendlyError(
            f"Azure OpenAI refused the embedding call (HTTP {exc.status_code}).\n"
            "  Give yourself the 'Cognitive Services OpenAI User' role on the Foundry resource\n"
            "  (Access control (IAM)), wait a few minutes, then retry. Also check AOAI_ENDPOINT."
        )
    if isinstance(exc, openai.NotFoundError):
        code = getattr(exc, "code", None) or ""
        if code == "DeploymentNotFound" or "DeploymentNotFound" in str(exc):
            return FriendlyError(
                f"Azure OpenAI has no deployment called {deployment!r}.\n"
                "  Set EMBEDDING_DEPLOYMENT in spike/.env to the exact deployment name from step 1c\n"
                "  (Foundry portal > Deployments), not the model name if they differ."
            )
        return FriendlyError(f"Azure OpenAI returned 404. Check AOAI_ENDPOINT and EMBEDDING_DEPLOYMENT.\n  Detail: {exc}")
    if isinstance(exc, ClientAuthenticationError):
        return FriendlyError(f"Couldn't get an Entra ID token for Azure OpenAI. Run 'az login' and retry.\n  Detail: {exc}")
    if isinstance(exc, openai.APIConnectionError):
        return FriendlyError(f"Couldn't reach Azure OpenAI at AOAI_ENDPOINT. Check the URL and your network.\n  Detail: {exc}")
    if isinstance(exc, openai.APIStatusError):
        return FriendlyError(f"Azure OpenAI returned HTTP {exc.status_code}: {exc.message}")
    return FriendlyError(f"Embedding failed: {exc!r}")


# --------------------------------------------------------------------------- 3. Embed


def embed_texts(texts: list[str]) -> list[list[float]]:
    import embeddings

    require_env("AOAI_ENDPOINT")
    require_env("EMBEDDING_DEPLOYMENT")
    try:
        vectors = embeddings.embed(texts, batch_size=16)
    except (FriendlyError, ValueError):
        raise
    except Exception as exc:  # noqa: BLE001 - translated into a plain-English message
        raise explain_openai_error(exc) from exc
    assert len(vectors) == len(texts), "embedding count doesn't match chunk count"
    assert all(len(v) == embeddings.EMBEDDING_DIMENSIONS for v in vectors), "vector with wrong dimensions"
    return vectors


# --------------------------------------------------------------------------- 4. Create the index


def build_index_definition(name: str, semantic: bool):
    from azure.search.documents.indexes.models import (
        HnswAlgorithmConfiguration,
        SearchableField,
        SearchField,
        SearchFieldDataType,
        SearchIndex,
        SemanticConfiguration,
        SemanticField,
        SemanticPrioritizedFields,
        SemanticSearch,
        SimpleField,
        VectorSearch,
        VectorSearchProfile,
    )

    import embeddings

    fields = [
        SimpleField(name="id", type=SearchFieldDataType.String, key=True, filterable=True),
        SearchableField(name="title", type=SearchFieldDataType.String),
        SearchableField(name="chunk", type=SearchFieldDataType.String, analyzer_name="en.microsoft"),
        SimpleField(name="source_file", type=SearchFieldDataType.String, filterable=True),
        SearchField(
            name=VECTOR_FIELD,
            type=SearchFieldDataType.Collection(SearchFieldDataType.Single),
            searchable=True,
            vector_search_dimensions=embeddings.EMBEDDING_DIMENSIONS,
            vector_search_profile_name=PROFILE_NAME,
        ),
    ]
    # No vectorizer: our code embeds queries itself (embeddings.embed), so Free tier is fine.
    vector_search = VectorSearch(
        algorithms=[HnswAlgorithmConfiguration(name=HNSW_NAME)],
        profiles=[VectorSearchProfile(name=PROFILE_NAME, algorithm_configuration_name=HNSW_NAME)],
    )
    semantic_search = None
    if semantic:
        semantic_search = SemanticSearch(
            configurations=[
                SemanticConfiguration(
                    name=SEMANTIC_NAME,
                    prioritized_fields=SemanticPrioritizedFields(
                        title_field=SemanticField(field_name="title"),
                        content_fields=[SemanticField(field_name="chunk")],
                    ),
                )
            ]
        )
    return SearchIndex(name=name, fields=fields, vector_search=vector_search, semantic_search=semantic_search)


def recreate_index(endpoint: str, name: str, credential, semantic: bool) -> None:
    from azure.core.exceptions import HttpResponseError, ResourceNotFoundError
    from azure.search.documents.indexes import SearchIndexClient

    client = SearchIndexClient(endpoint=endpoint, credential=credential)
    try:
        client.delete_index(name)
        print(f"Deleted existing index '{name}'.")
    except ResourceNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001
        raise explain_search_error(exc, f"delete index '{name}'") from exc

    try:
        client.create_index(build_index_definition(name, semantic))
    except HttpResponseError as exc:
        if semantic and exc.status_code == 400 and "semantic" in str(exc).lower():
            raise FriendlyError(
                "The search service rejected the semantic configuration. Semantic ranker may be off\n"
                "  or unavailable on this tier. Run again without --semantic."
            ) from exc
        raise explain_search_error(exc, f"create index '{name}'") from exc
    except Exception as exc:  # noqa: BLE001
        raise explain_search_error(exc, f"create index '{name}'") from exc
    print(f"Created index '{name}'" + (f" with semantic configuration '{SEMANTIC_NAME}'." if semantic else "."))


# --------------------------------------------------------------------------- 5. Upload


def upload(search_client, docs: list[dict]) -> int:
    uploaded, failures = 0, []
    for start in range(0, len(docs), UPLOAD_BATCH):
        batch = docs[start : start + UPLOAD_BATCH]
        try:
            results = search_client.upload_documents(documents=batch)
        except Exception as exc:  # noqa: BLE001
            raise explain_search_error(exc, "upload documents") from exc
        for r in results:
            if r.succeeded:
                uploaded += 1
            else:
                failures.append((r.key, r.status_code, r.error_message))
    if failures:
        print(f"\n{len(failures)} document(s) failed to upload:")
        for key, status, message in failures:
            print(f"  {key}: HTTP {status} {message}")
    return uploaded


# --------------------------------------------------------------------------- 6. Self-test


def wait_for_count(search_client, expected: int, timeout: float = 20.0) -> None:
    time.sleep(3)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if search_client.get_document_count() >= expected:
                return
        except Exception:  # noqa: BLE001 - count is only a readiness hint
            return
        time.sleep(2)


def self_test(search_client, query: str) -> None:
    from azure.search.documents.models import VectorizedQuery

    vector = embed_texts([query])[0]
    try:
        results = list(
            search_client.search(
                search_text=query,
                vector_queries=[VectorizedQuery(vector=vector, k_nearest_neighbors=3, fields=VECTOR_FIELD)],
                select=["title", "source_file"],
                top=3,
            )
        )
    except Exception as exc:  # noqa: BLE001
        raise explain_search_error(exc, "query the index") from exc

    print(f'\nHybrid test query: "{query}"')
    if not results:
        print("  No results. The index may still be catching up; wait a minute and run --query again.")
    for i, r in enumerate(results, 1):
        print(f"  {i}. {r['@search.score']:.4f}  {r['title']}  ({r['source_file']})")


# --------------------------------------------------------------------------- Main


def print_chunks(chunks: list[dict]) -> None:
    for c in chunks:
        print(f"\n--- {c['id']}  [{c['source_file']}]  {len(c['chunk'])} chars")
        print(c["chunk"])


def run(args: argparse.Namespace) -> int:
    files = load_files(KNOWLEDGE_DIR)
    chunks = chunk_files(files)

    if args.dry_run:
        print_chunks(chunks)
        print(f"\nFiles read: {len(files)}")
        print(f"Chunks created: {len(chunks)}")
        print("Dry run: no Azure calls made.")
        return 0

    search_endpoint = require_env("SEARCH_ENDPOINT")
    index_name = require_env("SEARCH_INDEX")

    from azure.identity import DefaultAzureCredential
    from azure.search.documents import SearchClient

    print(f"Embedding {len(chunks)} chunks...")
    vectors = embed_texts([c["chunk"] for c in chunks])
    docs = [{**c, VECTOR_FIELD: v} for c, v in zip(chunks, vectors)]

    credential = DefaultAzureCredential()
    recreate_index(search_endpoint, index_name, credential, args.semantic)

    search_client = SearchClient(endpoint=search_endpoint, index_name=index_name, credential=credential)
    uploaded = upload(search_client, docs)

    print(f"\nFiles read: {len(files)}")
    print(f"Chunks created: {len(chunks)}")
    print(f"Chunks uploaded: {uploaded}")

    wait_for_count(search_client, uploaded)
    self_test(search_client, args.query)
    return 0 if uploaded == len(chunks) else 1


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Build the kvc-knowledge Azure AI Search index from ../knowledge/*.md")
    parser.add_argument("--semantic", action="store_true", help=f"add the '{SEMANTIC_NAME}' semantic configuration")
    parser.add_argument("--dry-run", action="store_true", help="load and chunk only; print chunks; no Azure calls")
    parser.add_argument("--query", default=DEFAULT_QUERY, help="question for the hybrid self-test")
    args = parser.parse_args()
    try:
        return run(args)
    except FriendlyError as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
