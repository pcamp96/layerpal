import { useQuery } from '@tanstack/react-query';
import type { TFunction } from 'i18next';
import { api, type PrinterCamera } from '../api/client';

/**
 * A printer's cameras, the main one first (GET /printers/{id}/cameras).
 * Empty until they have loaded, or when they can't be listed: the viewers
 * then show the main camera as before.
 */
export function usePrinterCameras(printerId: number, enabled = true): PrinterCamera[] {
  const { data } = useQuery({
    queryKey: ['printerCameras', printerId],
    queryFn: () => api.getPrinterCameras(printerId),
    enabled: enabled && printerId > 0,
    staleTime: 60_000,
    retry: false,
  });
  return data?.cameras ?? [];
}

/** What to call a camera: the printer's name for it, else what it is. */
export function cameraLabel(camera: PrinterCamera, index: number, t: TFunction): string {
  if (camera.name) return camera.name;
  if (camera.kind === 'external') return t('camera.cameras.external');
  return index === 0 ? t('camera.cameras.printer') : t('camera.cameras.numbered', { n: index + 1 });
}

/** The camera's turn and flips as CSS transform functions, after zoom and pan. */
export function cameraOrientation(camera: PrinterCamera | undefined, fallbackRotation?: number | null): string {
  const rotation = camera ? camera.rotation : fallbackRotation || 0;
  let transform = `rotate(${rotation}deg)`;
  if (camera?.flip_horizontal) transform += ' scaleX(-1)';
  if (camera?.flip_vertical) transform += ' scaleY(-1)';
  return transform;
}

/** The camera to show: the one picked, else the main one. */
export function selectedCamera(cameras: PrinterCamera[], cameraId: string | null): PrinterCamera | undefined {
  return cameras.find((camera) => camera.id === cameraId) ?? cameras[0];
}

/** ``&camera=<id>`` for a camera that isn't the main one; nothing for the main one. */
export function cameraParam(cameras: PrinterCamera[], cameraId: string | null): string {
  if (!cameraId || cameraId === cameras[0]?.id) return '';
  return `&camera=${encodeURIComponent(cameraId)}`;
}
