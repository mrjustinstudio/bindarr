import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

const getJSON = vi.fn();
const postJSON = vi.fn();
const del = vi.fn();
vi.mock('../api.js', () => ({
  getJSON: (...a) => getJSON(...a),
  postJSON: (...a) => postJSON(...a),
  postForm: vi.fn(),
  del: (...a) => del(...a),
  downloadFile: vi.fn(),
  putJSON: vi.fn(),
  _refreshApiKey: vi.fn(),
}));
import { BackupsTab, StatusTab } from './SettingsSystem.jsx';
import { SettingsContextForTests } from './Settings.jsx';
import ConfirmHost from '../components/ConfirmDialog.jsx';
import Toasts from '../components/Toasts.jsx';
import { _resetToasts } from '../feedback.js';

const BACKUP = {
  filename: 'bindarr-backup-20261227-120000.db',
  size_bytes: 2048,
  created_at: '2026-12-27T12:00:00',
  version: '0.7.0',
  reason: 'scheduled',
};

function wrap(Tab = BackupsTab) {
  const view = { auto_backup_enabled: true, auto_backup_keep_count: 7, update_check_enabled: true };
  return render(
    <MemoryRouter>
      <SettingsContextForTests.Provider value={{ view, save: vi.fn(), showAdvanced: false }}>
        <Tab />
        <ConfirmHost />
        <Toasts />
      </SettingsContextForTests.Provider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  getJSON.mockReset();
  postJSON.mockReset();
  del.mockReset();
  _resetToasts();
  getJSON.mockResolvedValue({ backups: [BACKUP], last_run_at: BACKUP.created_at, restore_pending: false });
});

describe('BackupsTab', () => {
  it('says backups hold keys, and lists version and reason', async () => {
    wrap();
    expect(screen.getByText(/Contains your keys, keep private/)).toBeTruthy();
    expect(await screen.findByText('Bindarr 0.7.0')).toBeTruthy();
    expect(screen.getByText('Scheduled')).toBeTruthy();
  });

  it('shows placeholders, not "Loading…", until the list answers', () => {
    getJSON.mockReturnValue(new Promise(() => {}));
    wrap();
    expect(screen.getByRole('status')).toBeTruthy();
    expect(screen.queryByText('Loading…')).toBeNull();
    expect(screen.queryByText('No backups yet.')).toBeNull();
  });

  it('a failed first load shows the error card, and Try again loads', async () => {
    getJSON.mockRejectedValueOnce(Object.assign(new Error('The database is locked.'), { kind: 'http' }));
    wrap();
    expect(await screen.findByText('Couldn’t load the backups.')).toBeTruthy();
    expect(screen.queryByText('No backups yet.')).toBeNull();
    fireEvent.click(screen.getByText('Try again'));
    expect(await screen.findByText('Bindarr 0.7.0')).toBeTruthy();
  });

  it('an empty list offers Back up now', async () => {
    getJSON.mockResolvedValue({ backups: [], last_run_at: null, restore_pending: false });
    wrap();
    expect(await screen.findByText('No backups yet.')).toBeTruthy();
    expect(screen.getAllByText('Back up now').length).toBe(2);
  });

  it('asks before restoring, then offers a restart', async () => {
    postJSON.mockResolvedValue({ staged: true, from_filename: BACKUP.filename, backup_before: 'bindarr-backup-20261227-130000.db' });
    wrap();
    fireEvent.click(await screen.findByText('Restore'));
    expect(await screen.findByText('Restore this backup?')).toBeTruthy();
    expect(postJSON).not.toHaveBeenCalled();
    expect(screen.getByText(/current database is replaced/)).toBeTruthy();
    expect(screen.getByText(/backs up the current one first/)).toBeTruthy();
    fireEvent.click(screen.getByText('Restore backup'));
    await waitFor(() => expect(postJSON).toHaveBeenCalledWith(`/system/db/backups/${BACKUP.filename}/restore`, {}));
    expect(await screen.findByText('Restart now')).toBeTruthy();
    expect(screen.getByText(/saved as bindarr-backup-20261227-130000.db/)).toBeTruthy();
  });

  it('asks before deleting, and says when it is done', async () => {
    del.mockResolvedValue({});
    wrap();
    fireEvent.click(await screen.findByText('Delete'));
    expect(await screen.findByText('Delete this backup?')).toBeTruthy();
    fireEvent.click(screen.getByText('Cancel'));
    await waitFor(() => expect(screen.queryByText('Delete this backup?')).toBeNull());
    expect(del).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Delete'));
    fireEvent.click(await screen.findByText('Delete backup'));
    await waitFor(() => expect(del).toHaveBeenCalledWith(`/system/db/backups/${BACKUP.filename}`));
    expect(await screen.findByText('Backup deleted')).toBeTruthy();
  });
});

const CHECKS = {
  version: '0.7.0',
  update: { update_available: false, latest: '0.7.0', checked_at: null },
  checks: [{ id: 'db', ok: true, label: 'Database can be written' }],
  db: { size_bytes: 4096, schema_version: 9, latest: 9 },
  backup: { last: null },
  loops: {},
};

describe('StatusTab', () => {
  it('shows placeholders until the checks answer', async () => {
    let answer;
    getJSON.mockReturnValue(new Promise((r) => { answer = r; }));
    wrap(StatusTab);
    expect(screen.getByRole('status')).toBeTruthy();
    answer(CHECKS);
    expect(await screen.findByText('Database can be written')).toBeTruthy();
  });

  it('a failed first load shows the error card with Try again', async () => {
    getJSON.mockRejectedValueOnce(Object.assign(new Error('Bindarr couldn’t read its checks.'), { kind: 'http' }));
    getJSON.mockResolvedValue(CHECKS);
    wrap(StatusTab);
    expect(await screen.findByText('Couldn’t load the status checks.')).toBeTruthy();
    fireEvent.click(screen.getByText('Try again'));
    expect(await screen.findByText('Database can be written')).toBeTruthy();
  });

  it('a refused metadata key is a warning with a way to Settings > Metadata', async () => {
    getJSON.mockResolvedValue({
      ...CHECKS,
      checks: [{
        id: 'metadata_keys', ok: false, level: 'warn',
        label: 'Metadata sites take their API keys',
        detail: 'Hardcover refused the API key. Paste a new one in Settings > Metadata.',
        link: '/settings/metadata',
      }],
    });
    wrap(StatusTab);
    expect(await screen.findByText(/Hardcover refused the API key/)).toBeTruthy();
    expect(screen.getByRole('link', { name: 'Open Settings > Metadata' }).getAttribute('href')).toBe('/settings/metadata');
  });
});
