"""CLI entrypoint for syncing and inspecting the sqlite-vec hybrid search index."""

import json

from app.config import get_settings
from app.search.embeddings import EmbeddingUnavailableError
from app.search.hybrid import build_search_service
from app.store.db import connect_db
from app.store.repository import OperationalRepository
from app.store.schema import init_operational_schema


def main() -> None:
    settings = get_settings()
    conn = connect_db(settings.db_path, load_vec=True)
    try:
        init_operational_schema(conn)
        repo = OperationalRepository(conn, vector_enabled=True)
        service = build_search_service(repo, settings=settings)
        try:
            summary = service.sync_index()
            print(json.dumps({"synced": summary.model_dump()}, indent=2))
        except EmbeddingUnavailableError as exc:
            status = service.status()
            print(
                json.dumps(
                    {
                        "synced": None,
                        "warning": str(exc),
                        "status": status.model_dump(),
                    },
                    indent=2,
                )
            )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
