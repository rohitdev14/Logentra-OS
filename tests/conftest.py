from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from logentra_server.app import create_app
from logentra_server.config import Settings


@pytest.fixture
def db_url(tmp_path) -> str:
    return f"sqlite:///{tmp_path}/test.db"


@pytest.fixture
def settings(db_url, tmp_path) -> Settings:
    return Settings(database_url=db_url, attachments_dir=tmp_path / "attachments", open_browser=False, webhook_private_destinations=True, api_key="", host="127.0.0.1", port=8787)


@pytest.fixture
def client(settings) -> TestClient:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as c:
        yield c


@pytest.fixture
def auth_client(db_url, tmp_path) -> TestClient:
    settings = Settings(database_url=db_url, attachments_dir=tmp_path / "attachments", open_browser=False, api_key="test-key-123")
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as c:
        yield c


@pytest.fixture
def portable_ca_bundle():
    import ssl
    from pathlib import Path

    try:
        import certifi
    except ImportError:
        fallback = None
    else:
        fallback = certifi.where()

    for candidate in (ssl.get_default_verify_paths().cafile, fallback):
        if candidate and Path(candidate).is_file():
            return candidate
    pytest.skip("No usable certificate authority bundle available")
