"""The vendor side of the printers API: listing drivers, and adding a printer of a given brand."""

from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient

from backend.tests.driver_standin import STANDIN, STANDIN_MODEL, registered_standin

PRINTER = {
    "name": "Vendor Test",
    "serial_number": "00M09A222222222",
    "ip_address": "192.168.1.101",
    "access_code": "12345678",
}


@pytest.fixture(autouse=True)
def standin_brand():
    """A brand that needs only an address, as a driver beyond Bambu and FlashForge may."""
    with registered_standin():
        yield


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
    assert vendors[0] == {
        "vendor": "bambu",
        "display_name": "Bambu Lab",
        "models": [],
        "other_models": False,
        "serial_number_required": True,
        "access_code_required": True,
        "access_code_max_length": 20,
        "address_has_port": False,
    }
    flashforge = next(v for v in vendors if v["vendor"] == "flashforge")
    assert flashforge["models"] == ["Creator 5 Pro"]
    assert flashforge["serial_number_required"] is True


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_brand_that_needs_only_an_address(async_client: AsyncClient):
    response = await async_client.get("/api/v1/printers/vendors")
    standin = next(v for v in response.json() if v["vendor"] == STANDIN)
    assert standin == {
        "vendor": STANDIN,
        "display_name": "Stand-in (HTTP)",
        "models": [STANDIN_MODEL],
        "other_models": True,
        "serial_number_required": False,
        "access_code_required": False,
        "access_code_max_length": 64,
        "address_has_port": True,
    }


@pytest.mark.asyncio
@pytest.mark.integration
async def test_add_printer_diagnostic_takes_the_brand(async_client: AsyncClient):
    from backend.app.schemas.printer import PrinterDiagnosticResult

    result = PrinterDiagnosticResult(ip_address="192.168.1.101", overall="ok", checks=[])
    with patch(
        "backend.app.api.routes.printers.run_connection_diagnostic", new=AsyncMock(return_value=result)
    ) as diagnose:
        response = await async_client.post(
            "/api/v1/printers/diagnostic", json={"ip_address": "192.168.1.101", "vendor": "flashforge"}
        )
    assert response.status_code == 200
    assert diagnose.await_args.kwargs["vendor"] == "flashforge"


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


BENCH = {"name": "Bench", "ip_address": "192.0.2.72", "vendor": STANDIN, "model": STANDIN_MODEL}


def _standin_probe(serial_number: str | None = "STANDIN-02005E00534A"):
    return patch(
        "backend.app.services.printer_manager.printer_manager.test_connection",
        new=AsyncMock(
            return_value={
                "success": True,
                "state": "IDLE",
                "model": None,
                "reason": None,
                "serial_number": serial_number,
            }
        ),
    )


@pytest.fixture
def no_connect():
    with patch(
        "backend.app.services.printer_manager.printer_manager.connect_printer", new=AsyncMock(return_value=True)
    ) as m:
        yield m


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_printer_is_stored_under_the_id_it_reports(async_client: AsyncClient, no_connect):
    with _standin_probe() as probe:
        response = await async_client.post("/api/v1/printers/", json=BENCH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["vendor"] == STANDIN
    assert body["serial_number"] == "STANDIN-02005E00534A"
    assert body["model"] == STANDIN_MODEL
    assert probe.await_args.kwargs["vendor"] == STANDIN
    assert probe.await_args.kwargs["serial_number"] == ""


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_printer_identified_that_way_is_added_once(async_client: AsyncClient, no_connect):
    with _standin_probe():
        first = await async_client.post("/api/v1/printers/", json=BENCH)
        second = await async_client.post("/api/v1/printers/", json={**BENCH, "name": "Bench again"})
    assert first.status_code == 200
    assert second.status_code == 400
    assert "already exists" in second.json()["detail"]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_printer_with_no_id_needs_one_typed_in(async_client: AsyncClient, no_connect):
    with _standin_probe(serial_number=None):
        response = await async_client.post("/api/v1/printers/", json=BENCH)
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "printer_serial_required"

    with _standin_probe(serial_number=None):
        response = await async_client.post("/api/v1/printers/", json={**BENCH, "serial_number": "bench-work"})
    assert response.status_code == 200
    assert response.json()["serial_number"] == "BENCH-WORK"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_an_address_keeps_its_port_where_the_brand_takes_one(async_client: AsyncClient, no_connect):
    with _standin_probe():
        response = await async_client.post("/api/v1/printers/", json={**BENCH, "ip_address": "192.0.2.72:7125"})
    assert response.status_code == 200
    assert response.json()["ip_address"] == "192.0.2.72:7125"


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_bambu_printer_still_needs_its_serial(async_client: AsyncClient, probe):
    response = await async_client.post("/api/v1/printers/", json={**PRINTER, "serial_number": ""})
    assert response.status_code == 422
    probe.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.integration
async def test_a_bambu_address_takes_no_port(async_client: AsyncClient, probe):
    response = await async_client.post("/api/v1/printers/", json={**PRINTER, "ip_address": "192.168.1.101:8883"})
    assert response.status_code == 422
    probe.assert_not_awaited()
