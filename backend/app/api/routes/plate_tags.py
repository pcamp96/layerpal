"""Plate tags (LayerPal): release a printer's plate-clear gate from a sticker.

A plate tag is a link stuck on the printer itself, printed as a QR code or
written to an NFC sticker. At a big farm the operator is standing at the
printer with the part in hand, and finding that printer among a hundred cards
is the slow part; a phone tap on the sticker skips it.

The link is ``{external_url}/api/v1/plate/{printer_id}/{token}``:

- Opened in a phone browser (camera scan, NFC tap) with no session, it shows
  the printer's name and state and a button to confirm the plate is clear.
  GET never writes -- NFC readers, link previews and prefetchers all issue
  GET -- so the release happens only on the page's POST.
- The LayerPal app recognises the same link when it scans one, checks it
  against its own server with ``?format=json``, and releases the gate through
  the authenticated ``POST /printers/{id}/clear-plate`` so the user's own
  permissions apply.

The token is the credential, the same way the one-tap outcome links work
(#1898). It grants one thing, releasing this printer's gate, and only while
the printer is waiting for it. Replacing the token retires every sticker for
that printer.
"""

from __future__ import annotations

import secrets
from html import escape as html_escape

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.api.routes.printers import release_plate_gate
from backend.app.api.routes.settings import get_external_base_url
from backend.app.core.auth import (
    RequestPrinterScope,
    RequirePermissionIfAuthEnabled,
    RequirePrinterPermissionIfAuthEnabled,
)
from backend.app.core.database import get_db
from backend.app.core.permissions import Permission
from backend.app.core.printer_scope import PrinterScope
from backend.app.models.printer import Printer
from backend.app.services.printer_manager import printer_manager

router = APIRouter(tags=["plate-tags"])

# 24 bytes -> 32 URL-safe characters (192 bits). Short enough that the whole
# link fits an NTAG213 sticker (144 bytes) with a long hostname.
_TOKEN_BYTES = 24


def _new_token() -> str:
    return secrets.token_urlsafe(_TOKEN_BYTES)


async def _plate_tag_url(db: AsyncSession, printer: Printer) -> str | None:
    if not printer.plate_tag_token:
        return None
    base = await get_external_base_url(db)
    return f"{base}/api/v1/plate/{printer.id}/{printer.plate_tag_token}"


class PlateTagResponse(BaseModel):
    printer_id: int
    printer_name: str
    location: str | None = None
    enabled: bool
    url: str | None = None


async def _response(db: AsyncSession, printer: Printer) -> PlateTagResponse:
    return PlateTagResponse(
        printer_id=printer.id,
        printer_name=printer.name,
        location=printer.location,
        enabled=bool(printer.plate_tag_token),
        url=await _plate_tag_url(db, printer),
    )


async def _get_printer(db: AsyncSession, printer_id: int) -> Printer:
    printer = (await db.execute(select(Printer).where(Printer.id == printer_id))).scalar_one_or_none()
    if printer is None:
        raise HTTPException(404, "Printer not found")
    return printer


# --------------------------------------------------------------------------
# Management (authenticated). Making a tag hands plate-release to anyone who
# can reach the sticker, so it takes printers:update, not printers:clear_plate.
# --------------------------------------------------------------------------


@router.get("/printers/{printer_id}/plate-tag", response_model=PlateTagResponse)
async def get_plate_tag(
    printer_id: int,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """The printer's plate tag link, or ``enabled: false`` when it has none."""
    return await _response(db, await _get_printer(db, printer_id))


@router.post("/printers/{printer_id}/plate-tag", response_model=PlateTagResponse)
async def create_plate_tag(
    printer_id: int,
    rotate: bool = False,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Turn the printer's plate tag on; ``?rotate=true`` replaces the link.

    Without ``rotate`` an existing tag is returned unchanged, so calling this
    twice never retires a sticker by accident.
    """
    printer = await _get_printer(db, printer_id)
    if rotate or not printer.plate_tag_token:
        printer.plate_tag_token = _new_token()
        await db.commit()
        await db.refresh(printer)
    return await _response(db, printer)


@router.delete("/printers/{printer_id}/plate-tag", response_model=PlateTagResponse)
async def delete_plate_tag(
    printer_id: int,
    _=RequirePrinterPermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Turn the printer's plate tag off. Every sticker for it stops working."""
    printer = await _get_printer(db, printer_id)
    printer.plate_tag_token = None
    await db.commit()
    await db.refresh(printer)
    return await _response(db, printer)


class BulkPlateTagRequest(BaseModel):
    printer_ids: list[int] | None = Field(
        default=None, description="Printers to include; omit for every printer the caller can see."
    )
    create_missing: bool = Field(default=True, description="Give printers without a tag one.")


@router.post("/plate-tags", response_model=list[PlateTagResponse])
async def bulk_plate_tags(
    body: BulkPlateTagRequest,
    _=RequirePermissionIfAuthEnabled(Permission.PRINTERS_UPDATE),
    printer_scope: PrinterScope = RequestPrinterScope,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Plate tags for many printers at once, for printing a sheet of labels."""
    query = select(Printer).order_by(Printer.location, Printer.name)
    if body.printer_ids is not None:
        query = query.where(Printer.id.in_(body.printer_ids))
    printers = [p for p in (await db.execute(query)).scalars().all() if printer_scope.allows(p.id)]

    changed = False
    if body.create_missing:
        for printer in printers:
            if not printer.plate_tag_token:
                printer.plate_tag_token = _new_token()
                changed = True
    if changed:
        await db.commit()
    return [await _response(db, p) for p in printers]


# --------------------------------------------------------------------------
# The sticker link (public: the token is the credential, see main.py).
# --------------------------------------------------------------------------


async def _printer_for_tag(db: AsyncSession, printer_id: int, token: str) -> Printer:
    printer = (await db.execute(select(Printer).where(Printer.id == printer_id))).scalar_one_or_none()
    # One answer for "no such printer", "no tag" and "wrong token", so the link
    # can't be used to probe which printer ids exist.
    if (
        printer is None
        or not printer.plate_tag_token
        or not secrets.compare_digest(printer.plate_tag_token.encode(), token.encode())
    ):
        raise HTTPException(404, "This plate tag is not valid. It may have been replaced or turned off.")
    return printer


def _state_of(printer_id: int) -> tuple[str | None, bool]:
    state = printer_manager.get_status(printer_id)
    awaiting = printer_manager.is_awaiting_plate_clear(printer_id)
    raw = state.state if state else None
    if not awaiting and raw in ("FINISH", "FAILED"):
        # The clear-plate route accepts these too (see release_plate_gate).
        awaiting = True
    return raw, awaiting


_STATE_WORDS = {
    "RUNNING": "printing",
    "PAUSE": "paused",
    "PREPARE": "getting ready to print",
    "SLICING": "getting ready to print",
    "IDLE": "idle",
    "FINISH": "finished",
    "FAILED": "stopped after a failed print",
}


def _page(glyph: str, heading: str, body: str, *, color: str = "#fff") -> HTMLResponse:
    html = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        "<meta name='robots' content='noindex'><title>Plate tag</title></head>"
        "<body style='font-family: system-ui, sans-serif; background:#1a1d21; color:#fff; display:flex;"
        " align-items:center; justify-content:center; min-height:90vh; margin:0'>"
        "<div style='text-align:center; padding:0 1.5rem; max-width:32rem'>"
        f"<div style='font-size:3rem; color:{color}'>{glyph}</div><h2>{heading}</h2>{body}</div></body></html>"
    )
    # A capability URL: never cached, never shared through a proxy.
    return HTMLResponse(html, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def _printer_line(printer: Printer) -> str:
    where = f" &middot; {html_escape(printer.location)}" if printer.location else ""
    return f"<p style='color:#9ca3af'>{html_escape(printer.name)}{where}</p>"


@router.get("/plate/{printer_id}/{token}")
async def plate_tag_page(
    printer_id: int,
    token: str,
    format: str | None = None,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """What a scanned or tapped plate tag opens. Writes nothing.

    ``?format=json`` answers the LayerPal app, which checks that a link it
    scanned belongs to the server it is signed in to before it asks the user
    to confirm.
    """
    printer = await _printer_for_tag(db, printer_id, token)
    raw, awaiting = _state_of(printer.id)

    if format == "json":
        return JSONResponse(
            {
                "printer_id": printer.id,
                "printer_name": printer.name,
                "location": printer.location,
                "state": raw,
                "awaiting_plate_clear": awaiting,
            },
            headers={"Cache-Control": "no-store"},
        )

    if not awaiting:
        doing = _STATE_WORDS.get(raw or "", "not connected" if raw is None else raw.lower())
        return _page(
            "&#8505;",
            "Nothing to clear",
            _printer_line(printer) + f"<p style='color:#9ca3af'>This printer is {html_escape(doing)} and is not"
            " waiting for its plate to be cleared.</p>",
            color="#9ca3af",
        )

    # No action attribute: the form posts back to the URL the page came from,
    # so it works behind a reverse proxy and on a host external_url doesn't name.
    form = (
        "<form method='post'>"
        "<button type='submit' style='font: inherit; font-size:1.1rem; padding:0.9rem 2rem;"
        " border:0; border-radius:0.5rem; background:#00ae42; color:#fff'>Plate is clear</button>"
        "</form>"
    )
    return _page(
        "&#9634;",
        "Clear the plate?",
        _printer_line(printer) + "<p style='color:#9ca3af'>Confirm the build plate is empty and back in place."
        " The next queued print may start right away.</p>" + form,
    )


@router.post("/plate/{printer_id}/{token}")
async def plate_tag_release(
    printer_id: int,
    token: str,
    db: AsyncSession = Depends(get_db, scope="function"),
):
    """Release the plate-clear gate from the plate tag page's button."""
    printer = await _printer_for_tag(db, printer_id, token)
    try:
        await release_plate_gate(db, printer.id)
    except HTTPException as exc:
        if exc.status_code != 400:
            raise
        return _page(
            "&#8505;",
            "Nothing to clear",
            _printer_line(printer) + "<p style='color:#9ca3af'>This printer isn't waiting for its plate to be"
            " cleared. Someone may have cleared it already.</p>",
            color="#9ca3af",
        )
    return _page(
        "&#10003;",
        "Plate cleared",
        _printer_line(printer) + "<p style='color:#9ca3af'>The next queued print will start shortly."
        " You can close this page.</p>",
        color="#00ae42",
    )
