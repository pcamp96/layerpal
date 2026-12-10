"""Plate tags (LayerPal): QR/NFC sticker links that release a printer's plate-clear gate."""

from unittest.mock import MagicMock, patch

import pytest
from httpx import AsyncClient

from backend.app.services.printer_manager import printer_manager


def _gate(awaiting: bool, state: str | None = "FINISH"):
    status = MagicMock(state=state) if state is not None else None
    return (
        patch.object(printer_manager, "get_status", return_value=status),
        patch.object(printer_manager, "is_awaiting_plate_clear", return_value=awaiting),
        patch.object(printer_manager, "set_awaiting_plate_clear"),
    )


def _path(url: str) -> str:
    return url[url.index("/api/v1/plate/") :]


class TestPlateTagManagement:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_printer_has_no_tag_until_one_is_made(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(name="Shifu")
        response = await async_client.get(f"/api/v1/printers/{printer.id}/plate-tag")
        assert response.status_code == 200
        assert response.json()["enabled"] is False
        assert response.json()["url"] is None

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_create_is_idempotent_and_rotate_replaces(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(name="Shifu")
        first = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag")).json()
        again = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag")).json()
        rotated = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag?rotate=true")).json()

        assert first["enabled"] is True
        assert f"/api/v1/plate/{printer.id}/" in first["url"]
        assert again["url"] == first["url"], "a second create must not retire the sticker"
        assert rotated["url"] != first["url"]

        # The old sticker is dead after a rotate.
        assert (await async_client.get(_path(first["url"]))).status_code == 404
        assert (await async_client.get(_path(rotated["url"]))).status_code == 200

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_delete_turns_the_tag_off(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(name="Shifu")
        url = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag")).json()["url"]
        off = (await async_client.delete(f"/api/v1/printers/{printer.id}/plate-tag")).json()
        assert off["enabled"] is False
        assert (await async_client.get(_path(url))).status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_bulk_mints_missing_tags(self, async_client: AsyncClient, printer_factory):
        a = await printer_factory(name="A", serial_number="SERIALA00000001")
        b = await printer_factory(name="B", serial_number="SERIALB00000001")
        response = await async_client.post("/api/v1/plate-tags", json={"printer_ids": [a.id, b.id]})
        assert response.status_code == 200, response.text
        rows = response.json()
        assert {r["printer_id"] for r in rows} == {a.id, b.id}
        assert all(r["enabled"] and r["url"] for r in rows)


class TestPlateTagLink:
    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_get_shows_a_prompt_and_writes_nothing(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(name="Shifu")
        url = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag")).json()["url"]
        get_status, is_awaiting, set_awaiting = _gate(True)
        with get_status, is_awaiting, set_awaiting as mock_set:
            response = await async_client.get(_path(url))
        assert response.status_code == 200
        assert "Plate is clear" in response.text
        assert "Shifu" in response.text
        assert response.headers["cache-control"] == "no-store"
        mock_set.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_post_releases_the_gate(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(name="Shifu")
        url = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag")).json()["url"]
        get_status, is_awaiting, set_awaiting = _gate(True)
        with get_status, is_awaiting, set_awaiting as mock_set:
            response = await async_client.post(_path(url))
        assert response.status_code == 200
        assert "Plate cleared" in response.text
        mock_set.assert_called_once_with(printer.id, False)

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_post_while_printing_changes_nothing(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(name="Shifu")
        url = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag")).json()["url"]
        get_status, is_awaiting, set_awaiting = _gate(False, "RUNNING")
        with get_status, is_awaiting, set_awaiting as mock_set:
            page = await async_client.get(_path(url))
            response = await async_client.post(_path(url))
        assert "Nothing to clear" in page.text
        assert "printing" in page.text
        assert response.status_code == 200
        assert "Nothing to clear" in response.text
        mock_set.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_json_answers_the_app(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(name="Shifu", location="Rack 3")
        url = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag")).json()["url"]
        get_status, is_awaiting, set_awaiting = _gate(True)
        with get_status, is_awaiting, set_awaiting:
            response = await async_client.get(_path(url) + "?format=json")
        assert response.json() == {
            "printer_id": printer.id,
            "printer_name": "Shifu",
            "location": "Rack 3",
            "state": "FINISH",
            "awaiting_plate_clear": True,
        }

    @pytest.mark.asyncio
    @pytest.mark.integration
    async def test_wrong_token_or_printer_is_404(self, async_client: AsyncClient, printer_factory):
        printer = await printer_factory(name="Shifu")
        other = await printer_factory(name="Other", serial_number="SERIALOTHER0001")
        url = (await async_client.post(f"/api/v1/printers/{printer.id}/plate-tag")).json()["url"]
        token = url.rsplit("/", 1)[1]

        assert (await async_client.get(f"/api/v1/plate/{printer.id}/not-the-token")).status_code == 404
        # A valid token only works with its own printer.
        assert (await async_client.post(f"/api/v1/plate/{other.id}/{token}")).status_code == 404
        # A printer with no tag can't be opened with any token.
        assert (await async_client.get(f"/api/v1/plate/{other.id}/x")).status_code == 404

    def test_plate_links_exempt_from_auth_middleware(self):
        """Opened from a phone camera or NFC tap with no session: the token in
        the path is the credential, so the middleware must step aside."""
        from backend.app.main import PUBLIC_API_PREFIXES

        assert "/api/v1/plate/" in PUBLIC_API_PREFIXES

    def test_management_routes_are_not_public(self):
        from backend.app.main import PUBLIC_API_PATTERNS, PUBLIC_API_PREFIXES

        for path in ("/api/v1/printers/1/plate-tag", "/api/v1/plate-tags"):
            assert not any(path.startswith(p) for p in PUBLIC_API_PREFIXES)
            assert not any(p in path for p in PUBLIC_API_PATTERNS)
