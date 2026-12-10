/**
 * PlateTagModal (LayerPal plate tags): loads tags for the printers it is
 * given (minting missing ones server-side), shows one QR label per printer,
 * and only offers copy/replace when it shows a single printer.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

const { bulkPlateTags, createPlateTag } = vi.hoisted(() => ({ bulkPlateTags: vi.fn(), createPlateTag: vi.fn() }));

vi.mock('../../api/client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../api/client')>();
  return { ...actual, api: { ...actual.api, bulkPlateTags, createPlateTag } };
});

import { PlateTagModal } from '../../components/PlateTagModal';

const tag = (id: number, token = `tok${id}`) => ({
  printer_id: id,
  printer_name: `Printer ${id}`,
  location: id === 1 ? 'Rack 1' : null,
  enabled: true,
  url: `https://farm.example/api/v1/plate/${id}/${token}`,
});

describe('PlateTagModal', () => {
  beforeEach(() => {
    bulkPlateTags.mockReset();
    createPlateTag.mockReset();
  });

  it('shows a label per printer for a bulk selection', async () => {
    bulkPlateTags.mockResolvedValue([tag(1), tag(2), tag(3)]);
    render(<PlateTagModal printerIds={[1, 2, 3]} onClose={() => {}} />);

    await waitFor(() => expect(screen.getByText('Printer 3')).toBeInTheDocument());
    expect(bulkPlateTags).toHaveBeenCalledWith([1, 2, 3]);
    expect(screen.getByText('Rack 1')).toBeInTheDocument();
    expect(document.querySelectorAll('.plate-tag-label svg')).toHaveLength(3);
    // Replacing a link is a per-printer decision, not a bulk one.
    expect(screen.queryByText('Replace link')).not.toBeInTheDocument();
  });

  it('replaces the link for a single printer after confirming', async () => {
    bulkPlateTags.mockResolvedValue([tag(1)]);
    createPlateTag.mockResolvedValue(tag(1, 'fresh'));
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    render(<PlateTagModal printerIds={[1]} onClose={() => {}} />);

    await waitFor(() => expect(screen.getByText(tag(1).url)).toBeInTheDocument());
    await userEvent.click(screen.getByText('Replace link'));

    expect(createPlateTag).toHaveBeenCalledWith(1, true);
    await waitFor(() => expect(screen.getByText(tag(1, 'fresh').url)).toBeInTheDocument());
  });
});
