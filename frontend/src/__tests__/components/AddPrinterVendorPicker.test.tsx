/**
 * Tests for the Add-Printer brand picker.
 *
 * The brands come from GET /printers/vendors, one per registered driver, so a
 * newly contributed driver appears in the form without frontend changes.
 */

import { describe, it, expect, beforeEach } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../utils';
import { PrintersPage } from '../../pages/PrintersPage';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';

const VENDORS = [
  { vendor: 'bambu', display_name: 'Bambu Lab', models: [] },
  { vendor: 'flashforge', display_name: 'FlashForge', models: ['Creator 5 Pro'] },
  { vendor: 'moonraker', display_name: 'Klipper (Moonraker)', models: [] },
];

describe('AddPrinterModal brand picker', () => {
  beforeEach(() => {
    server.use(
      http.get('/api/v1/printers/', () => HttpResponse.json([])),
      http.get('/api/v1/queue/', () => HttpResponse.json([])),
      http.get('/api/v1/discovery/info', () =>
        HttpResponse.json({ is_docker: false, ssdp_running: false, scan_running: false, subnets: [] }),
      ),
    );
  });

  it('is hidden while only Bambu Lab is available', async () => {
    const user = userEvent.setup();
    server.use(http.get('/api/v1/printers/vendors', () => HttpResponse.json([VENDORS[0]])));

    render(<PrintersPage />);
    await user.click(await screen.findByText(/add printer/i));
    await screen.findByPlaceholderText('My Printer');

    expect(screen.queryByLabelText('Brand')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /discover/i })).toBeInTheDocument();
  });

  it("offers each driver's brand and that brand's models, and sends the brand", async () => {
    const user = userEvent.setup();
    let created: Record<string, unknown> | null = null;
    let diagnosed: Record<string, unknown> | null = null;
    server.use(
      http.get('/api/v1/printers/vendors', () => HttpResponse.json(VENDORS)),
      http.post('/api/v1/printers/diagnostic', async ({ request }) => {
        diagnosed = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ printer_id: null, ip_address: '192.168.1.60', overall: 'ok', checks: [] });
      }),
      http.post('/api/v1/printers/', async ({ request }) => {
        created = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 9, name: 'Creator' });
      }),
    );

    render(<PrintersPage />);
    await user.click(await screen.findByText(/add printer/i));
    const brand = await screen.findByLabelText('Brand');
    expect(within(brand).getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Bambu Lab',
      'FlashForge',
      'Klipper (Moonraker)',
    ]);

    await user.selectOptions(brand, 'flashforge');
    // Discovery only finds Bambu Lab printers, so it goes away.
    expect(screen.queryByRole('button', { name: /discover/i })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Creator 5 Pro' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'X1 Carbon' })).not.toBeInTheDocument();

    await user.type(screen.getByPlaceholderText('My Printer'), 'Creator');
    await user.type(screen.getByPlaceholderText('192.168.1.100 or printer.local'), '192.168.1.60');
    const textboxes = screen.getAllByRole('textbox');
    const serial = textboxes.find((el) => el.getAttribute('placeholder') === null && (el as HTMLInputElement).required)!;
    await user.type(serial, 'SNMOMC9900000');
    await user.type(screen.getByPlaceholderText('From printer settings'), 'abcd1234');
    await user.selectOptions(screen.getByRole('option', { name: 'Creator 5 Pro' }).closest('select')!, 'Creator 5 Pro');

    const submit = screen
      .getAllByRole('button', { name: /add printer/i })
      .find((b) => b.getAttribute('type') === 'submit')!;
    await user.click(submit);

    await waitFor(() => expect(created).not.toBeNull());
    expect(diagnosed).toMatchObject({ vendor: 'flashforge' });
    expect(created).toMatchObject({ vendor: 'flashforge', model: 'Creator 5 Pro', serial_number: 'SNMOMC9900000' });
  });

  it('lets people type the model for a brand whose driver lists none', async () => {
    const user = userEvent.setup();
    server.use(http.get('/api/v1/printers/vendors', () => HttpResponse.json(VENDORS)));

    render(<PrintersPage />);
    await user.click(await screen.findByText(/add printer/i));
    await user.selectOptions(await screen.findByLabelText('Brand'), 'moonraker');

    expect(screen.getByPlaceholderText('Model name')).toBeInTheDocument();
  });

  it('adds a printer whose driver finds its own serial and needs no access code', async () => {
    const user = userEvent.setup();
    let created: Record<string, unknown> | null = null;
    server.use(
      http.get('/api/v1/printers/vendors', () =>
        HttpResponse.json([
          { vendor: 'bambu', display_name: 'Bambu Lab', models: [] },
          {
            vendor: 'klipper',
            display_name: 'Klipper (Moonraker)',
            models: ['Elegoo OrangeStorm Giga'],
            other_models: true,
            serial_number_required: false,
            access_code_required: false,
            access_code_max_length: 64,
            address_has_port: true,
          },
        ]),
      ),
      http.post('/api/v1/printers/diagnostic', () =>
        HttpResponse.json({ printer_id: null, ip_address: '192.168.1.70', overall: 'ok', checks: [] }),
      ),
      http.post('/api/v1/printers/', async ({ request }) => {
        created = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 10, name: 'Giga' });
      }),
    );

    render(<PrintersPage />);
    await user.click(await screen.findByText(/add printer/i));
    await user.selectOptions(await screen.findByLabelText('Brand'), 'klipper');

    expect(screen.getByText('Serial Number (optional)')).toBeInTheDocument();
    expect(screen.getByText('Access Code (optional)')).toBeInTheDocument();
    const address = screen.getByPlaceholderText('192.168.1.100 or 192.168.1.100:7125');
    // The model list suggests the driver's models and takes any other name.
    const model = screen.getByPlaceholderText('Pick a model or type one');
    expect(model.getAttribute('list')).toBe('printer-models-klipper');
    expect(document.querySelector('#printer-models-klipper option')?.getAttribute('value')).toBe(
      'Elegoo OrangeStorm Giga',
    );

    await user.type(screen.getByPlaceholderText('My Printer'), 'Giga');
    await user.type(address, '192.168.1.70:7125');
    expect((address as HTMLInputElement).validity.patternMismatch).toBe(false);
    await user.type(model, 'Elegoo OrangeStorm Giga');

    const submit = screen
      .getAllByRole('button', { name: /add printer/i })
      .find((b) => b.getAttribute('type') === 'submit')!;
    await user.click(submit);

    await waitFor(() => expect(created).not.toBeNull());
    expect(created).toMatchObject({
      vendor: 'klipper',
      ip_address: '192.168.1.70:7125',
      serial_number: '',
      access_code: '',
      model: 'Elegoo OrangeStorm Giga',
    });
  });

  it('keeps Bambu Lab addresses free of a port', async () => {
    const user = userEvent.setup();
    server.use(http.get('/api/v1/printers/vendors', () => HttpResponse.json([VENDORS[0]])));

    render(<PrintersPage />);
    await user.click(await screen.findByText(/add printer/i));
    const address = await screen.findByPlaceholderText('192.168.1.100 or printer.local');
    await user.type(address, '192.168.1.70:7125');

    expect((address as HTMLInputElement).validity.patternMismatch).toBe(true);
    expect(screen.getByText('Serial Number')).toBeInTheDocument();
  });
});
