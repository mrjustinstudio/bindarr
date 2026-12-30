import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import { routes } from '../router.jsx';
import Events from './Events.jsx';
import { SYSTEM_SAVES } from './Settings.jsx';

function stubFetch(body, status = 200) {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), {
    status, headers: { 'Content-Type': 'application/json' },
  })));
}

afterEach(() => vi.unstubAllGlobals());

// The pages that moved to System keep their old addresses working.
function child(parent, path) {
  const top = routes[0].children.find((r) => r.path === parent);
  return parent && path ? top.children.find((r) => r.path === path) : top;
}

describe('System (DESIGN-RULES B4)', () => {
  it('has the six pages in order', () => {
    const paths = child('system').children.filter((r) => r.path).map((r) => r.path);
    expect(paths).toEqual(['status', 'tasks', 'backup', 'updates', 'events', 'logs']);
  });

  it('sends the old addresses to their new places', () => {
    expect(child('settings', 'status').element.props.to).toBe('/system/status');
    expect(child('settings', 'schedules').element.props.to).toBe('/system/tasks');
    expect(child('settings', 'backups').element.props.to).toBe('/system/backup');
    expect(routes[0].children.find((r) => r.path === 'logs').element.props.to).toBe('/system/logs');
  });

  it('gives every page with a setting a Save changes bar', () => {
    // Status has "Check for new versions every day"; without a bar the tick could never be saved.
    expect(SYSTEM_SAVES).toEqual(['/system/status', '/system/tasks', '/system/backup']);
  });
});

describe('Events page', () => {
  it('lists what people did, newest first', async () => {
    stubFetch({ events: [
      { id: 2, at: '2026-12-29T10:00:00+00:00', actor: 'Ada', action: 'changed the role of', target: 'Bo', detail: 'to admin' },
      { id: 1, at: '2026-12-28T10:00:00+00:00', actor: 'Ada', action: 'added', target: 'Bo', detail: null },
    ] });
    render(<MemoryRouter><Events /></MemoryRouter>);
    expect(await screen.findByText('to admin')).toBeInTheDocument();
    const rows = screen.getAllByRole('row');
    expect(rows).toHaveLength(3);
    expect(rows[1]).toHaveTextContent('changed the role of Bo');
    expect(rows[2]).toHaveTextContent('added Bo');
  });

  it('says so when nothing has happened', async () => {
    stubFetch({ events: [] });
    render(<MemoryRouter><Events /></MemoryRouter>);
    expect(await screen.findByText('Nothing has happened yet.')).toBeInTheDocument();
  });

  it('shows the error card when it can’t load', async () => {
    stubFetch({ detail: 'boom' }, 500);
    render(<MemoryRouter><Events /></MemoryRouter>);
    expect(await screen.findByText('Couldn’t load the events.')).toBeInTheDocument();
  });
});
