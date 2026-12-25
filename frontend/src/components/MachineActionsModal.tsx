import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { Loader2, Wrench, X } from 'lucide-react';
import { api, type MachineAction } from '../api/client';
import { useToast } from '../contexts/ToastContext';
import { ConfirmModal } from './ConfirmModal';

// Actions the server names by id; a macro carries its own name.
const KNOWN_ACTIONS = [
  'home',
  'z_tilt',
  'quad_gantry_level',
  'bed_mesh',
  'save_config',
  'motors_off',
  'firmware_restart',
] as const;

function isKnown(id: string): id is (typeof KNOWN_ACTIONS)[number] {
  return (KNOWN_ACTIONS as readonly string[]).includes(id);
}

function actionName(action: MachineAction, t: TFunction): string {
  return isKnown(action.id) ? t(`printers.machineActions.actions.${action.id}.name`) : action.name || action.id;
}

function actionDescription(action: MachineAction, t: TFunction): string {
  return isKnown(action.id) ? t(`printers.machineActions.actions.${action.id}.description`) : action.description;
}

const GROUPS: Array<MachineAction['kind']> = ['calibration', 'system', 'macro'];

interface MachineActionsModalProps {
  printerId: number;
  printerName: string;
  canControl: boolean;
  onClose: () => void;
}

/**
 * What can be run on a Klipper printer by hand: homing, the calibrations it
 * has (Z tilt, a bed mesh), saving their results, restarting the firmware and
 * the printer's own macros. Each asks first: they move or restart the printer.
 */
export function MachineActionsModal({ printerId, printerName, canControl, onClose }: MachineActionsModalProps) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState<MachineAction | null>(null);

  const { data, isLoading, isError } = useQuery({
    queryKey: ['machineActions', printerId],
    queryFn: () => api.getMachineActions(printerId),
    refetchInterval: 5000,
  });

  const runMutation = useMutation({
    mutationFn: (action: MachineAction) => api.runMachineAction(printerId, action.id),
    onSuccess: (_result, action) => {
      showToast(t('printers.machineActions.started', { name: actionName(action, t) }));
      setConfirming(null);
      queryClient.invalidateQueries({ queryKey: ['machineActions', printerId] });
      queryClient.invalidateQueries({ queryKey: ['printerStatus', printerId] });
    },
    onError: (error: Error) => {
      setConfirming(null);
      showToast(error.message || t('printers.toast.failedToSendCommand'), 'error');
    },
  });

  const actions = data?.actions ?? [];

  return (
    <>
      <div
        className="fixed inset-0 z-50 flex items-center justify-center p-4"
        onClick={onClose}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && !confirming) onClose();
        }}
        tabIndex={-1}
        ref={(element) => element?.focus()}
      >
        <div className="absolute inset-0 bg-black/55" />
        <section
          className="relative z-10 flex max-h-[88vh] w-full max-w-[520px] flex-col overflow-hidden rounded-lg border border-gray-200 bg-white shadow-2xl dark:border-bambu-dark-tertiary dark:bg-bambu-dark"
          onClick={(event) => event.stopPropagation()}
          aria-label={t('printers.machineActions.title')}
          data-testid="machine-actions-modal"
        >
          <header className="flex items-center justify-between border-b border-gray-200 bg-gray-50 px-4 py-3 dark:border-bambu-dark-tertiary dark:bg-bambu-dark">
            <div className="flex items-center gap-2">
              <Wrench className="h-5 w-5 text-bambu-green" />
              <div>
                <h2 className="text-sm font-semibold text-gray-900 dark:text-white">{t('printers.machineActions.title')}</h2>
                <p className="text-xs text-gray-500 dark:text-bambu-gray">{printerName}</p>
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label={t('common.close')}
              className="rounded p-1 text-gray-500 hover:text-gray-900 dark:text-bambu-gray dark:hover:text-white"
            >
              <X className="h-5 w-5" />
            </button>
          </header>

          <div className="min-h-0 flex-1 overflow-y-auto px-4 py-3">
            {isLoading && (
              <div className="flex justify-center py-6">
                <Loader2 className="h-5 w-5 animate-spin text-bambu-gray" />
              </div>
            )}
            {isError && <p className="py-4 text-sm text-red-500">{t('printers.machineActions.loadFailed')}</p>}
            {GROUPS.map((group) => {
              const inGroup = actions.filter((action) => action.kind === group);
              if (inGroup.length === 0) return null;
              return (
                <div key={group} className="mb-3 last:mb-0">
                  <h3 className="mb-1.5 text-[11px] font-medium uppercase tracking-wider text-gray-500 dark:text-bambu-gray">
                    {t(`printers.machineActions.groups.${group}`)}
                  </h3>
                  <ul className="space-y-1.5">
                    {inGroup.map((action) => {
                      const description = actionDescription(action, t);
                      return (
                        <li
                          key={action.id}
                          className="flex items-center gap-3 rounded-lg border border-gray-200 px-3 py-2 dark:border-bambu-dark-tertiary"
                        >
                          <div className="min-w-0 flex-1">
                            <p className="truncate text-sm text-gray-900 dark:text-white">{actionName(action, t)}</p>
                            {description && (
                              <p className="text-xs text-gray-500 dark:text-bambu-gray">{description}</p>
                            )}
                          </div>
                          <button
                            type="button"
                            disabled={!canControl || !action.available || runMutation.isPending}
                            onClick={() => setConfirming(action)}
                            title={
                              !canControl
                                ? t('printers.permission.noControl')
                                : action.available
                                  ? undefined
                                  : t('printers.machineActions.unavailable')
                            }
                            className="shrink-0 rounded-md bg-bambu-green px-3 py-1.5 text-xs font-semibold text-white hover:bg-bambu-green-dark disabled:cursor-not-allowed disabled:opacity-40"
                          >
                            {t('printers.machineActions.run')}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              );
            })}
          </div>
        </section>
      </div>

      {confirming && (
        <ConfirmModal
          variant="warning"
          title={actionName(confirming, t)}
          message={t('printers.machineActions.confirmMessage')}
          confirmText={t('printers.machineActions.run')}
          isLoading={runMutation.isPending}
          onConfirm={() => runMutation.mutate(confirming)}
          onCancel={() => setConfirming(null)}
        />
      )}
    </>
  );
}
