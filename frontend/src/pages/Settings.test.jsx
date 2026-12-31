import { describe, it, expect, vi, beforeEach } from 'vitest';
import { useContext } from 'react';
import { act, render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter, RouterProvider, createMemoryRouter } from 'react-router';

const getJSON = vi.fn();
const postJSON = vi.fn();
const putJSON = vi.fn();
vi.mock('../api.js', () => ({
  getJSON: (...a) => getJSON(...a),
  postJSON: (...a) => postJSON(...a),
  putJSON: (...a) => putJSON(...a),
  del: vi.fn(),
  _refreshApiKey: vi.fn(),
}));
import Settings, { ConnectionsTab, DownloadClientsTab, IndexersTab, MetadataTab, NotificationsTab, QualityTab, SettingsContextForTests, SettingsIndex } from './Settings.jsx';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import Toasts from '../components/Toasts.jsx';
import { _resetToasts } from '../feedback.js';

const failure = (message) => Object.assign(new Error(message), { kind: 'http' });

beforeEach(() => {
  getJSON.mockReset();
  postJSON.mockReset();
  putJSON.mockReset();
  _resetToasts();
});

// The real shell needs the data router (it blocks leaving with unsaved changes).
function shell(start = '/settings/host') {
  const router = createMemoryRouter(
    [{ path: '/settings', element: <Settings />, children: [
      { index: true, element: <SettingsIndex /> },
      { path: 'host', element: <p>tab body</p> },
    ] }],
    { initialEntries: [start] },
  );
  return render(<><RouterProvider router={router} /><Toasts /></>);
}

// One tab inside a stand-in settings context.
function tab(Tab, view = {}) {
  return render(
    <MemoryRouter>
      <SettingsContextForTests.Provider value={{ view, save: vi.fn(), showAdvanced: false, dirtyCount: 0, pendingProfiles: {} }}>
        <Tab />
        <ConfirmHost />
        <Toasts />
      </SettingsContextForTests.Provider>
    </MemoryRouter>,
  );
}

describe('Settings shell', () => {
  it('opens on an index of every settings page with a line about each, and no save bar', async () => {
    getJSON.mockResolvedValue({});
    shell('/settings');
    expect(await screen.findByRole('link', { name: /Indexers.*Prowlarr/ })).toHaveAttribute('href', '/settings/indexers');
    expect(screen.getByRole('link', { name: /Download clients/ })).toHaveAttribute('href', '/settings/download-clients');
    expect(screen.getByRole('link', { name: /Metadata/ })).toHaveAttribute('href', '/settings/metadata');
    expect(screen.queryByText('No changes')).toBeNull();
  });

  it('shows form placeholders, not "Loading…", until /settings answers', () => {
    getJSON.mockReturnValue(new Promise(() => {}));
    shell();
    expect(screen.getByRole('status')).toBeTruthy();
    expect(screen.queryByText('Loading…')).toBeNull();
  });

  it('a failed load shows the error card, and Try again loads the page', async () => {
    getJSON.mockRejectedValueOnce(failure('Bindarr couldn’t read its settings.'));
    getJSON.mockResolvedValue({});
    shell();
    expect(await screen.findByText('Couldn’t load your settings.')).toBeTruthy();
    fireEvent.click(screen.getByText('Try again'));
    expect(await screen.findByText('tab body')).toBeTruthy();
    expect(screen.getByText('No changes')).toBeTruthy();
  });
});

describe('Save changes', () => {
  function Stager() {
    const { save } = useContext(SettingsContextForTests);
    return <button type="button" onClick={() => save({ url_base: '/made-up' })}>stage</button>;
  }

  it('a double click saves once, and the button is off until the save answers', async () => {
    getJSON.mockResolvedValue({});
    let answer;
    putJSON.mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
    const router = createMemoryRouter(
      [{ path: '/settings', element: <Settings />, children: [{ path: 'host', element: <Stager /> }] }],
      { initialEntries: ['/settings/host'] },
    );
    render(<><RouterProvider router={router} /><Toasts /></>);
    fireEvent.click(await screen.findByRole('button', { name: 'stage' }));
    const saveButton = await screen.findByRole('button', { name: /Save changes/ });
    // Both clicks before React draws again, as a fast double click does.
    act(() => { saveButton.click(); saveButton.click(); });
    expect(putJSON).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByRole('button', { name: /Sav/ })).toBeDisabled());
    answer({});
    await waitFor(() => expect(screen.getByRole('button', { name: /No changes/ })).toBeDisabled());
    expect(putJSON).toHaveBeenCalledTimes(1);
  });
});

describe('Quality tab', () => {
  it('placeholders, then the error card with Try again', async () => {
    let fail;
    getJSON.mockReturnValueOnce(new Promise((_, reject) => { fail = reject; }));
    tab(QualityTab);
    expect(screen.getByRole('status')).toBeTruthy();
    fail(failure('The quality profiles are unreadable.'));
    expect(await screen.findByText('Couldn’t load the quality profiles.')).toBeTruthy();
    getJSON.mockReturnValue(new Promise(() => {}));
    fireEvent.click(screen.getByText('Try again'));
    expect(screen.getByRole('status')).toBeTruthy();
  });
});

describe('Notifications tab', () => {
  function answers({ channels = [], log = [] } = {}) {
    getJSON.mockImplementation((path) => {
      if (path === '/notifications/channels') return channels instanceof Error ? Promise.reject(channels) : Promise.resolve(channels);
      if (path.startsWith('/notifications/log')) return Promise.resolve(log);
      return Promise.resolve({});
    });
  }

  it('an empty log says so', async () => {
    answers();
    tab(NotificationsTab);
    expect(await screen.findByText('No notifications sent yet.')).toBeTruthy();
  });

  it('the other channels failing to load shows an error card', async () => {
    answers({ channels: failure('The channel list is unreadable.') });
    tab(NotificationsTab);
    expect(await screen.findByText('Couldn’t load the other notification channels.')).toBeTruthy();
    expect(screen.getByText('Try again')).toBeTruthy();
  });

  it('a passing test is a toast; a failing one stays by its card with details', async () => {
    answers();
    postJSON.mockResolvedValueOnce({ ok: true });
    tab(NotificationsTab);
    const [discordTest] = screen.getAllByText('Test connection');
    fireEvent.click(discordTest);
    expect(await screen.findByText('Discord answered')).toBeTruthy();

    postJSON.mockResolvedValueOnce({ ok: false, error: 'Connection failed: [Errno 111] Connection refused' });
    fireEvent.click(screen.getAllByText('Test connection')[0]);
    expect(await screen.findByText('Couldn’t reach Discord.')).toBeTruthy();
    expect(screen.getByText('Show details')).toBeTruthy();
    expect(screen.getByText(/Errno 111/)).toBeTruthy();
  });

  it('clearing a saved secret asks first', async () => {
    answers();
    const save = vi.fn();
    render(
      <MemoryRouter>
        <SettingsContextForTests.Provider value={{ view: { discord_webhook_url_set: true }, save, showAdvanced: false, dirtyCount: 0 }}>
          <NotificationsTab />
          <ConfirmHost />
        </SettingsContextForTests.Provider>
      </MemoryRouter>,
    );
    fireEvent.click(screen.getByText('Clear'));
    expect(await screen.findByText('Clear the Discord webhook URL?')).toBeTruthy();
    expect(save).not.toHaveBeenCalled();
    fireEvent.click(screen.getAllByText('Clear').at(-1));
    await waitFor(() => expect(save).toHaveBeenCalledWith({ discord_webhook_url: '' }));
  });
});

describe('Settings pages split from Connections', () => {
  it('each page holds its own part, and fields stage for Save changes with no Save of their own', () => {
    getJSON.mockResolvedValue({});
    const save = vi.fn();
    const view = { prowlarr_url: '', prowlarr_api_key_set: false };
    const wrap = (Tab) => render(
      <MemoryRouter>
        <SettingsContextForTests.Provider value={{ view, save, showAdvanced: false, dirtyCount: 0, pendingProfiles: {} }}>
          <Tab />
        </SettingsContextForTests.Provider>
      </MemoryRouter>,
    );
    const { unmount } = wrap(IndexersTab);
    expect(screen.queryByRole('button', { name: 'Save' })).toBeNull();
    fireEvent.change(screen.getByLabelText('Prowlarr URL'), { target: { value: 'http://prowlarr:9696' } });
    expect(save).toHaveBeenLastCalledWith({ prowlarr_url: 'http://prowlarr:9696' });
    fireEvent.change(screen.getByLabelText(/Prowlarr API key/), { target: { value: 'made-up' } });
    expect(save).toHaveBeenLastCalledWith({ prowlarr_api_key: 'made-up' });
    fireEvent.change(screen.getByLabelText(/Prowlarr API key/), { target: { value: '' } });
    expect(save).toHaveBeenLastCalledWith({ prowlarr_api_key: undefined });
    expect(screen.queryByText(/Google Books/)).toBeNull();
    unmount();
    wrap(MetadataTab);
    expect(screen.getByLabelText(/Google Books API key/)).toBeInTheDocument();
    expect(screen.queryByText(/Prowlarr URL/)).toBeNull();
  });

  it('Connections keeps the reading apps; download clients have their own page', () => {
    getJSON.mockResolvedValue([]);
    const wrap = (Tab) => render(
      <MemoryRouter>
        <SettingsContextForTests.Provider value={{ view: {}, save: vi.fn(), showAdvanced: false, dirtyCount: 0, pendingProfiles: {} }}>
          <Tab />
        </SettingsContextForTests.Provider>
      </MemoryRouter>,
    );
    const { unmount } = wrap(ConnectionsTab);
    expect(screen.getByText(/Kavita/, { selector: 'h2, h3' })).toBeInTheDocument();
    expect(screen.queryByText(/qBittorrent URL/)).toBeNull();
    unmount();
    wrap(DownloadClientsTab);
    expect(screen.getByLabelText('qBittorrent URL')).toBeInTheDocument();
  });
});

describe('Settings > Metadata: a refused key', () => {
  const REFUSED = 'Hardcover refused the API key. Paste a new one in Settings > Metadata.';

  it('says so under the key, and a passing Test clears it', async () => {
    getJSON.mockResolvedValue({});
    tab(MetadataTab, {
      google_books_api_key_set: true,
      hardcover_api_key_set: true,
      metadata_keys_refused: { hardcover: '2026-12-27T10:54:00+00:00' },
    });
    expect(screen.getByRole('alert').textContent).toContain(REFUSED);
    // Only Hardcover is refused; ComicVine has no key, so no Test either.
    expect(screen.getAllByRole('alert')).toHaveLength(1);
    expect(screen.getAllByText('Test connection')).toHaveLength(2);

    postJSON.mockResolvedValueOnce({ ok: true });
    fireEvent.click(screen.getAllByText('Test connection')[1]);
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    expect(postJSON).toHaveBeenCalledWith('/settings/metadata/hardcover/test', {});
  });

  it('a Test the site refuses shows the warning', async () => {
    getJSON.mockResolvedValue({});
    tab(MetadataTab, { comicvine_api_key_set: true });
    expect(screen.queryByRole('alert')).toBeNull();
    postJSON.mockResolvedValueOnce({
      ok: false, refused: true,
      error: 'ComicVine refused the API key. Paste a new one in Settings > Metadata.',
    });
    fireEvent.click(screen.getByText('Test connection'));
    expect((await screen.findByRole('alert')).textContent).toContain('ComicVine refused the API key.');
    expect(screen.queryByText('Couldn’t reach ComicVine.')).toBeNull();
    expect(postJSON).toHaveBeenCalledWith('/settings/metadata/comicvine/test', {});
  });
});

describe('Settings > Metadata: a Hardcover key without every permission', () => {
  it('names the four permissions, and Test says what the key can’t do', async () => {
    getJSON.mockResolvedValue({});
    tab(MetadataTab, { hardcover_api_key_set: true });
    expect(screen.getByText(/read:catalog \(searches\), read:me:content and read:library/)).toBeTruthy();
    expect(screen.getByText(/None of the write ones are needed/)).toBeTruthy();
    postJSON.mockResolvedValueOnce({
      ok: true, missing: ['read:lists'],
      notes: ['This Hardcover key can’t read lists. Give it read:lists on Hardcover’s API page.'],
    });
    fireEvent.click(screen.getByText('Test connection'));
    expect(await screen.findByText(/can’t read lists/)).toBeTruthy();
    // A narrow key is not a refused one.
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
