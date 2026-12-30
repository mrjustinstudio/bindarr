import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useState } from 'react';
import { Link, MemoryRouter, Route, Routes, useLocation } from 'react-router';
import App from './App.jsx';
import { TabMenu } from './pages/Settings.jsx';
import NavDrawer, { useSidebarCollapsed } from './components/NavDrawer.jsx';

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.style.overflow = '';
  localStorage.clear();
});

// ---------- the phone menu on its own ----------

function Harness() {
  const [open, setOpen] = useState(false);
  return (
    <MemoryRouter>
      <button type="button" data-menu-opener onClick={() => setOpen(true)}>Open menu</button>
      <NavDrawer open={open} onClose={() => setOpen(false)} label="Menu">
        <button type="button" onClick={() => setOpen(false)}>Close menu</button>
        <Link to="/wanted">Wanted</Link>
        <Link to="/authors">Authors</Link>
        <button type="button" data-closes-menu>Keyboard Shortcuts</button>
      </NavDrawer>
    </MemoryRouter>
  );
}

function openMenu() {
  const opener = screen.getByRole('button', { name: 'Open menu' });
  opener.focus();
  fireEvent.click(opener);
  return { opener, menu: screen.getByRole('dialog', { name: 'Menu' }) };
}

describe('phone menu', () => {
  it('opens with focus inside and stops the page scrolling', () => {
    render(<Harness />);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    const { menu } = openMenu();
    expect(menu).toHaveAttribute('aria-modal', 'true');
    expect(within(menu).getByRole('button', { name: 'Close menu' })).toHaveFocus();
    expect(document.body.style.overflow).toBe('hidden');
  });

  it('closes on Esc and gives focus back to the menu button', () => {
    render(<Harness />);
    const { opener } = openMenu();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(opener).toHaveFocus();
    expect(document.body.style.overflow).toBe('');
  });

  it('gives focus back to the menu button even when a tap never focused it', () => {
    // Safari doesn't focus a button on a tap, so the menu can't count on
    // what had focus when it opened.
    render(<Harness />);
    const opener = screen.getByRole('button', { name: 'Open menu' });
    document.body.focus();
    fireEvent.click(opener);
    expect(screen.getByRole('dialog', { name: 'Menu' })).toBeDefined();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(opener).toHaveFocus();
  });

  it('closes on a backdrop tap', () => {
    render(<Harness />);
    openMenu();
    fireEvent.click(screen.getByTestId('menu-backdrop'));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('closes when a link or a marked button is chosen', () => {
    render(<Harness />);
    let { menu } = openMenu();
    fireEvent.click(within(menu).getByRole('link', { name: 'Authors' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    ({ menu } = openMenu());
    fireEvent.click(within(menu).getByRole('button', { name: 'Keyboard Shortcuts' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('keeps Tab inside the menu', () => {
    render(<Harness />);
    const { menu } = openMenu();
    const close = within(menu).getByRole('button', { name: 'Close menu' });
    const last = within(menu).getByRole('button', { name: 'Keyboard Shortcuts' });
    last.focus();
    fireEvent.keyDown(document, { key: 'Tab' });
    expect(close).toHaveFocus();
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true });
    expect(last).toHaveFocus();
  });
});

describe('folded sidebar', () => {
  function Fold() {
    const [folded, setFolded] = useSidebarCollapsed('test-fold');
    return <button type="button" onClick={() => setFolded((f) => !f)}>{folded ? 'folded' : 'open'}</button>;
  }

  it('is remembered in this browser', () => {
    render(<Fold />);
    fireEvent.click(screen.getByRole('button', { name: 'open' }));
    expect(localStorage.getItem('test-fold')).toBe('1');
    cleanup();
    render(<Fold />);
    expect(screen.getByRole('button', { name: 'folded' })).toBeInTheDocument();
  });
});

// ---------- the whole app ----------

class QuietSocket {
  close() {}
  addEventListener() {}
  removeEventListener() {}
}

function renderApp(path = '/wanted') {
  const bodies = {
    '/api/auth/status': { method: 'none', logged_in: true },
    '/api/queue/attention': { failed: 1, stuck: 0, wanted: 3 },
  };
  vi.stubGlobal('WebSocket', QuietSocket);
  vi.stubGlobal('fetch', vi.fn(async (url) => {
    const body = bodies[String(url).split('?')[0]];
    return body === undefined
      ? new Response(JSON.stringify({ detail: 'no mock' }), { status: 404 })
      : new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });
  }));
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<App />}>
          <Route path="*" element={<p>Page</p>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  );
}

describe('app shell', () => {
  it('has a menu button that opens every page, with the library open on a book page', async () => {
    renderApp('/ebooks');
    const opener = await screen.findByRole('button', { name: 'Open menu' });
    expect(opener).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(opener);
    expect(opener).toHaveAttribute('aria-expanded', 'true');
    const menu = screen.getByRole('dialog', { name: 'Menu' });
    for (const name of ['Library', 'eBooks', 'Audiobooks', 'Comics', 'Manga', 'Magazines', 'Authors', 'Series', 'Settings', 'System']) {
      expect(within(menu).getByRole('link', { name })).toBeInTheDocument();
    }
    expect(within(menu).getByRole('button', { name: /Keyboard shortcuts/ })).toBeInTheDocument();
    await waitFor(() => expect(within(menu).getByLabelText('Activity: 1 failed')).toBeInTheDocument());
    fireEvent.click(within(menu).getByRole('link', { name: 'Authors' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('folds the sidebar to icons and remembers it', async () => {
    renderApp();
    const fold = await screen.findByRole('button', { name: 'Collapse sidebar' });
    expect(fold).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(fold);
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toHaveAttribute('aria-expanded', 'false');
    expect(localStorage.getItem('bindarr-sidebar-collapsed')).toBe('1');
    // Folded links keep their names for screen readers and as tooltips.
    expect(screen.getByRole('link', { name: 'Authors' })).toHaveAttribute('title', 'Authors');
  });

  it('has no book tabs in the header any more', async () => {
    renderApp();
    await screen.findByRole('button', { name: 'Open menu' });
    expect(screen.queryByRole('navigation', { name: 'Books' })).not.toBeInTheDocument();
  });

  it('has no bottom tab bar any more', async () => {
    renderApp();
    await screen.findByRole('button', { name: 'Open menu' });
    expect(screen.queryByRole('button', { name: 'More' })).not.toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Primary' })).not.toBeInTheDocument();
  });
});

// ---------- Settings sections on a narrow screen ----------

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>;
}

describe('settings section drop-down', () => {
  it('shows the open section and moves to another', () => {
    render(
      <MemoryRouter initialEntries={['/settings/maintenance']}>
        <Routes>
          <Route path="/settings/*" element={<><TabMenu /><Where /></>} />
        </Routes>
      </MemoryRouter>,
    );
    const pick = screen.getByRole('combobox', { name: 'Settings section' });
    expect(pick).toHaveValue('maintenance');
    fireEvent.change(pick, { target: { value: 'lists' } });
    expect(screen.getByTestId('where')).toHaveTextContent('/settings/lists');
    expect(pick).toHaveValue('lists');
  });
});
