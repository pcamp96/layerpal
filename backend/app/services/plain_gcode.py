"""Plain ``.gcode`` files: which printers print them, and what they say about themselves.

Bambu and FlashForge printers take G-code only inside a sliced 3MF
(``.gcode.3mf``). A Klipper printer runs the ``.gcode`` a slicer exports as it
is, and for such a printer a slicer may offer no 3MF export at all.

The library holds files for every printer, so an upload is accepted when some
printer can print it, and each step that gives a job its printer checks that
one: the queue routes refuse the pair, and the dispatch checks again before
anything is sent.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models.printer import Printer
from backend.app.services.klipper_local import GCODE_HEAD_BYTES, GCODE_TAIL_BYTES, gcode_comment_metadata
from backend.app.services.printer_drivers import available_vendors, takes_plain_gcode
from backend.app.utils.printer_models import normalize_printer_model

logger = logging.getLogger(__name__)


def is_plain_gcode(filename: str | Path | None) -> bool:
    """Is this a plain ``.gcode`` file, by name? A ``.gcode.3mf`` is not."""
    return str(filename or "").lower().endswith(".gcode")


def _refusal(target: str) -> str:
    return (
        f"This file is plain G-code (.gcode), which {target} can't print: it needs a sliced .gcode.3mf. "
        "Export it from your slicer as .gcode.3mf, or pick a printer that prints .gcode files."
    )


def plain_gcode_refusal(filename: str | Path | None, printer: Any) -> str | None:
    """Why this printer can't print the file because it is plain G-code, or None when that is no obstacle."""
    if not is_plain_gcode(filename) or takes_plain_gcode(printer):
        return None
    return _refusal(printer.name)


async def plain_gcode_model_refusal(db: AsyncSession, filename: str | Path | None, model: str | None) -> str | None:
    """``plain_gcode_refusal`` for a job that any active printer of a model may take."""
    if not model or not is_plain_gcode(filename):
        return None
    printers = (
        (
            await db.execute(
                select(Printer).where(func.lower(Printer.model) == model.lower()).where(Printer.is_active == True)  # noqa: E712
            )
        )
        .scalars()
        .all()
    )
    if all(takes_plain_gcode(printer) for printer in printers):
        return None
    return _refusal(f"a {model}")


async def plain_gcode_printer_exists(db: AsyncSession) -> bool:
    """Is any saved printer one that prints plain G-code?"""
    vendors = [spec.vendor for spec in available_vendors() if spec.plain_gcode]
    found = await db.execute(select(Printer.id).where(func.lower(func.trim(Printer.vendor)).in_(vendors)).limit(1))
    return found.scalar_one_or_none() is not None


_PRINTER_MODEL = re.compile(r"^; printer_model = (.+)$", re.M)
_NOZZLE_DIAMETER = re.compile(r"^; nozzle_diameter = ([\d.]+)", re.M)
_FILAMENT_TYPE = re.compile(r"^; filament_type = (.+)$", re.M)
_FILAMENT_GRAMS = re.compile(r"^; filament used \[g\] = ([\d., ]+)$", re.M)
_FILAMENT_MM = re.compile(r"^; filament used \[mm\] = ([\d., ]+)$", re.M)


def _amounts(pattern: re.Pattern[str], text: str) -> list[float]:
    """One amount per filament from a "; filament used [g] = 12.5, 0.00" comment."""
    match = pattern.search(text)
    if not match:
        return []
    try:
        return [float(value) for value in match.group(1).split(",") if value.strip()]
    except ValueError:
        return []


def read_plain_gcode_metadata(file_path: Path) -> dict[str, Any]:
    """What a slicer wrote about the print into a plain G-code file.

    Under the keys ``ThreeMFParser`` uses for a 3MF. Read from the comments at
    both ends, where OrcaSlicer and PrusaSlicer put them; a file without them
    gives an empty dict.
    """
    try:
        with open(file_path, "rb") as handle:
            head = handle.read(GCODE_HEAD_BYTES)
            size = handle.seek(0, 2)
            handle.seek(max(len(head), size - GCODE_TAIL_BYTES))
            tail = handle.read()
    except OSError as exc:
        logger.warning("Could not read G-code comments of %s: %s", file_path, exc)
        return {}
    head_text, tail_text = (part.decode("utf-8", errors="ignore").replace("\r\n", "\n") for part in (head, tail))
    text = f"{head_text}\n{tail_text}"

    metadata: dict[str, Any] = {}
    comments = gcode_comment_metadata(head_text, tail_text)
    if "layer_count" in comments:
        metadata["total_layers"] = int(comments["layer_count"])
    if "layer_height" in comments:
        metadata["layer_height"] = comments["layer_height"]
    if "estimated_time" in comments:
        metadata["print_time_seconds"] = int(comments["estimated_time"])
    if match := _PRINTER_MODEL.search(text):
        if model := normalize_printer_model(match.group(1).strip()):
            metadata["sliced_for_model"] = model
    if match := _NOZZLE_DIAMETER.search(text):
        try:
            metadata["nozzle_diameter"] = float(match.group(1))
        except ValueError:
            pass  # Malformed value: the file says nothing about its nozzle

    grams = _amounts(_FILAMENT_GRAMS, text)
    if sum(grams) > 0:
        metadata["filament_used_grams"] = round(sum(grams), 2)
    millimetres = _amounts(_FILAMENT_MM, text)
    if sum(millimetres) > 0:
        metadata["filament_used_mm"] = round(sum(millimetres), 2)
    if match := _FILAMENT_TYPE.search(text):
        types = [name.strip() for name in match.group(1).split(";")]
        # Every filament of the project is listed; keep those the print uses.
        used = grams or millimetres
        if len(used) == len(types) and sum(used) > 0:
            types = [name for name, amount in zip(types, used, strict=True) if amount > 0]
        if types := list(dict.fromkeys(name for name in types if name)):
            metadata["filament_type"] = ", ".join(types)
    return metadata


def extract_gcode_thumbnail(file_path: Path) -> bytes | None:
    """Extract embedded thumbnail from gcode file.

    Supports PrusaSlicer/BambuStudio format:
    ; thumbnail begin WxH SIZE
    ; base64data...
    ; thumbnail end
    """
    try:
        thumbnail_data = None
        in_thumbnail = False
        thumbnail_lines = []
        best_size = 0

        with open(file_path, errors="ignore") as f:
            # Only read first 50KB for performance (thumbnails are at the start)
            content = f.read(50000)

        for line in content.split("\n"):
            line = line.strip()

            # Check for thumbnail start
            if line.startswith("; thumbnail begin"):
                in_thumbnail = True
                thumbnail_lines = []
                # Parse dimensions: "; thumbnail begin 300x300 12345"
                match = re.search(r"(\d+)x(\d+)", line)
                if match:
                    width = int(match.group(1))
                    # Prefer larger thumbnails (up to 300px)
                    if width > best_size and width <= 300:
                        best_size = width
                continue

            # Check for thumbnail end
            if line.startswith("; thumbnail end"):
                if in_thumbnail and thumbnail_lines:
                    try:
                        # Decode the base64 data
                        b64_data = "".join(thumbnail_lines)
                        decoded = base64.b64decode(b64_data)
                        # Only keep if this is the best size or first valid thumbnail
                        if thumbnail_data is None or best_size > 0:
                            thumbnail_data = decoded
                    except (binascii.Error, ValueError):
                        pass  # Skip thumbnail with invalid base64 data
                in_thumbnail = False
                thumbnail_lines = []
                continue

            # Collect thumbnail data
            if in_thumbnail and line.startswith(";"):
                # Remove the leading "; " or ";"
                data_line = line[1:].strip()
                if data_line:
                    thumbnail_lines.append(data_line)

        return thumbnail_data
    except Exception as e:
        logger.warning("Failed to extract gcode thumbnail: %s", e)
        return None
