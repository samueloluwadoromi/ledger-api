from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from helpers import create_account, deposit

from app.main import app


@pytest.fixture(autouse=True)
def database_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point every test at its own database file, never the developer's ledger.db."""
    path = tmp_path / "ledger.db"
    monkeypatch.setenv("LEDGER_DB_PATH", str(path))
    return path


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The API on an empty ledger. Tests of the demo data use seeded_client instead."""
    monkeypatch.setattr("app.main.seed_demo_data", lambda connection: None)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def seeded_client() -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def alice(client: TestClient) -> str:
    """An account holding $10.00."""
    account_id = create_account(client, "Alice")
    assert deposit(client, account_id, 1000).status_code == 201
    return account_id


@pytest.fixture
def bob(client: TestClient) -> str:
    return create_account(client, "Bob")
