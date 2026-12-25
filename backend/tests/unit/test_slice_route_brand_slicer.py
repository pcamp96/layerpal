"""A brand's driver can name the slicer for its printers.

A brand whose printers only OrcaSlicer has profiles for (the stand-in brand
here) is sliced with the OrcaSlicer sidecar even on an install whose
``preferred_slicer`` is Bambu Studio. Every other printer still follows the
setting.
"""

import io
import json
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.app.api.routes.library import _run_slicer_with_fallback
from backend.app.core.printer_scope import ALL_PRINTERS
from backend.app.schemas.slicer import PresetRef, SliceRequest
from backend.app.services.printer_drivers import get_driver_spec, slicer_for_printer_profile
from backend.tests.driver_standin import STANDIN, STANDIN_MODEL, registered_standin

pytestmark = pytest.mark.unit

STANDIN_PRINTER = json.dumps(
    {
        "name": f"{STANDIN_MODEL} 0.6 nozzle",
        "printer_model": STANDIN_MODEL,
        "nozzle_diameter": ["0.6"],
    }
)
P1S_PRINTER = json.dumps({"name": "Bambu Lab P1S 0.4 nozzle", "printer_model": "Bambu Lab P1S"})
FLASHFORGE_PRINTER = json.dumps({"name": "Flashforge Creator 5 Pro 0.4 nozzle", "printer_model": "Creator 5 Pro"})


@pytest.fixture(autouse=True)
def standin_brand():
    """A brand that names OrcaSlicer."""
    with registered_standin():
        yield


ORCA_URL = "http://orca:3000"
BAMBU_URL = "http://bambu:3000"


class TestSlicerForPrinterProfile:
    def test_its_printers_are_sliced_with_orcaslicer(self):
        assert slicer_for_printer_profile(STANDIN_PRINTER) == "orcaslicer"

    def test_the_model_is_matched_without_regard_to_case_or_spaces(self):
        profile = json.dumps({"printer_model": "  stand-in 1 "})
        assert slicer_for_printer_profile(profile) == "orcaslicer"

    def test_bambu_and_flashforge_printers_follow_the_setting(self):
        assert slicer_for_printer_profile(P1S_PRINTER) is None
        assert slicer_for_printer_profile(FLASHFORGE_PRINTER) is None

    def test_a_profile_without_a_model_follows_the_setting(self):
        assert slicer_for_printer_profile(json.dumps({"name": f"{STANDIN_MODEL} 0.6 nozzle"})) is None
        assert slicer_for_printer_profile(json.dumps({"printer_model": ""})) is None
        assert slicer_for_printer_profile(json.dumps({"printer_model": 7})) is None

    def test_something_that_is_not_a_profile_follows_the_setting(self):
        assert slicer_for_printer_profile(None) is None
        assert slicer_for_printer_profile("") is None
        assert slicer_for_printer_profile("not json") is None
        assert slicer_for_printer_profile(json.dumps(["printer_model"])) is None

    def test_bambu_and_flashforge_name_none(self):
        assert get_driver_spec(STANDIN).slicer == "orcaslicer"
        assert get_driver_spec("bambu").slicer is None
        assert get_driver_spec("flashforge").slicer is None


def _sliced_3mf() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("3D/3dmodel.model", "<model/>")
    return buffer.getvalue()


class TestSliceRouteSidecar:
    """``_run_slicer_with_fallback`` sends the job to the sidecar the printer needs."""

    async def _sidecar_for(self, printer_json: str, preferred: str = "bambu_studio") -> str:
        from backend.app.services import slicer_api as slicer_api_module

        result = slicer_api_module.SliceResult(
            content=_sliced_3mf(), print_time_seconds=600, filament_used_g=4.0, filament_used_mm=1400.0
        )
        service = MagicMock()
        service.close = AsyncMock()
        service.slice_with_profiles = AsyncMock(return_value=result)
        service.slice_without_profiles = AsyncMock(return_value=result)

        settings = {
            "preferred_slicer": preferred,
            "orcaslicer_api_url": ORCA_URL,
            "bambu_studio_api_url": BAMBU_URL,
        }

        async def _setting(_db, key):
            return settings.get(key)

        async def _resolve(_db, _user, ref, slot):
            if slot == "printer":
                return printer_json
            if slot == "process":
                return json.dumps({"name": "process"})
            return json.dumps({"name": "Test PLA", "filament_type": ["PLA"]})

        request = SliceRequest(
            printer_preset=PresetRef(source="local", id="printer"),
            process_preset=PresetRef(source="local", id="process"),
            filament_presets=[PresetRef(source="local", id="pla")],
            export_3mf=True,
        )
        with (
            patch("backend.app.api.routes.settings.get_setting", new=AsyncMock(side_effect=_setting)),
            patch("backend.app.services.preset_resolver.resolve_preset_ref", new=AsyncMock(side_effect=_resolve)),
            patch("backend.app.services.loaded_filaments.loaded_filaments", new=AsyncMock(return_value=[])),
            patch.object(slicer_api_module, "SlicerApiService", return_value=service) as service_class,
            patch.object(slicer_api_module, "get_stall_timeout_seconds", new=AsyncMock(return_value=60.0)),
        ):
            await _run_slicer_with_fallback(
                SimpleNamespace(get=AsyncMock(return_value=None)),
                model_bytes=b"solid cube\nendsolid cube\n",
                model_filename="cube.stl",
                request=request,
                current_user_id=None,
                printer_scope=ALL_PRINTERS,
            )
        assert service.slice_with_profiles.await_count == 1
        return service_class.call_args.args[0]

    async def test_its_slice_goes_to_orcaslicer_when_bambu_studio_is_preferred(self):
        assert await self._sidecar_for(STANDIN_PRINTER, preferred="bambu_studio") == ORCA_URL

    async def test_its_slice_goes_to_orcaslicer_when_orcaslicer_is_preferred(self):
        assert await self._sidecar_for(STANDIN_PRINTER, preferred="orcaslicer") == ORCA_URL

    async def test_a_bambu_slice_still_follows_the_setting(self):
        assert await self._sidecar_for(P1S_PRINTER, preferred="bambu_studio") == BAMBU_URL
        assert await self._sidecar_for(P1S_PRINTER, preferred="orcaslicer") == ORCA_URL
