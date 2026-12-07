from fastapi.testclient import TestClient

from app.models import MAX_AMOUNT_CENTS


def test_home_is_the_web_page_with_a_strict_content_policy(client: TestClient) -> None:
    page = client.get("/", follow_redirects=False)
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert '<script type="module" src="/static/app.js">' in page.text
    policy = page.headers["content-security-policy"]
    assert "default-src 'self'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "unsafe-inline" not in policy
    assert page.headers["x-content-type-options"] == "nosniff"


def test_page_files_are_served(client: TestClient) -> None:
    for path, media_type in [
        ("/static/app.js", "text/javascript"),
        ("/static/money.js", "text/javascript"),
        ("/static/style.css", "text/css"),
    ]:
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.headers["content-type"].startswith(media_type), path


def test_missing_page_file_uses_the_api_error_shape(client: TestClient) -> None:
    response = client.get("/static/missing.js")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_page_reads_the_amount_limit_from_the_schema(client: TestClient) -> None:
    """The page takes its limit from this field, so it must stay where the page looks."""
    schema = client.get("/openapi.json").json()
    amount = schema["components"]["schemas"]["TransferCreate"]["properties"]["amount_cents"]
    assert amount["maximum"] == MAX_AMOUNT_CENTS


def test_web_page_is_not_in_the_api_schema(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert "/" not in paths
    assert not any(path.startswith("/static") for path in paths)
