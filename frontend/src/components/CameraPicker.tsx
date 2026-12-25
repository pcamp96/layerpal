import { useTranslation } from 'react-i18next';
import type { PrinterCamera } from '../api/client';
import { cameraLabel } from '../hooks/usePrinterCameras';

interface CameraPickerProps {
  cameras: PrinterCamera[];
  value: string | undefined;
  onChange: (cameraId: string) => void;
  disabled?: boolean;
  compact?: boolean;
}

/** Picks which of a printer's cameras to watch. Shown only when it has more than one. */
export function CameraPicker({ cameras, value, onChange, disabled, compact }: CameraPickerProps) {
  const { t } = useTranslation();
  if (cameras.length < 2) return null;
  return (
    <select
      value={value ?? cameras[0].id}
      onChange={(event) => onChange(event.target.value)}
      disabled={disabled}
      aria-label={t('camera.cameras.choose')}
      title={t('camera.cameras.choose')}
      data-testid="camera-picker"
      className={`max-w-[10rem] truncate rounded border border-bambu-dark-tertiary bg-bambu-dark text-white focus:border-bambu-green focus:outline-none disabled:opacity-50 ${
        compact ? 'px-1 py-0.5 text-[11px]' : 'px-2 py-1 text-xs'
      }`}
    >
      {cameras.map((camera, index) => (
        <option key={camera.id} value={camera.id}>
          {cameraLabel(camera, index, t)}
        </option>
      ))}
    </select>
  );
}
