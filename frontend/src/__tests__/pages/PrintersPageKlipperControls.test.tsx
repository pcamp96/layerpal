/**
 * Printer card controls for a Klipper printer that lists its hardware (the
 * Elegoo OrangeStorm Giga): a bed heated in four zones, several print heads,
 * the fans by name, a filament runout sensor and the maintenance actions.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';

const permissions = { denied: new Set<string>() };

const mockUseAuth = {
  user: { id: 1, username: 'operator', permissions: [] as string[] },
  authEnabled: true,
  loading: false,
  isAdmin: false,
  login: vi.fn(),
  loginWithToken: vi.fn(),
  logout: vi.fn(),
  refreshAuth: vi.fn(),
  hasPermission: vi.fn((permission: string) => !permissions.denied.has(permission)),
  hasAnyPermission: vi.fn(() => true),
  canModify: vi.fn(() => true),
};

vi.mock('../../contexts/AuthContext', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../contexts/AuthContext')>();
  return { ...actual, useAuth: () => mockUseAuth };
});

import { render } from '../utils';
import { PrintersPage } from '../../pages/PrintersPage';

const PRINTER_ID = 6;
// The first render of the page can take more than findBy's one second.
const LOAD = { timeout: 5000 };

const giga = {
  id: PRINTER_ID,
  name: 'Giga',
  ip_address: '192.0.2.72',
  serial_number: '',
  access_code: '',
  model: 'OrangeStorm Giga',
  vendor: 'klipper',
  enabled: true,
  nozzle_diameter: 0.4,
  nozzle_type: 'hardened_steel',
  auto_archive: true,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
};

const heater = (id: string, kind: string, index: number, extra: Record<string, unknown> = {}) => ({
  id,
  kind,
  index,
  temperature: 24,
  target: 0,
  max_temp: kind === 'nozzle' ? 330 : 130,
  settable: true,
  position: null,
  area: null,
  ...extra,
});

const bedZones = [
  heater('heater_bed', 'bed', 0, { position: 'front_left', area: [0, 0, 0.5, 0.5], target: 60, temperature: 58 }),
  heater('heater_generic heater_bed1', 'bed', 1, { position: 'front_right', area: [0.5, 0, 1, 0.5] }),
  heater('heater_generic heater_bed2', 'bed', 2, { position: 'back_right', area: [0.5, 0.5, 1, 1] }),
  heater('heater_generic heater_bed3', 'bed', 3, { position: 'back_left', area: [0, 0.5, 0.5, 1] }),
];

const fans = [
  { id: 'output_pin fan1', kind: 'part', index: 0, name: 'fan1', speed: 0, settable: true },
  { id: 'heater_fan heater1fan', kind: 'hotend', index: 0, name: 'heater1fan', speed: 100, settable: false },
  { id: 'controller_fan controller_fan1', kind: 'controller', index: 0, name: 'controller_fan1', speed: 40, settable: false },
];

const capabilities = {
  can_set_temperature: true,
  can_fan_control: true,
  can_machine_actions: true,
};

const gigaStatus = (extra: Record<string, unknown> = {}) => ({
  connected: true,
  state: 'IDLE',
  progress: 0,
  layer_num: 0,
  total_layers: 0,
  temperatures: { nozzle: 24, bed: 58 },
  remaining_time: 0,
  filename: null,
  wifi_signal: null,
  speed_level: 2,
  chamber_light: false,
  cooling_fan_speed: 0,
  vt_tray: [],
  ams: [],
  heaters: [heater('extruder', 'nozzle', 0), ...bedZones],
  fans,
  filament_sensors: [{ id: 'filament_switch_sensor fila', name: 'fila', enabled: true, detected: true }],
  capabilities,
  ...extra,
});

const actions = [
  { id: 'home', kind: 'calibration', name: '', description: '', needs_idle: true, available: true },
  { id: 'bed_mesh', kind: 'calibration', name: '', description: '', needs_idle: true, available: true },
  { id: 'firmware_restart', kind: 'system', name: '', description: '', needs_idle: true, available: true },
  {
    id: 'macro:PURGE_LINE',
    kind: 'macro',
    name: 'PURGE_LINE',
    description: 'Draws a purge line at the front',
    needs_idle: true,
    available: false,
  },
];

type Sent = { method: string; path: string; params: Record<string, string> };

function setup(statusExtra: Record<string, unknown> = {}) {
  const sent: Sent[] = [];
  const record = ({ request }: { request: Request }) => {
    const url = new URL(request.url);
    sent.push({
      method: request.method,
      path: url.pathname.replace(`/api/v1/printers/${PRINTER_ID}/`, ''),
      params: Object.fromEntries(url.searchParams.entries()),
    });
    return HttpResponse.json({ success: true, message: 'ok' });
  };
  server.use(
    http.get('/api/v1/printers/', () => HttpResponse.json([giga])),
    http.get('/api/v1/queue/', () => HttpResponse.json([])),
    http.get('/api/v1/printers/:id/status', () => HttpResponse.json(gigaStatus(statusExtra))),
    http.get('/api/v1/printers/:id/machine-actions', () => HttpResponse.json({ actions })),
    http.post('/api/v1/printers/:id/machine-actions/:action', record),
    http.post('/api/v1/printers/:id/temperature', record),
    http.post('/api/v1/printers/:id/temperature/bed', record),
    http.post('/api/v1/printers/:id/fan-speed', record),
    http.post('/api/v1/printers/:id/filament-sensor', record),
  );
  render(<PrintersPage />);
  return sent;
}

/** Popover container from its title text (title div's parent). */
async function popover(title: string) {
  return (await screen.findByText(title)).parentElement as HTMLElement;
}

describe('PrintersPage Klipper controls: bed zones', () => {
  beforeEach(() => {
    permissions.denied = new Set();
  });

  it('shows a zoned bed as one tile with its zones and how many heat', async () => {
    setup();

    const tile = await screen.findByTestId('bed-zones-tile', {}, LOAD);
    expect(within(tile).getByText('Bed zones')).toBeInTheDocument();
    expect(within(tile).getByText('58°C')).toBeInTheDocument();
    expect(tile).toHaveAttribute('title', '1 of 4 zones heating');
  });

  it('lists the zones back row first, left to right, by where they are', async () => {
    const user = userEvent.setup();
    setup();

    await user.click(await screen.findByTestId('bed-zones-tile', {}, LOAD));
    const pop = await popover('Set bed zone temperatures');
    const labels = within(pop)
      .getAllByLabelText(/target temperature$/)
      .map((input) => input.getAttribute('aria-label'));
    expect(labels).toEqual([
      'Back left target temperature',
      'Back right target temperature',
      'Front left target temperature',
      'Front right target temperature',
    ]);
  });

  it('a zone heats by its own id', async () => {
    const user = userEvent.setup();
    const sent = setup();

    await user.click(await screen.findByTestId('bed-zones-tile', {}, LOAD));
    const pop = await popover('Set bed zone temperatures');
    await user.type(within(pop).getByLabelText('Back right target temperature'), '70');
    const box = within(pop).getByLabelText('Back right target temperature').closest('form') as HTMLElement;
    await user.click(within(box).getByRole('button', { name: 'Set' }));

    await waitFor(() =>
      expect(sent).toEqual([
        { method: 'POST', path: 'temperature', params: { heater: 'heater_generic heater_bed2', target: '70' } },
      ]),
    );
  });

  it('a plain bed (one zone) keeps the usual bed tile', async () => {
    setup({ heaters: [heater('extruder', 'nozzle', 0), heater('heater_bed', 'bed', 0)] });

    expect(await screen.findByText('Bed', {}, LOAD)).toBeInTheDocument();
    expect(screen.queryByTestId('bed-zones-tile')).not.toBeInTheDocument();
  });
});

describe('PrintersPage Klipper controls: print heads', () => {
  beforeEach(() => {
    permissions.denied = new Set();
  });

  it('shows each head and sets one by its id', async () => {
    const user = userEvent.setup();
    const sent = setup({
      heaters: [
        heater('extruder', 'nozzle', 0, { temperature: 210 }),
        heater('extruder1', 'nozzle', 1, { temperature: 31 }),
        ...bedZones,
      ],
    });

    const temps = await screen.findByTestId('print-heads-temps', {}, LOAD);
    expect(temps).toHaveTextContent('210° / 31°');
    await user.click(temps.parentElement!);
    const pop = await popover('Set print head temperatures');
    await user.type(within(pop).getByLabelText('Head 2 target temperature'), '250');
    const box = within(pop).getByLabelText('Head 2 target temperature').closest('form') as HTMLElement;
    await user.click(within(box).getByRole('button', { name: 'Set' }));

    await waitFor(() =>
      expect(sent).toEqual([{ method: 'POST', path: 'temperature', params: { heater: 'extruder1', target: '250' } }]),
    );
  });
});

describe('PrintersPage Klipper controls: fans and the filament sensor', () => {
  beforeEach(() => {
    permissions.denied = new Set();
  });

  it('names the listed fans and sets the part fan by its id', async () => {
    const user = userEvent.setup();
    const sent = setup();

    expect(await screen.findByTitle('Hotend fan', {}, LOAD)).toBeInTheDocument();
    expect(screen.getByTitle('Electronics fan')).toBeInTheDocument();
    await user.click(screen.getByTitle('Part Cooling Fan'));
    const pop = await popover('Set Part Cooling Fan Speed');
    await user.click(within(pop).getByRole('button', { name: '50 %' }));

    await waitFor(() =>
      expect(sent).toEqual([{ method: 'POST', path: 'fan-speed', params: { fan: 'output_pin fan1', speed: '50' } }]),
    );
  });

  it('a fan the printer runs by itself opens nothing', async () => {
    const user = userEvent.setup();
    setup();

    await user.click(await screen.findByTitle('Hotend fan', {}, LOAD));
    expect(screen.queryByText('Set Hotend fan Speed')).not.toBeInTheDocument();
  });

  it('shows the sensor and switches it off', async () => {
    const user = userEvent.setup();
    const sent = setup();

    const badge = await screen.findByTestId('filament-sensor-badge', {}, LOAD);
    expect(badge).toHaveTextContent('Filament');
    await user.click(badge);
    await user.click(await screen.findByRole('button', { name: 'Switch the sensor off' }));

    await waitFor(() =>
      expect(sent).toEqual([
        { method: 'POST', path: 'filament-sensor', params: { sensor: 'filament_switch_sensor fila', enabled: 'false' } },
      ]),
    );
  });

  it('shows a runout', async () => {
    setup({ filament_sensors: [{ id: 'filament_switch_sensor fila', name: 'fila', enabled: true, detected: false }] });

    expect(await screen.findByTestId('filament-sensor-badge', {}, LOAD)).toHaveTextContent('Runout');
  });
});

describe('PrintersPage Klipper controls: maintenance', () => {
  beforeEach(() => {
    permissions.denied = new Set();
  });

  it('lists the actions by group and runs one after asking', async () => {
    const user = userEvent.setup();
    const sent = setup();

    await user.click(await screen.findByTestId('machine-actions-button', {}, LOAD));
    const modal = await screen.findByTestId('machine-actions-modal');
    expect(await within(modal).findByText('Home all axes')).toBeInTheDocument();
    expect(within(modal).getByText('Probe a bed mesh')).toBeInTheDocument();
    expect(within(modal).getByText('Restart the firmware')).toBeInTheDocument();
    expect(within(modal).getByText('PURGE_LINE')).toBeInTheDocument();
    expect(within(modal).getByText('Draws a purge line at the front')).toBeInTheDocument();

    const homeRow = within(modal).getByText('Home all axes').closest('li') as HTMLElement;
    await user.click(within(homeRow).getByRole('button', { name: 'Run' }));
    expect(sent).toEqual([]);
    const confirm = await screen.findByText(/This moves or restarts the printer/);
    const dialog = confirm.closest('[role="dialog"]') ?? document.body;
    const runButtons = within(dialog as HTMLElement).getAllByRole('button', { name: 'Run' });
    await user.click(runButtons[runButtons.length - 1]);

    await waitFor(() => expect(sent).toEqual([{ method: 'POST', path: 'machine-actions/home', params: {} }]));
  });

  it('an action the printer cannot run now is greyed out', async () => {
    const user = userEvent.setup();
    setup();

    await user.click(await screen.findByTestId('machine-actions-button', {}, LOAD));
    const modal = await screen.findByTestId('machine-actions-modal');
    const macroRow = (await within(modal).findByText('PURGE_LINE')).closest('li') as HTMLElement;
    expect(within(macroRow).getByRole('button', { name: 'Run' })).toBeDisabled();
  });

  it('is not offered without the capability', async () => {
    setup({ capabilities: { ...capabilities, can_machine_actions: false } });

    await screen.findByTestId('bed-zones-tile', {}, LOAD);
    expect(screen.queryByTestId('machine-actions-button')).not.toBeInTheDocument();
  });
});
