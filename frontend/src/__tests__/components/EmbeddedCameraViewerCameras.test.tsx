/**
 * The camera overlay of a printer with several cameras (a Klipper printer that
 * lists more than one): it shows the main camera and can switch to another.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';
import { render } from '../utils';
import { EmbeddedCameraViewer } from '../../components/EmbeddedCameraViewer';

const cameras = [
  { id: 'external', kind: 'external', name: '', rotation: 0, flip_horizontal: false, flip_vertical: false },
  { id: 'webcam', kind: 'driver', name: '', rotation: 90, flip_horizontal: false, flip_vertical: true },
  { id: 'side', kind: 'driver', name: '', rotation: 0, flip_horizontal: false, flip_vertical: false },
];

function viewer() {
  return <EmbeddedCameraViewer printerId={6} printerName="Giga" onClose={() => {}} />;
}

describe('EmbeddedCameraViewer with several cameras', () => {
  beforeEach(() => {
    localStorage.clear();
    server.use(
      http.post('/api/v1/printers/:id/camera/stop', () => HttpResponse.json({ success: true })),
      http.get('/api/v1/printers/:id/camera/status', () => HttpResponse.json({ active: true, stalled: false })),
      http.get('/api/v1/printers/:id/cameras', () => HttpResponse.json({ cameras })),
    );
  });

  it('names cameras without a name by what they are', async () => {
    render(viewer());

    const picker = await screen.findByTestId('camera-picker');
    expect([...picker.querySelectorAll('option')].map((o) => o.textContent)).toEqual([
      'External camera',
      'Camera 2',
      'Camera 3',
    ]);
  });

  it('switches the stream to the camera picked, turned as it says', async () => {
    render(viewer());

    const picker = await screen.findByTestId('camera-picker');
    await waitFor(() =>
      expect(screen.getByAltText('Camera stream').getAttribute('src')).toContain('/api/v1/printers/6/camera/stream'),
    );
    expect(screen.getByAltText('Camera stream').getAttribute('src')).not.toContain('camera=');

    fireEvent.change(picker, { target: { value: 'webcam' } });
    await waitFor(() => expect(screen.getByAltText('Camera stream').getAttribute('src')).toContain('camera=webcam'));
    const img = screen.getByAltText('Camera stream');
    expect(img.style.transform).toContain('rotate(90deg)');
    expect(img.style.transform).toContain('scaleY(-1)');
  });
});
