"""The FTPS helpers send a printer without an FTPS server to its driver's file store.

Every caller of ``bambu_ftp`` (the queue, the file manager, archiving) passes
an address, access code and model. A printer whose driver has a file store
(FlashForge) never gets an FTPS connection.
"""

from unittest.mock import MagicMock, patch

import pytest

from backend.app.services import bambu_ftp
from backend.app.services.bambu_ftp import DeleteResult
from backend.app.services.flashforge_local import FlashForgeFiles
from backend.app.services.printer_drivers import forget_printer_address, note_printer_address

ADDRESS = "192.0.2.72"
PRINTER_ID = 72


@pytest.fixture(autouse=True)
def flashforge_at_the_address():
    note_printer_address(PRINTER_ID, ADDRESS, "flashforge")
    yield
    forget_printer_address(PRINTER_ID)


@pytest.fixture
def no_ftps():
    with patch.object(bambu_ftp, "BambuFTPClient", side_effect=AssertionError("FTPS used")) as client:
        yield client


async def test_upload(no_ftps, tmp_path):
    source = tmp_path / "job.gcode.3mf"
    source.write_bytes(b"PK")
    progress = MagicMock()
    with patch.object(FlashForgeFiles, "upload", return_value=True) as upload:
        assert await bambu_ftp.upload_file_async(ADDRESS, "", source, "/job.3mf", progress_callback=progress) is True
    upload.assert_called_once_with(source, "/job.3mf", progress_callback=progress)


async def test_a_failed_upload(no_ftps, tmp_path):
    source = tmp_path / "job.gcode"
    source.write_bytes(b"G28\n")
    with patch.object(FlashForgeFiles, "upload", return_value=False):
        assert await bambu_ftp.upload_file_async(ADDRESS, "", source, "/job.gcode") is False


async def test_list(no_ftps):
    entries = [{"name": "Bracket.gcode", "is_directory": False, "size": 10, "mtime": None}]
    with patch.object(FlashForgeFiles, "list_files", return_value=entries) as list_files:
        assert await bambu_ftp.list_files_async(ADDRESS, "", "/") == entries
        result = await bambu_ftp.list_files_result_async(ADDRESS, "", "/")
    assert result.available is True
    assert result.files == entries
    assert list_files.call_count == 2


async def test_an_unreachable_printer_lists_nothing(no_ftps):
    with patch.object(FlashForgeFiles, "list_files", return_value=None):
        result = await bambu_ftp.list_files_result_async(ADDRESS, "", "/")
    assert result.available is False


@pytest.mark.parametrize(("deleted", "result"), [(True, DeleteResult.DELETED), (False, DeleteResult.FAILED)])
async def test_delete(no_ftps, deleted, result):
    with patch.object(FlashForgeFiles, "delete_file", return_value=deleted) as delete_file:
        assert await bambu_ftp.delete_file_async(ADDRESS, "", "/Bracket.gcode") is result
    delete_file.assert_called_once_with("/Bracket.gcode")


async def test_a_file_that_is_not_there(no_ftps):
    """Not there is its own answer, so the cleanup after a print doesn't retry it."""
    with patch.object(FlashForgeFiles, "delete_file", side_effect=FileNotFoundError("/Bracket.3mf")):
        assert await bambu_ftp.delete_file_async(ADDRESS, "", "/Bracket.3mf") is DeleteResult.NOT_FOUND


async def test_download_bytes(no_ftps):
    with patch.object(FlashForgeFiles, "download_file", return_value=b"G28\n"):
        assert await bambu_ftp.download_file_bytes_async(ADDRESS, "", "/Bracket.gcode") == b"G28\n"


async def test_download_to_a_file(no_ftps, tmp_path):
    target = tmp_path / "out.gcode"
    with patch.object(FlashForgeFiles, "download_file", return_value=b"G28\n"):
        assert await bambu_ftp.download_file_async(ADDRESS, "", "/Bracket.gcode", target) is True
    assert target.read_bytes() == b"G28\n"


async def test_storage(no_ftps):
    with patch.object(FlashForgeFiles, "storage_info", return_value={"used_bytes": 1, "free_bytes": 2}):
        assert await bambu_ftp.get_storage_info_async(ADDRESS, "") == {"used_bytes": 1, "free_bytes": 2}


def test_a_bambu_printer_has_no_driver_store():
    assert bambu_ftp._driver_files("192.0.2.99", "12345678", "X1C") is None


def test_a_flashforge_printer_is_found_by_model_before_it_connects():
    forget_printer_address(PRINTER_ID)
    assert isinstance(bambu_ftp._driver_files(ADDRESS, "", "Creator 5 Pro"), FlashForgeFiles)
