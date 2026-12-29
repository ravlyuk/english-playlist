from httpx import AsyncClient


async def test_versioned_static_files_are_cached_for_a_year(client: AsyncClient) -> None:
    response = await client.get("/static/css/app.css", params={"v": "13"})

    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


async def test_unversioned_static_files_are_revalidated_after_a_day(client: AsyncClient) -> None:
    response = await client.get("/static/icons/icon.svg")

    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=86400, must-revalidate"


async def test_pages_and_api_are_not_cached(logged_in_client: AsyncClient) -> None:
    login_page = await logged_in_client.get("/login")
    today_page = await logged_in_client.get("/")
    health = await logged_in_client.get("/healthz")
    missing_api = await logged_in_client.get("/api/playback-rate")

    assert login_page.headers["cache-control"] == "no-store"
    assert today_page.status_code == 200
    assert today_page.headers["cache-control"] == "no-store"
    assert health.headers["cache-control"] == "no-store"
    assert missing_api.headers["cache-control"] == "no-store"


async def test_missing_static_file_is_not_cached(client: AsyncClient) -> None:
    response = await client.get("/static/css/missing.css", params={"v": "13"})

    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
