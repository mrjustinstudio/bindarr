import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import SchemaAheadBanner from './SchemaAheadBanner.jsx';

function stub(body) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } })));
}
afterEach(() => vi.unstubAllGlobals());

describe('SchemaAheadBanner', () => {
  it('says automatic searches are paused when a newer Bindarr used the database', async () => {
    stub({ version: '0.8.0', schema_ahead: true });
    render(<MemoryRouter><SchemaAheadBanner /></MemoryRouter>);
    expect(await screen.findByRole('alert')).toHaveTextContent(/automatic searches and discovery are paused/);
    expect(screen.getByRole('link', { name: 'Backups' })).toHaveAttribute('href', '/system/backup');
  });

  it('shows nothing normally', async () => {
    stub({ version: '0.8.0', schema_ahead: false });
    const { container } = render(<MemoryRouter><SchemaAheadBanner /></MemoryRouter>);
    await new Promise((r) => setTimeout(r, 20));
    expect(container).toBeEmptyDOMElement();
  });
});
