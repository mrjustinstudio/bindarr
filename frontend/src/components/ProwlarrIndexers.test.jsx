import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';

const INDEXERS = [
  { id: 1, name: 'privatebooks', protocol: 'torrent', privacy: 'private', enabled: true },
  { id: 3, name: 'SlowPublic', protocol: 'torrent', privacy: 'public', enabled: true },
];
const getJSON = vi.fn();
vi.mock('../api.js', () => ({ getJSON: (...a) => getJSON(...a) }));
import ProwlarrIndexers from './ProwlarrIndexers.jsx';

beforeEach(() => {
  getJSON.mockReset();
  getJSON.mockResolvedValue({ indexers: INDEXERS, selected: [], error: null });
});

describe('ProwlarrIndexers', () => {
  it('ticks every indexer when none are chosen; unticking one stages the rest', async () => {
    const onSave = vi.fn();
    render(<ProwlarrIndexers selected={[]} onSave={onSave} />);
    const slow = await screen.findByLabelText(/SlowPublic/);
    expect(slow.checked && screen.getByLabelText(/privatebooks/).checked).toBe(true);
    fireEvent.click(slow);
    expect(onSave).toHaveBeenCalledWith([1]);
    // No separate Save button: the page's save bar writes it.
    expect(screen.queryByText('Save')).toBeNull();
  });

  it('stages all-ticked as "all"', async () => {
    const onSave = vi.fn();
    render(<ProwlarrIndexers selected={[1]} onSave={onSave} />);
    const slow = await screen.findByLabelText(/SlowPublic/);
    expect(slow.checked).toBe(false);
    fireEvent.click(slow);
    expect(onSave).toHaveBeenCalledWith([]);
  });

  it('will not untick the last indexer', async () => {
    const onSave = vi.fn();
    render(<ProwlarrIndexers selected={[1]} onSave={onSave} />);
    fireEvent.click(await screen.findByLabelText(/privatebooks/));
    expect(onSave).not.toHaveBeenCalled();
    expect(screen.getByText('Keep at least one indexer ticked.')).toBeTruthy();
  });

  it('says why when Prowlarr cannot be asked', async () => {
    getJSON.mockResolvedValue({ indexers: [], selected: [], error: 'Authentication failed — check API key' });
    render(<ProwlarrIndexers selected={[]} onSave={vi.fn()} />);
    expect(await screen.findByText(/Authentication failed/)).toBeTruthy();
  });
});
