"""The vendor side of the printers API: listing drivers, and adding a printer of a given brand."""

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

PRINTER = {
    "name": "Vendor Test",
    "serial_number": "00M09A222222222",
    "ip_address": "192.168.1.101",
    "access_code": "12345678",
}


@pytest.fixture
def probe():
    with patch(
        "backend.app.services.printer_manager.printer_manager.test_connection",
        new=AsyncMock(return_value={"success": True, "state": "IDLE", "model": "X1C"}),
    ) as m:
        yield m


@pytest.mark.asyncio
@pytest.mark.integration
async def test_list_vendors(async_client: AsyncClient):
    response = await async_client.get("/api/v1/printers/vendors")
    assert response.status_code == 200
    vendors = response.json()
    assert vendors[0] == {"vendor": "bambu", "display_name": "Bambu Lab"}


@pytest.mark.asyncio
@pytest.mark.integration
async def test_create_defaults_to_bambu_and_probes_with_it(async_client: AsyncClient, probe):
    response = await async_client.post("/api/v1/printers/", json=PRINTER)
    assert response.status_code == 200
    assert response.json()["vendor"] == "bambu"
    assert probe.await_args.kwargs["vendor"] == "bambu"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_create_rejects_unknown_vendor_without_probing(async_client: AsyncClient, probe):
    response = await async_client.post("/api/v1/printers/", json={**PRINTER, "vendor": "nosuchbrand"})
    assert response.status_code == 422
    probe.assert_not_awaited()
