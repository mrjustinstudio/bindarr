import { useCallback, useEffect, useRef, useState } from 'react';

import { del, getJSON, patchJSON, postJSON } from '../api.js';
import { Empty, ErrorCard, Loading } from '../components/states.jsx';
import { confirmAction, toast, toastError } from '../feedback.js';
import { formatDate, timeAgo } from '../format.js';
import { N, labels, t } from '../i18n.js';
import { useMe } from '../me.js';
import { usePageTitle } from '../usePageTitle.js';

// Settings > Users (DESIGN-RULES A8): who can sign in, and as what.
// Admin can do everything; User can browse the library but not change it.
// A role change or password reset signs that person out everywhere.

const MIN_PASSWORD = 8;
const ROLE_LABEL = labels({ admin: N('Admin'), user: N('User') });

const input =
  'w-full rounded-md border border-zinc-300 bg-white px-3 py-2 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-950 dark:text-zinc-100';
const button =
  'min-h-[40px] rounded-md px-3 text-sm font-medium disabled:opacity-50';
const primary = `${button} bg-teal-700 text-white hover:bg-teal-600`;
const quiet = `${button} border border-zinc-300 text-zinc-700 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800`;

export default function Users() {
  usePageTitle(t('Users'));
  const me = useMe();
  const [list, setList] = useState(null);
  const [error, setError] = useState(null);
  const [adding, setAdding] = useState(false);
  const [changes, setChanges] = useState(0);
  const loaded = useRef(false);

  // Bumping `version` reloads the list (after an add, change or delete).
  const [version, setVersion] = useState(0);
  const load = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    let live = true;
    getJSON('/users')
      .then((r) => {
        if (!live) return;
        setList(r.users);
        setError(null);
        loaded.current = true;
      })
      .catch((e) => {
        if (!live) return;
        if (loaded.current) toastError(e);
        else setError(e);
      });
    return () => { live = false; };
  }, [version]);

  if (me.method !== 'forms') {
    return (
      <Empty title={t('Sign-in is off, so everyone is an admin.')} action={{ to: '/settings/security', label: t('Turn on sign-in') }}>
        {t('Turn on sign-in under Security to give each person their own name and password.')}
      </Empty>
    );
  }
  if (error) return <ErrorCard error={error} onRetry={() => { setError(null); load(); }} title={t('Couldn’t load the users.')} />;
  if (!list) return <Loading shape="rows" count={3} label={t('Loading users')} />;

  const admins = list.filter((u) => u.role === 'admin').length;

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-zinc-600 dark:text-zinc-400">
          {t('{admin} can do everything. {user} can browse the library, calendar and history but can’t change anything.', {
            admin: <strong>{t('Admin')}</strong>,
            user: <strong>{t('User')}</strong>,
          })}
        </p>
        {!adding && (
          <button type="button" className={primary} onClick={() => setAdding(true)}>
            {t('Add user')}
          </button>
        )}
      </div>

      {adding && <AddUser onDone={(added) => { setAdding(false); if (added) { load(); setChanges((n) => n + 1); } }} />}

      <ul className="divide-y divide-zinc-200 rounded-lg border border-zinc-200 bg-white dark:divide-zinc-800 dark:border-zinc-800 dark:bg-zinc-900">
        {list.map((u) => (
          <UserRow key={u.id} user={u} isMe={u.id === me.userId} lastAdmin={u.role === 'admin' && admins <= 1} onChanged={() => { load(); setChanges((n) => n + 1); }} />
        ))}
      </ul>

      <RecentChanges key={changes} />
    </section>
  );
}

// Who added, changed, reset or deleted whom (the server's audit events).
function RecentChanges() {
  const [events, setEvents] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let live = true;
    getJSON('/system/events?limit=20')
      .then((r) => { if (live) setEvents(r.events); })
      .catch((e) => { if (live) setError(e); });
    return () => { live = false; };
  }, []);

  return (
    <section aria-labelledby="users-changes" className="space-y-2">
      <h3 id="users-changes" className="text-sm font-semibold text-zinc-700 dark:text-zinc-300">{t('Recent changes')}</h3>
      {error ? (
        <ErrorCard compact error={error} title={t('Couldn’t load the recent changes.')} />
      ) : !events ? (
        <Loading shape="rows" count={2} label={t('Loading recent changes')} />
      ) : events.length === 0 ? (
        <p className="text-sm text-zinc-500 dark:text-zinc-400">{t('No changes yet.')}</p>
      ) : (
        <ul className="space-y-1 text-sm text-zinc-700 dark:text-zinc-300">
          {events.map((e) => (
            <li key={e.id}>
              <span className="font-medium">{e.actor}</span> {e.action}
              {e.target && <> <span className="font-medium">{e.target}</span></>}
              {e.detail && <span className="text-zinc-500 dark:text-zinc-400"> ({e.detail})</span>}
              <span className="text-xs text-zinc-500 dark:text-zinc-400"> · {timeAgo(e.at)}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function AddUser({ onDone }) {
  const [name, setName] = useState('');
  const [password, setPassword] = useState('');
  const [role, setRole] = useState('user');
  const [busy, setBusy] = useState(false);
  const short = password.length > 0 && password.length < MIN_PASSWORD;

  async function submit(e) {
    e.preventDefault();
    if (busy || !name.trim() || password.length < MIN_PASSWORD) return;
    setBusy(true);
    try {
      await postJSON('/users', { username: name.trim(), password, role });
      toast(t('{name} added', { name: name.trim() }));
      onDone(true);
    } catch (err) {
      toastError(err);
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label={t('Add user')} className="space-y-3 rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="block text-sm">
          <span className="mb-1 block text-zinc-700 dark:text-zinc-300">{t('Name')}</span>
          <input className={input} value={name} onChange={(e) => setName(e.target.value)} autoComplete="off" maxLength={64} required />
        </label>
        <label className="block text-sm">
          <span className="mb-1 block text-zinc-700 dark:text-zinc-300">{t('Password')}</span>
          <input className={input} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" maxLength={256} required />
          <span className={`mt-1 block text-xs ${short ? 'text-red-600 dark:text-red-400' : 'text-zinc-500 dark:text-zinc-400'}`}>
            {t('At least {n} characters. Give it to them yourself; they can change it under My account.', { n: MIN_PASSWORD })}
          </span>
        </label>
        <label className="block text-sm">
          <span className="mb-1 block text-zinc-700 dark:text-zinc-300">{t('Role')}</span>
          <select className={input} value={role} onChange={(e) => setRole(e.target.value)}>
            <option value="user">{t('User')}</option>
            <option value="admin">{t('Admin')}</option>
          </select>
        </label>
      </div>
      <div className="flex gap-2">
        <button type="submit" className={primary} disabled={busy || !name.trim() || password.length < MIN_PASSWORD}>
          {busy ? t('Adding…') : t('Add user')}
        </button>
        <button type="button" className={quiet} onClick={() => onDone(false)} disabled={busy}>
          {t('Cancel')}
        </button>
      </div>
    </form>
  );
}

function UserRow({ user, isMe, lastAdmin, onChanged }) {
  const [resetting, setResetting] = useState(false);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const other = user.role === 'admin' ? 'user' : 'admin';
  const guard = lastAdmin ? t('Bindarr needs at least one admin.') : undefined;

  // Runs one change; true when it worked.
  async function run(fn, done) {
    if (busy) return false;
    setBusy(true);
    try {
      await fn();
      toast(done);
      onChanged();
      return true;
    } catch (e) {
      toastError(e);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function changeRole() {
    const ok = await confirmAction({
      title: other === 'admin'
        ? t('Make {name} an admin?', { name: user.username })
        : t('Make {name} a user?', { name: user.username }),
      body: other === 'admin'
        ? t('{name} will be able to change settings and delete books. They’re signed out everywhere and sign in again.', { name: user.username })
        : t('{name} will only be able to browse. They’re signed out everywhere and sign in again.', { name: user.username }),
      action: other === 'admin' ? t('Make admin') : t('Make user'),
      danger: false,
    });
    if (!ok) return;
    const done = await run(() => patchJSON(`/users/${user.id}`, { role: other }), other === 'admin' ? t('{name} is now an admin', { name: user.username }) : t('{name} is now a user', { name: user.username }));
    // Your own role changed: reload so every page shows what you may do now.
    if (done && isMe) window.location.reload();
  }

  async function remove() {
    const ok = await confirmAction({
      title: t('Delete {name}?', { name: user.username }),
      body: t('{name} can’t sign in any more. Their books and settings aren’t touched. This can’t be undone.', { name: user.username }),
      action: t('Delete user'),
    });
    if (ok) run(() => del(`/users/${user.id}`), t('{name} deleted', { name: user.username }));
  }

  function savePassword(e) {
    e.preventDefault();
    if (password.length < MIN_PASSWORD) return;
    run(() => postJSON(`/users/${user.id}/password`, { password }), t('New password set for {name}', { name: user.username })).then((done) => {
      if (!done) return;
      setPassword('');
      setResetting(false);
    });
  }

  return (
    <li className="p-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1">
          <p className="font-medium text-zinc-900 dark:text-zinc-100">
            {user.username}
            {isMe && <span className="ml-2 text-xs font-normal text-zinc-500 dark:text-zinc-400">{t('(you)')}</span>}
          </p>
          <p className="text-xs text-zinc-500 dark:text-zinc-400">
            {user.last_login_at ? t('Last signed in {when}', { when: timeAgo(user.last_login_at) }) : t('Hasn’t signed in yet')}
            {user.created_at && ` · ${t('Added {date}', { date: formatDate(user.created_at) })}`}
          </p>
        </div>
        <span
          className={`rounded-full px-2 py-0.5 text-xs font-medium ${user.role === 'admin'
            ? 'bg-teal-100 text-teal-800 dark:bg-teal-900/40 dark:text-teal-200'
            : 'bg-zinc-100 text-zinc-700 dark:bg-zinc-800 dark:text-zinc-300'}`}
        >
          {ROLE_LABEL[user.role]}
        </span>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={quiet} onClick={changeRole} disabled={busy || lastAdmin} title={guard}>
            {other === 'admin' ? t('Make admin') : t('Make user')}
          </button>
          <button type="button" className={quiet} onClick={() => setResetting((r) => !r)} disabled={busy} aria-expanded={resetting}>
            {t('Reset password')}
          </button>
          <button
            type="button"
            className={`${button} border border-red-300 text-red-700 hover:bg-red-50 dark:border-red-900 dark:text-red-300 dark:hover:bg-red-950`}
            onClick={remove}
            disabled={busy || lastAdmin || isMe}
            title={isMe ? t('You can’t delete your own account.') : guard}
          >
            {t('Delete')}
          </button>
        </div>
      </div>
      {resetting && (
        <form onSubmit={savePassword} className="mt-3 flex flex-wrap items-end gap-2" aria-label={t('New password for {name}', { name: user.username })}>
          <label className="block flex-1 text-sm">
            <span className="mb-1 block text-zinc-700 dark:text-zinc-300">{t('New password for {name}', { name: user.username })}</span>
            <input className={input} type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="new-password" maxLength={256} />
            <span className="mt-1 block text-xs text-zinc-500 dark:text-zinc-400">
              {t('At least {n} characters.', { n: MIN_PASSWORD })}{' '}
              {isMe ? t('Your other browsers are signed out.') : t('{name} is signed out everywhere.', { name: user.username })}
            </span>
          </label>
          <button type="submit" className={primary} disabled={busy || password.length < MIN_PASSWORD}>
            {t('Set password')}
          </button>
        </form>
      )}
    </li>
  );
}
