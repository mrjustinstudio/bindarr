import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import PathMappings from './PathMappings.jsx';
import ConfirmHost from './ConfirmDialog.jsx';

describe('PathMappings', () => {
  it('adds a mapping, and asks before removing one', async () => {
    const onSave = vi.fn();
    const { rerender } = render(<><PathMappings value={[]} onSave={onSave} /><ConfirmHost /></>);
    fireEvent.change(screen.getByLabelText(/Download client/), { target: { value: '/downloads' } });
    fireEvent.change(screen.getByLabelText(/Same folder for Bindarr/), { target: { value: '/data/downloads' } });
    fireEvent.click(screen.getByText('Add'));
    expect(onSave).toHaveBeenCalledWith([{ remote: '/downloads', local: '/data/downloads' }]);

    const one = [{ remote: '/downloads', local: '/data/downloads' }];
    rerender(<><PathMappings value={one} onSave={onSave} /><ConfirmHost /></>);
    onSave.mockClear();

    // Cancel keeps it.
    fireEvent.click(screen.getByText('Remove'));
    expect(await screen.findByText('Remove this path mapping?')).toBeTruthy();
    fireEvent.click(screen.getByText('Cancel'));
    await waitFor(() => expect(screen.queryByText('Remove this path mapping?')).toBeNull());
    expect(onSave).not.toHaveBeenCalled();

    // The red button removes it.
    fireEvent.click(screen.getByText('Remove'));
    fireEvent.click(await screen.findByText('Remove mapping'));
    await waitFor(() => expect(onSave).toHaveBeenLastCalledWith([]));
  });
});
