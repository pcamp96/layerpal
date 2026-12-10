import { useEffect, useState } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import { X, Printer as PrinterIcon, Copy, RefreshCw, Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from './Button';
import { api, type PlateTag } from '../api/client';

interface PlateTagModalProps {
  /** Printers to show tags for. Printers without a tag get one when the modal opens. */
  printerIds: number[];
  onClose: () => void;
}

/**
 * Plate tags (LayerPal): a sticker on each printer that releases its
 * plate-clear gate. Scanning the QR code or tapping an NFC sticker written
 * with the same link opens a page that asks to confirm the plate is clear;
 * the LayerPal app handles the same link in-app. Print a sheet of these for
 * the whole farm from the bulk toolbar.
 */
export function PlateTagModal({ printerIds, onClose }: PlateTagModalProps) {
  const { t } = useTranslation();
  const [tags, setTags] = useState<PlateTag[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState<number | null>(null);
  const single = printerIds.length === 1;

  useEffect(() => {
    let cancelled = false;
    api
      .bulkPlateTags(printerIds)
      .then((rows) => !cancelled && setTags(rows))
      .catch((e: Error) => !cancelled && setError(e.message));
    return () => {
      cancelled = true;
    };
  }, [printerIds]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const replace = async (printerId: number) => {
    if (
      !window.confirm(
        t(
          'plateTags.replaceConfirm',
          'Replace this link? Stickers already on the printer stop working and need to be reprinted or rewritten.',
        ),
      )
    )
      return;
    setBusy(true);
    try {
      const fresh = await api.createPlateTag(printerId, true);
      setTags((rows) => rows?.map((r) => (r.printer_id === printerId ? fresh : r)) ?? null);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const copy = async (tag: PlateTag) => {
    if (!tag.url) return;
    try {
      await navigator.clipboard.writeText(tag.url);
      setCopied(tag.printer_id);
      window.setTimeout(() => setCopied(null), 1500);
    } catch {
      // Clipboard blocked (plain-HTTP origin): the URL is selectable below.
    }
  };

  const printable = (tags ?? []).filter((tag) => tag.url);

  return (
    <div className="fixed inset-0 bg-black/70 flex items-center justify-center z-50 p-4" onClick={onClose}>
      {/* Print only the label sheet. */}
      <style>{`
        @media print {
          body * { visibility: hidden !important; }
          .plate-tag-sheet, .plate-tag-sheet * { visibility: visible !important; }
          .plate-tag-sheet { position: absolute; left: 0; top: 0; width: 100%; background: #fff; }
          .plate-tag-label { break-inside: avoid; }
        }
      `}</style>
      <div
        className="bg-bambu-dark-secondary rounded-xl border border-bambu-dark-tertiary w-full max-w-3xl max-h-[90vh] flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between px-6 py-4 border-b border-bambu-dark-tertiary">
          <h2 className="text-lg font-semibold text-white">
            {single ? t('plateTags.title', 'Plate tag') : t('plateTags.titleMany', 'Plate tags')}
          </h2>
          <button onClick={onClose} className="text-bambu-gray hover:text-white" aria-label={t('common.close')}>
            <X className="w-5 h-5" />
          </button>
        </div>

        <div className="p-6 overflow-y-auto">
          <p className="text-sm text-bambu-gray mb-4">
            {t(
              'plateTags.caption',
              'Stick this on the printer. Scanning the QR code, or tapping an NFC sticker written with the same link, opens a page to confirm the plate is clear so the next queued print can start. The LayerPal app can scan it and write NFC stickers too. Anyone who can reach this server and has the sticker can clear this printer’s plate.',
            )}
          </p>

          {error && <p className="text-sm text-status-error mb-4">{error}</p>}
          {!tags && !error && (
            <div className="flex justify-center py-10">
              <Loader2 className="w-6 h-6 animate-spin text-bambu-gray" />
            </div>
          )}

          {tags && (
            <div className="plate-tag-sheet grid grid-cols-2 sm:grid-cols-3 gap-4">
              {printable.map((tag) => (
                <div
                  key={tag.printer_id}
                  className="plate-tag-label bg-white text-black rounded-lg p-3 flex flex-col items-center text-center"
                >
                  <QRCodeSVG value={tag.url!} size={single ? 200 : 140} level="M" marginSize={1} />
                  <div className="mt-2 font-semibold text-sm leading-tight">{tag.printer_name}</div>
                  {tag.location && <div className="text-xs text-gray-600">{tag.location}</div>}
                  <div className="text-[10px] text-gray-500 mt-1">
                    {t('plateTags.labelHint', 'Scan or tap when the plate is clear')}
                  </div>
                </div>
              ))}
            </div>
          )}

          {single && printable[0] && (
            <div className="mt-4 space-y-3">
              <code className="block text-xs text-bambu-gray break-all select-all bg-bambu-dark rounded p-2">
                {printable[0].url}
              </code>
              <div className="flex flex-wrap gap-2">
                <Button variant="secondary" size="sm" onClick={() => copy(printable[0])}>
                  <Copy className="w-4 h-4" />
                  {copied === printable[0].printer_id ? t('common.copied', 'Copied') : t('plateTags.copy', 'Copy link')}
                </Button>
                <Button variant="secondary" size="sm" disabled={busy} onClick={() => replace(printable[0].printer_id)}>
                  <RefreshCw className="w-4 h-4" />
                  {t('plateTags.replace', 'Replace link')}
                </Button>
              </div>
            </div>
          )}
        </div>

        <div className="flex justify-end gap-2 px-6 py-4 border-t border-bambu-dark-tertiary">
          <Button variant="secondary" onClick={onClose}>
            {t('common.close')}
          </Button>
          <Button onClick={() => window.print()} disabled={printable.length === 0}>
            <PrinterIcon className="w-4 h-4" />
            {t('plateTags.print', 'Print labels')}
          </Button>
        </div>
      </div>
    </div>
  );
}
