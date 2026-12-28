"""Plain ``.gcode`` files through the library and the queue: taken for a printer that prints them, kept off the rest."""

import base64
import io
import zipfile

import pytest
from httpx import AsyncClient

from backend.app.models.archive import PrintArchive
from backend.app.models.library import LibraryFile
from backend.app.models.print_queue import PrintQueueItem
from backend.app.services.archive import ArchiveService

GIGA = "Elegoo OrangeStorm Giga"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
COMMENTS = f"""; total layer number: 12
; thumbnail begin 160x160 {len(base64.b64encode(PNG))}
; {base64.b64encode(PNG).decode()}
; thumbnail end
G28
; filament used [g] = 20.50
; estimated printing time (normal mode) = 1h 2m 3s
; filament_type = PLA
; nozzle_diameter = 0.6
"""
GIGA_GCODE = (COMMENTS + f"; printer_model = {GIGA}\n").encode()
# Says nothing about its printer, so only the file format can keep it off one.
UNNAMED_GCODE = COMMENTS.encode()

pytestmark = [pytest.mark.asyncio, pytest.mark.integration]


@pytest.fixture
def giga(printer_factory):
    async def make(**kwargs):
        defaults = {
            "name": "Giga",
            "vendor": "klipper",
            "model": GIGA,
            "serial_number": "KLIPPER-02005E00534A",
            "access_code": "",
            "ip_address": "192.0.2.72",
        }
        return await printer_factory(**{**defaults, **kwargs})

    return make


async def upload(client: AsyncClient, content: bytes = GIGA_GCODE, name: str = "hex.gcode", **params):
    files = {"file": (name, content, "application/octet-stream")}
    return await client.post("/api/v1/library/files", files=files, params=params)


async def uploaded_id(client: AsyncClient, content: bytes = UNNAMED_GCODE, name: str = "hex.gcode") -> int:
    response = await upload(client, content, name)
    assert response.status_code == 200, response.text
    return response.json()["id"]


async def test_taken_once_a_printer_prints_it(async_client, db_session, giga):
    await giga()
    response = await upload(async_client)

    assert response.status_code == 200, response.text
    row = await db_session.get(LibraryFile, response.json()["id"])
    assert row.file_type == "gcode"
    assert row.thumbnail_path
    assert row.file_metadata == {
        "total_layers": 12,
        "print_time_seconds": 3723,
        "sliced_for_model": GIGA,
        "nozzle_diameter": 0.6,
        "filament_used_grams": 20.5,
        "filament_type": "PLA",
    }


@pytest.mark.parametrize("vendor", ["bambu", "flashforge"])
async def test_refused_when_no_printer_prints_it(async_client, printer_factory, vendor):
    await printer_factory(vendor=vendor)
    response = await upload(async_client)
    assert response.status_code == 400
    assert "gcode.3mf" in response.json()["detail"]


async def test_a_printer_takes_only_what_it_prints(async_client, db_session, giga, printer_factory):
    klipper, p1s = await giga(), await printer_factory(name="Office P1S", model="P1S")

    assert (await upload(async_client, printer_id=klipper.id)).status_code == 200
    refused = await upload(async_client, name="other.gcode", printer_id=p1s.id)
    assert refused.status_code == 400
    assert "Office P1S" in refused.json()["detail"]
    assert (await upload(async_client, name="third.gcode", printer_id=9999)).status_code == 404


async def test_a_gcode_file_in_a_zip_carries_its_metadata(async_client, db_session, giga):
    await giga()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hex.gcode", GIGA_GCODE)
    response = await async_client.post(
        "/api/v1/library/files/extract-zip", files={"file": ("parts.zip", buffer.getvalue(), "application/zip")}
    )
    assert response.status_code == 200, response.text
    row = await db_session.get(LibraryFile, response.json()["files"][0]["file_id"])
    assert row.file_metadata["sliced_for_model"] == GIGA


async def test_queued_only_for_a_printer_that_prints_it(async_client, giga, printer_factory):
    klipper, p1s = await giga(), await printer_factory(name="Office P1S", model="P1S")
    file_id = await uploaded_id(async_client)

    for target in ({"printer_id": klipper.id}, {"target_model": GIGA}):
        response = await async_client.post("/api/v1/queue/", json={"library_file_id": file_id, **target})
        assert response.status_code == 200, response.text
    for target, named in (({"printer_id": p1s.id}, "Office P1S"), ({"target_model": "P1S"}, "a P1S")):
        response = await async_client.post("/api/v1/queue/", json={"library_file_id": file_id, **target})
        assert response.status_code == 400
        assert named in response.json()["detail"]
        assert "plain G-code" in response.json()["detail"]


async def test_several_files_queued_at_once(async_client, giga, printer_factory):
    klipper, p1s = await giga(), await printer_factory(name="Office P1S", model="P1S")
    file_id = await uploaded_id(async_client)

    url = "/api/v1/library/files/add-to-queue"
    refused = await async_client.post(url, json={"file_ids": [file_id], "printer_id": p1s.id})
    assert refused.status_code == 400
    assert "Office P1S" in refused.json()["detail"]["errors"][0]["error"]
    added = (await async_client.post(url, json={"file_ids": [file_id], "printer_id": klipper.id})).json()
    assert len(added["added"]) == 1
    assert added["errors"] == []


async def test_not_one_of_several_alternatives_for_another_printer(async_client, giga, printer_factory):
    await giga()
    await printer_factory(model="P1S")
    file_id = await uploaded_id(async_client)

    refused = await async_client.post(
        "/api/v1/queue/", json={"variants": [{"library_file_id": file_id, "target_model": "P1S"}]}
    )
    assert refused.status_code == 400
    assert "plain G-code" in refused.json()["detail"]


async def test_a_queued_job_cant_be_moved_to_a_printer_that_cant(async_client, db_session, giga, printer_factory):
    klipper, p1s = await giga(), await printer_factory(name="Office P1S", model="P1S")
    file_id = await uploaded_id(async_client)
    created = await async_client.post("/api/v1/queue/", json={"library_file_id": file_id, "printer_id": klipper.id})
    item_id = created.json()["id"]

    for change in ({"printer_id": p1s.id}, {"printer_id": None, "target_model": "P1S"}):
        response = await async_client.patch(f"/api/v1/queue/{item_id}", json=change)
        assert response.status_code == 400, change
        assert "plain G-code" in response.json()["detail"]
    bulk = await async_client.patch("/api/v1/queue/bulk", json={"item_ids": [item_id], "printer_id": p1s.id})
    assert bulk.status_code == 200, bulk.text
    assert bulk.json()["updated_count"] == 0

    item = await db_session.get(PrintQueueItem, item_id, populate_existing=True)
    assert item.printer_id == klipper.id


async def test_the_archive_reads_the_gcode_itself(db_session, giga, tmp_path):
    klipper = await giga()
    source = tmp_path / "hex.gcode"
    source.write_bytes(GIGA_GCODE)

    archive = await ArchiveService(db_session).archive_print(printer_id=klipper.id, source_file=source)

    assert isinstance(archive, PrintArchive)
    assert archive.filename == "hex.gcode"
    assert archive.sliced_for_model == GIGA
    assert archive.print_time_seconds == 3723
    assert archive.filament_used_grams == 20.5
    assert archive.filament_type == "PLA"
    assert archive.nozzle_diameter == 0.6
    assert archive.total_layers == 12
    assert archive.thumbnail_path


async def test_the_viewer_shows_an_archived_gcode_file(async_client, db_session, giga, tmp_path):
    klipper = await giga()
    source = tmp_path / "hex.gcode"
    source.write_bytes(GIGA_GCODE)
    archive = await ArchiveService(db_session).archive_print(printer_id=klipper.id, source_file=source)
    assert archive is not None
    url = f"/api/v1/archives/{archive.id}"

    capabilities = (await async_client.get(f"{url}/capabilities")).json()
    assert (capabilities["has_gcode"], capabilities["has_model"]) == (True, False)
    for query in ("", "?plate=1"):
        assert (await async_client.get(f"{url}/gcode{query}")).content == GIGA_GCODE
    assert (await async_client.get(f"{url}/gcode?plate=2")).status_code == 404
    # What the print dialog asks of a file it is about to print again.
    for part in ("plates", "filament-requirements"):
        assert (await async_client.get(f"{url}/{part}")).status_code == 200, part
