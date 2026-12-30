// Manga (series from AniList, each volume one book) and magazine titles
// (dated issues found in the indexers). Both are lists of titles, each
// with a page of its items.
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { del, getJSON, patchJSON, postJSON, imageSrc } from '../api.js';
import { usePageTitle } from '../usePageTitle.js';
import { useSearch } from '../useSearch.js';
import { Working } from '../components/Searching.jsx';
import { confirmAction, toast, toastError } from '../feedback.js';
import { Bone, BookIcon, Empty, ErrorCard, Loading } from '../components/states.jsx';
import { useIsAdmin } from '../me.js';
import FolderPicker from '../components/FolderPicker.jsx';
import { N, labels, t, tp } from '../i18n.js';

const BTN =
  'text-xs px-3 py-1.5 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
const BTN_TEAL =
  'text-xs px-3 py-1.5 rounded-sm border border-teal-600 text-teal-700 hover:bg-teal-50 disabled:opacity-40 dark:border-teal-400 dark:text-teal-400 dark:hover:bg-teal-950';
const INPUT =
  'px-3 py-1.5 rounded-md bg-white border border-zinc-300 text-zinc-900 placeholder-zinc-400 text-sm focus:outline-hidden focus:border-teal-600 dark:bg-zinc-950 dark:border-zinc-700 dark:placeholder-zinc-500 dark:text-zinc-100 dark:focus:border-teal-400';
const PANEL = 'rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900';

function Cover({ url, alt }) {
  return url ? (
    <img src={imageSrc(url)} alt={alt} loading="lazy" className="w-full aspect-[2/3] object-cover bg-zinc-100 dark:bg-zinc-800" />
  ) : (
    <div className="w-full aspect-[2/3] flex items-center justify-center bg-zinc-100 text-zinc-400 text-xs dark:bg-zinc-800 dark:text-zinc-500">
      {t('No cover')}
    </div>
  );
}

function TitleCard({ to, cover, name, line, counts }) {
  return (
    <Link
      to={to}
      className="rounded-lg overflow-hidden bg-white border border-zinc-200 hover:border-teal-500 dark:bg-zinc-900 dark:border-zinc-800 dark:hover:border-teal-400 transition"
    >
      <Cover url={cover} alt={name} />
      <div className="p-2">
        <p className="text-sm font-medium text-zinc-900 dark:text-zinc-100 line-clamp-2">{name}</p>
        {line && <p className="text-xs text-zinc-500 dark:text-zinc-400 truncate">{line}</p>}
        <p className="mt-1 text-xs tabular-nums text-teal-700 dark:text-teal-400">{counts}</p>
      </div>
    </Link>
  );
}

function Switch({ on, onChange, label, title, ariaLabel }) {
  return (
    <label className="flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300" title={title}>
      <button
        type="button"
        onClick={() => onChange(!on)}
        role="switch"
        aria-checked={on}
        aria-label={ariaLabel || label}
        className={`relative inline-flex h-5 w-9 shrink-0 rounded-full transition-colors ${
          on ? 'bg-teal-600 dark:bg-teal-500' : 'bg-zinc-300 dark:bg-zinc-700'
        }`}
      >
        <span
          className={`inline-block h-4 w-4 transform rounded-full bg-white shadow-sm transition-transform mt-0.5 ${
            on ? 'translate-x-[18px]' : 'translate-x-0.5'
          }`}
        />
      </button>
      {label}
    </label>
  );
}

// One volume or issue: a row with its state and a "wanted" switch.
function ItemRow({ item, format, onToggle }) {
  const have = format === 'manga' ? item.has_manga : item.has_magazine;
  const state = have
    ? { text: t('Here'), cls: 'bg-teal-100 text-teal-800 dark:bg-teal-900/60 dark:text-teal-200' }
    : item.status === 'downloading'
      ? { text: t('Downloading'), cls: 'bg-sky-100 text-sky-800 dark:bg-sky-900/60 dark:text-sky-200' }
      : item.monitored
        ? { text: t('Wanted'), cls: 'bg-amber-100 text-amber-800 dark:bg-amber-900/60 dark:text-amber-200' }
        : { text: t('Not wanted'), cls: 'bg-zinc-100 text-zinc-600 dark:bg-zinc-800 dark:text-zinc-400' };
  return (
    <li className="flex items-center gap-3 px-3 py-2">
      <Link to={`/books/${item.id}`} className="flex-1 min-w-0 truncate text-sm text-zinc-900 hover:text-teal-700 dark:text-zinc-100 dark:hover:text-teal-300">
        {item.title}
      </Link>
      <span className={`shrink-0 rounded-sm px-1.5 py-0.5 text-xs ${state.cls}`}>{state.text}</span>
      {!have && onToggle && (
        <Switch
          on={item.monitored}
          onChange={(v) => onToggle(item, v)}
          label=""
          ariaLabel={t('Want {title}', { title: item.title })}
          title={item.monitored ? t('Stop wanting it') : t('Want it')}
        />
      )}
    </li>
  );
}

// empty: { title, body } for the card shown when there are no items yet.
function ItemList({ items, format, onToggle, empty }) {
  const [filter, setFilter] = useState('');
  const shown = useMemo(() => {
    const f = filter.trim().toLowerCase();
    return f ? items.filter((i) => i.title.toLowerCase().includes(f)) : items;
  }, [items, filter]);
  if (!items.length) {
    return <Empty icon={<BookIcon />} title={empty.title}>{empty.body}</Empty>;
  }
  return (
    <div className="space-y-2">
      {items.length > 12 && (
        <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder={t('Filter…')} aria-label={t('Filter the list')} className={`${INPUT} w-full max-w-md`} />
      )}
      {shown.length === 0 ? (
        <Empty compact title={t('Nothing matches this filter.')} action={{ label: t('Clear the filter'), onClick: () => setFilter('') }} />
      ) : (
        <ul className="rounded-lg border border-zinc-200 bg-white divide-y divide-zinc-100 dark:border-zinc-800 dark:bg-zinc-900 dark:divide-zinc-800">
          {shown.map((i) => (
            <ItemRow key={i.id} item={i} format={format} onToggle={onToggle} />
          ))}
        </ul>
      )}
    </div>
  );
}

// A search's result as a toast; a skipped search is info, not done.
function searchToast(result) {
  if (result?.skipped) toast.info(t('Search skipped: {reason}', { reason: result.skipped }));
  else toast(t('Searched {checked}, grabbed {grabbed}.', { checked: result?.checked ?? 0, grabbed: result?.grabbed ?? 0 }));
}

// Placeholders for a title page (cover, name, a few lines, then the list).
function TitlePageBones({ label }) {
  return (
    <div className="space-y-4">
      <div className={`${PANEL} flex flex-col sm:flex-row gap-4`}>
        <Bone className="w-28 aspect-[2/3] shrink-0 rounded-sm" />
        <div className="flex-1 space-y-3">
          <Bone className="h-6 w-56 max-w-full" />
          <Bone className="h-4 w-72 max-w-full" />
          <Bone className="h-4 w-full" />
          <Bone className="h-8 w-64 max-w-full" />
        </div>
      </div>
      <Loading shape="rows" label={label} />
    </div>
  );
}

// What a title page shows when its first load failed: "gone" for a 404,
// otherwise the error card with Try again.
function TitleLoadError({ error, onRetry, gone, failed, back, backLabel }) {
  if (error?.status === 404) {
    return (
      <Empty title={gone} action={{ to: back, label: backLabel }}>
        {t('It may have been removed.')}
      </Empty>
    );
  }
  return (
    <div className="space-y-4">
      <ErrorCard error={error} onRetry={onRetry} title={failed} />
      <Link to={back} className="text-sm text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">← {backLabel}</Link>
    </div>
  );
}

// ---- Manga -----------------------------------------------------------------

const MONITOR_LABELS = labels({ all: N('All volumes'), future: N('New volumes only'), none: N('None (list only)') });

export function Manga() {
  usePageTitle(t('Manga'));
  // Users browse read-only: no find-to-add panel.
  const admin = useIsAdmin();
  const navigate = useNavigate();
  const [series, setSeries] = useState(null);
  const [query, setQuery] = useState('');
  const [monitor, setMonitor] = useState('all');
  const [chapters, setChapters] = useState(false);
  const [adding, setAdding] = useState(null);
  // series is null until the first load answers (placeholders).
  const [loadError, setLoadError] = useState(null);
  const box = useRef(null);
  const findRef = useRef(null);
  const { results, searching, error: searchError, clear } = useSearch({ query, format: 'manga' });

  useEffect(() => {
    getJSON('/manga/series').then(setSeries, setLoadError);
  }, []);

  function retryLoad() {
    setLoadError(null);
    getJSON('/manga/series').then(setSeries, setLoadError);
  }

  async function add(cand) {
    setAdding(cand.foreign_id);
    try {
      const out = await postJSON('/manga/series', { ...cand, monitor, include_chapters: chapters });
      clear();
      setQuery('');
      toast(t('Added {title}.', { title: cand.title }));
      navigate(`/manga/series/${out.id}`);
    } catch (e) {
      toastError(e);
    } finally {
      setAdding(null);
    }
  }

  return (
    <div className="space-y-4">
      {admin && (
      <div className={PANEL} ref={box}>
        <div className="flex flex-wrap items-center gap-2">
          <input
            ref={findRef}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('Find a manga to add (AniList)…')}
            aria-label={t('Find a manga')}
            className={`${INPUT} flex-1 min-w-[min(240px,100%)]`}
          />
          <select value={monitor} onChange={(e) => setMonitor(e.target.value)} className={INPUT} aria-label={t('Volumes to want')}>
            {Object.entries(MONITOR_LABELS).map(([v, l]) => (
              <option key={v} value={v}>{l}</option>
            ))}
          </select>
          <Switch on={chapters} onChange={setChapters} label={t('Chapters too')} title={t('Also want chapters that aren\'t in a volume yet')} />
        </div>
        {searching && <p className="mt-2 text-xs text-zinc-500"><Working /></p>}
        {searchError && <p className="mt-2 text-xs text-red-600 dark:text-red-400">{searchError}</p>}
        {results.length > 0 && (
          <ul className="mt-3 divide-y divide-zinc-100 dark:divide-zinc-800">
            {results.map((r) => (
              <li key={r.foreign_id} className="flex items-center gap-3 py-2">
                {r.cover_url ? (
                  <img src={imageSrc(r.cover_url)} alt="" className="h-14 w-10 object-cover rounded-sm bg-zinc-100 dark:bg-zinc-800" />
                ) : (
                  <div className="h-14 w-10 rounded-sm bg-zinc-100 dark:bg-zinc-800" />
                )}
                <div className="flex-1 min-w-0">
                  <p className="flex items-center gap-2 text-sm text-zinc-900 dark:text-zinc-100">
                    <span className="truncate">{r.title}</span>
                    {/* AniList marks it adult: shown, not hidden; the admin decides. */}
                    {r.adult === true && (
                      <span className="shrink-0 rounded-sm bg-amber-100 px-1.5 py-0.5 text-[11px] font-medium text-amber-900 dark:bg-amber-900/40 dark:text-amber-200">
                        {t('Adult')}
                      </span>
                    )}
                  </p>
                  <p className="text-xs text-zinc-500 dark:text-zinc-400 truncate">
                    {[r.authors?.[0], r.published_date?.slice(0, 4), r.volumes ? tp(r.volumes, '{n} volume', '{n} volumes') : r.status?.toLowerCase()]
                      .filter(Boolean)
                      .join(' · ')}
                  </p>
                </div>
                <button onClick={() => add(r)} disabled={adding != null} className={BTN_TEAL}>
                  {adding === r.foreign_id ? t('Adding…') : t('Add')}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      )}

      {loadError ? (
        <ErrorCard error={loadError} onRetry={retryLoad} title={t('Couldn’t load your manga.')} />
      ) : series == null ? (
        <Loading shape="cards" label={t('Loading manga')} />
      ) : series.length === 0 ? (
        <Empty
          icon={<BookIcon />}
          title={t('No manga yet.')}
          action={admin ? { label: t('Find a manga'), onClick: () => findRef.current?.focus() } : undefined}
        >
          {admin ? t('Find one above. Its volumes come from AniList and MangaDex, and the wanted ones are searched for in Prowlarr.') : null}
        </Empty>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {series.map((s) => (
            <TitleCard
              key={s.id}
              to={`/manga/series/${s.id}`}
              cover={s.cover_url}
              name={s.name}
              line={s.author}
              counts={s.wanted
                ? t('{have} of {volumes} vol. · {wanted} wanted', { have: s.have, volumes: s.volumes, wanted: s.wanted })
                : t('{have} of {volumes} vol.', { have: s.have, volumes: s.volumes })}
            />
          ))}
        </div>
      )}
    </div>
  );
}

export function MangaSeries() {
  const { id } = useParams();
  // Users browse read-only: no switches, refresh, search, remove or listing.
  const admin = useIsAdmin();
  const navigate = useNavigate();
  const [s, setS] = useState(null);
  const [busy, setBusy] = useState(null);
  // s is null until the first load answers (placeholders); a failed
  // first load shows the error card. Action errors are toasts.
  const [loadError, setLoadError] = useState(null);
  const [upTo, setUpTo] = useState('');
  usePageTitle(s?.name || t('Manga'));

  useEffect(() => {
    getJSON(`/manga/series/${id}`).then(setS, setLoadError);
  }, [id]);

  function retryLoad() {
    setLoadError(null);
    getJSON(`/manga/series/${id}`).then(setS, setLoadError);
  }

  async function run(name, fn) {
    setBusy(name);
    try {
      await fn();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(null);
    }
  }
  const reload = async () => setS(await getJSON(`/manga/series/${id}`));
  const patch = (body) => run('patch', async () => { await patchJSON(`/manga/series/${id}`, body); await reload(); });

  async function remove() {
    const ok = await confirmAction({
      title: t('Remove this manga?'),
      body: t('Volumes you don’t have yet are taken out of Bindarr. Volumes with a file stay in your library.'),
      action: t('Remove manga'),
    });
    if (!ok) return;
    run('del', async () => {
      await del(`/manga/series/${id}`);
      toast(t('Removed {name}.', { name: s.name }));
      navigate('/manga');
    });
  }

  if (!s) {
    if (loadError) {
      return (
        <TitleLoadError
          error={loadError}
          onRetry={retryLoad}
          gone={t('This manga isn’t here any more.')}
          failed={t('Couldn’t load this manga.')}
          back="/manga"
          backLabel={t('All manga')}
        />
      );
    }
    return <TitlePageBones label={t('Loading this manga')} />;
  }
  return (
    <div className="space-y-4">
      <Link to="/manga" className="text-sm text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">← {t('All manga')}</Link>
      <div className={`${PANEL} flex flex-col sm:flex-row gap-4`}>
        <div className="w-28 shrink-0"><Cover url={s.cover_url} alt={s.name} /></div>
        <div className="flex-1 min-w-0 space-y-2">
          <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{s.name}</h1>
          <p className="text-sm text-zinc-500 dark:text-zinc-400">
            {t('by {author}', { author: <Link to={`/authors/${s.author_id}`} className="text-teal-700 underline underline-offset-2 hover:text-teal-600 dark:text-teal-400">{s.author}</Link> })}
            {' · '}
            <span className="tabular-nums">
              {s.chapters
                ? t('{have} of {volumes} volumes here, {chapters} chapters listed', { have: s.have, volumes: s.volumes, chapters: s.chapters })
                : t('{have} of {volumes} volumes here', { have: s.have, volumes: s.volumes })}
            </span>
          </p>
          {s.alt_names.length > 0 && <p className="text-xs text-zinc-500 dark:text-zinc-400">{t('Also: {names}', { names: s.alt_names.slice(0, 4).join(' · ') })}</p>}
          {s.description && <p className="text-sm text-zinc-700 dark:text-zinc-300 line-clamp-4 whitespace-pre-line">{s.description}</p>}
          {admin && (
          <>
          <div className="flex flex-wrap items-center gap-3 pt-1">
            <Switch on={s.monitor_new !== 'none'} onChange={(v) => patch({ monitor_new: v ? 'all' : 'none' })} label={t('Want new volumes')} />
            <Switch on={s.include_chapters} onChange={(v) => patch({ include_chapters: v })} label={t('Chapters too')} />
            <FolderPicker value={s.library_folder_id} onChange={(v) => patch({ library_folder_id: v })} />
            <button
              className={BTN}
              disabled={busy != null}
              onClick={() => run('refresh', async () => {
                setS(await postJSON(`/manga/series/${id}/refresh`));
                toast(t('Refreshed the volume list.'));
              })}
            >
              {busy === 'refresh' ? t('Refreshing…') : t('Refresh volumes')}
            </button>
            <button className={BTN_TEAL} disabled={busy != null || s.wanted === 0} onClick={() => run('search', async () => searchToast(await postJSON(`/manga/series/${id}/search`)))}>
              {busy === 'search' ? <Working /> : t('Search {n} wanted', { n: s.wanted })}
            </button>
            <button className="text-xs px-3 py-1.5 text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400" disabled={busy != null} onClick={remove}>{t('Remove')}</button>
          </div>
          <form
            className="flex flex-wrap items-center gap-2 pt-1"
            onSubmit={(e) => {
              e.preventDefault();
              const n = parseInt(upTo, 10);
              if (n > 0) run('vols', async () => { setS(await postJSON(`/manga/series/${id}/volumes`, { up_to: n })); setUpTo(''); toast(t('Listed volumes 1 to {n}.', { n })); });
            }}
          >
            <label className="text-xs text-zinc-500 dark:text-zinc-400" htmlFor="up-to">{t('List volumes 1 to')}</label>
            <input id="up-to" type="number" min="1" max="400" value={upTo} onChange={(e) => setUpTo(e.target.value)} className={`${INPUT} w-24`} />
            <button className={BTN} disabled={!upTo || busy != null}>{t('List')}</button>
          </form>
          </>
          )}
        </div>
      </div>
      <ItemList
        items={s.items || []}
        format="manga"
        empty={{
          title: t('No volumes listed yet.'),
          body: admin ? t('AniList and MangaDex don’t count this manga’s volumes yet: list them by hand above.') : null,
        }}
        onToggle={admin ? (item, v) => run('item', async () => { await patchJSON(`/manga/${item.id}`, { monitored: v }); await reload(); }) : undefined}
      />
    </div>
  );
}

// ---- Magazines -------------------------------------------------------------

export function MagazineTitles() {
  // Users browse read-only: no add form.
  const admin = useIsAdmin();
  const [titles, setTitles] = useState(null);
  const [name, setName] = useState('');
  const [publisher, setPublisher] = useState('');
  const [allNew, setAllNew] = useState(true);
  const [busy, setBusy] = useState(false);
  const [loadError, setLoadError] = useState(null);
  const navigate = useNavigate();
  const nameRef = useRef(null);

  function load() {
    setLoadError(null);
    getJSON('/magazines/titles').then(setTitles, setLoadError);
  }

  useEffect(() => {
    getJSON('/magazines/titles').then(setTitles, setLoadError);
  }, []);

  async function add(e) {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      const out = await postJSON('/magazines/titles', {
        name: name.trim(),
        publisher: publisher.trim() || null,
        monitor_new: allNew ? 'all' : 'none',
      });
      navigate(`/magazines/titles/${out.id}`);
    } catch (err) {
      toastError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="space-y-3" aria-label={t('Magazine titles')}>
      {admin && (
      <form onSubmit={add} className={`${PANEL} flex flex-wrap items-center gap-2`}>
        <input ref={nameRef} value={name} onChange={(e) => setName(e.target.value)} placeholder={t('Magazine name, e.g. Wired')} aria-label={t('Magazine name')} className={`${INPUT} flex-1 min-w-[min(200px,100%)]`} />
        <input value={publisher} onChange={(e) => setPublisher(e.target.value)} placeholder={t('Publisher (optional)')} aria-label={t('Publisher')} className={`${INPUT} w-full sm:w-48`} />
        <Switch on={allNew} onChange={setAllNew} label={t('All new issues')} title={t('Want every issue from today on')} />
        <button className={BTN_TEAL} disabled={busy || !name.trim()}>{busy ? <Working>{t('Looking for issues…')}</Working> : t('Add magazine')}</button>
      </form>
      )}
      {loadError ? (
        <ErrorCard error={loadError} onRetry={load} title={t('Couldn’t load your magazines.')} />
      ) : titles === null ? (
        <Loading shape="cards" count={6} label={t('Loading magazines')} />
      ) : titles.length === 0 ? (
        <Empty icon={<BookIcon />} title={t('No magazines yet.')} action={admin ? { label: t('Add a magazine'), onClick: () => nameRef.current?.focus() } : undefined}>
          {admin ? t('Type a magazine’s name above. Bindarr finds its issues by date.') : null}
        </Empty>
      ) : (
        <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-4">
          {titles.map((m) => (
            <TitleCard
              key={m.id}
              to={`/magazines/titles/${m.id}`}
              cover={m.cover_url}
              name={m.name}
              line={m.latest_issue ? t('Newest: {issue}', { issue: m.latest_issue }) : t('No issues found yet')}
              counts={m.wanted
                ? t('{have} here · {wanted} wanted', { have: m.have, wanted: m.wanted })
                : t('{have} here', { have: m.have })}
            />
          ))}
        </div>
      )}
    </section>
  );
}

export function MagazineTitle() {
  const { id } = useParams();
  // Users browse read-only: no switch, look/search, remove or want-by-date.
  const admin = useIsAdmin();
  const navigate = useNavigate();
  const [mag, setT] = useState(null);
  const [busy, setBusy] = useState(null);
  // mag is null until the first load answers (placeholders); a failed
  // first load shows the error card. Action errors are toasts.
  const [loadError, setLoadError] = useState(null);
  const [month, setMonth] = useState('');
  usePageTitle(mag?.name || t('Magazine'));

  useEffect(() => {
    getJSON(`/magazines/titles/${id}`).then(setT, setLoadError);
  }, [id]);

  function retryLoad() {
    setLoadError(null);
    getJSON(`/magazines/titles/${id}`).then(setT, setLoadError);
  }

  async function run(name, fn) {
    setBusy(name);
    try {
      await fn();
    } catch (e) {
      toastError(e);
    } finally {
      setBusy(null);
    }
  }
  const reload = async () => setT(await getJSON(`/magazines/titles/${id}`));

  async function remove() {
    const ok = await confirmAction({
      title: t('Remove this magazine?'),
      body: t('Issues you don’t have yet are taken out of Bindarr. Issues with a file stay in your library.'),
      action: t('Remove magazine'),
    });
    if (!ok) return;
    run('del', async () => {
      await del(`/magazines/titles/${id}`);
      toast(t('Removed {name}.', { name: mag.name }));
      navigate('/magazines');
    });
  }

  if (!mag) {
    if (loadError) {
      return (
        <TitleLoadError
          error={loadError}
          onRetry={retryLoad}
          gone={t('This magazine isn’t here any more.')}
          failed={t('Couldn’t load this magazine.')}
          back="/magazines"
          backLabel={t('All magazines')}
        />
      );
    }
    return <TitlePageBones label={t('Loading this magazine')} />;
  }
  return (
    <div className="space-y-4">
      <Link to="/magazines" className="text-sm text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">← {t('All magazines')}</Link>
      <div className={`${PANEL} space-y-2`}>
        <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{mag.name}</h1>
        <p className="text-sm text-zinc-500 dark:text-zinc-400 tabular-nums">
          {mag.publisher ? `${mag.publisher} · ` : ''}
          {t('{issues} issues found · {have} here · {wanted} wanted', { issues: mag.issues, have: mag.have, wanted: mag.wanted })}
        </p>
        {admin && (
        <>
        <div className="flex flex-wrap items-center gap-3 pt-1">
          <Switch
            on={mag.monitor_new === 'all'}
            onChange={(v) => run('patch', async () => { await patchJSON(`/magazines/titles/${id}`, { monitor_new: v ? 'all' : 'none' }); await reload(); })}
            label={t('All new issues')}
            title={mag.monitor_since ? t('Want every issue from {date} on', { date: mag.monitor_since }) : t('Want every new issue')}
          />
          <FolderPicker
            value={mag.library_folder_id}
            onChange={(v) => run('patch', async () => { await patchJSON(`/magazines/titles/${id}`, { library_folder_id: v }); await reload(); })}
          />
          <button
            className={BTN}
            disabled={busy != null}
            onClick={() => run('refresh', async () => {
              const out = await postJSON(`/magazines/titles/${id}/refresh`);
              setT(out.title);
              toast(out.added ? tp(out.added, 'Found {n} new issue.', 'Found {n} new issues.') : t('No new issues found.'));
            })}
          >
            {busy === 'refresh' ? t('Looking…') : t('Look for issues')}
          </button>
          <button className={BTN_TEAL} disabled={busy != null || mag.wanted === 0} onClick={() => run('search', async () => searchToast(await postJSON(`/magazines/titles/${id}/search`)))}>
            {busy === 'search' ? <Working /> : t('Search {n} wanted', { n: mag.wanted })}
          </button>
          <button className="text-xs px-3 py-1.5 text-zinc-500 hover:text-red-600 dark:text-zinc-400 dark:hover:text-red-400" disabled={busy != null} onClick={remove}>{t('Remove')}</button>
        </div>
        <form
          className="flex flex-wrap items-center gap-2 pt-1"
          onSubmit={(e) => {
            e.preventDefault();
            if (month) run('issue', async () => { await postJSON(`/magazines/titles/${id}/issues`, { date: month }); setMonth(''); await reload(); toast(t('Now wanting the issue of {month}.', { month })); });
          }}
        >
          <label className="text-xs text-zinc-500 dark:text-zinc-400" htmlFor="issue-month">{t('Want the issue of')}</label>
          <input id="issue-month" type="month" value={month} onChange={(e) => setMonth(e.target.value)} className={INPUT} />
          <button className={BTN} disabled={!month || busy != null}>{t('Want it')}</button>
        </form>
        </>
        )}
        <p className="text-xs text-zinc-500 dark:text-zinc-400">
          {admin
            ? t('Issues are found by searching Prowlarr for the name and reading the date in each release, here and on every discovery sweep. They\'re saved as PDF in {folder}.', { folder: `Magazines/${mag.name}/` })
            : t('Bindarr finds new issues by their date and adds them here.')}
        </p>
      </div>
      <ItemList
        items={mag.items || []}
        format="magazine"
        empty={{
          title: t('No issues found yet.'),
          body: admin ? t('Press Look for issues (it needs Prowlarr), or want one by its date above.') : null,
        }}
        onToggle={admin ? (item, v) => run('item', async () => { await patchJSON(`/magazines/${item.id}`, { monitored: v }); await reload(); }) : undefined}
      />
    </div>
  );
}
