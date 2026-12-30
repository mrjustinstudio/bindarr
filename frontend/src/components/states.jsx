import { useEffect, useRef } from 'react';
import { Link } from 'react-router';
import { onConnectionChange } from '../api.js';
import { errorDetails, errorText, isNotSetUp, useSlow } from '../feedback.js';
import { Book, Check, CircleAlert, Inbox, Info, Lock, Plug, Search, X } from 'lucide-react';
import { t } from '../i18n.js';

// The states every page has (DESIGN-RULES A3): loading placeholders,
// empty, not set up, error with Try again, and not allowed. Requestarr,
// Arcadarr, Bookend and The Vault carry the same pieces, so a page looks
// and reads the same whichever app it's in.

// --- Loading ------------------------------------------------------------

// One pulsing grey shape. Size it with className (h-4 w-32 ...).
export function Bone({ className = '' }) {
  return <span aria-hidden="true" className={`block rounded-md bg-zinc-200 dark:bg-zinc-800 motion-safe:animate-pulse ${className}`} />;
}

function StillWorking() {
  const slow = useSlow(true);
  if (!slow) return null;
  return <p className="text-sm text-zinc-500 dark:text-zinc-400">{t('Still working…')}</p>;
}

// Placeholders in the page's own shape: "rows" (a table or list), "cards"
// (a cover grid), "form" (a settings card) or "tiles" (dashboard numbers).
// The live region tells a screen reader the page is loading.
export function Loading({ shape = 'rows', count, label }) {
  return (
    <div role="status" aria-live="polite" className="space-y-3">
      <span className="sr-only">{label || t('Loading')}…</span>
      {shape === 'cards' && <CardBones count={count ?? 12} />}
      {shape === 'rows' && <RowBones count={count ?? 6} />}
      {shape === 'form' && <FormBones count={count ?? 4} />}
      {shape === 'tiles' && <TileBones count={count ?? 4} />}
      <StillWorking />
    </div>
  );
}

function CardBones({ count }) {
  return (
    <div className="grid grid-cols-[repeat(auto-fill,minmax(8rem,1fr))] gap-4">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="space-y-2">
          <Bone className="aspect-[2/3] w-full rounded-sm" />
          <Bone className="h-3 w-4/5" />
          <Bone className="h-3 w-1/2" />
        </div>
      ))}
    </div>
  );
}

function RowBones({ count }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-white divide-y divide-zinc-200 dark:border-zinc-800 dark:bg-zinc-900 dark:divide-zinc-800">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="flex items-center gap-4 px-4 py-3">
          <Bone className="h-4 w-1/3" />
          <Bone className="h-4 w-1/6" />
          <Bone className="h-4 w-1/5 ml-auto" />
        </div>
      ))}
    </div>
  );
}

function FormBones({ count }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 space-y-4 dark:border-zinc-800 dark:bg-zinc-900">
      <Bone className="h-5 w-40" />
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="flex items-center gap-4">
          <Bone className="h-4 w-32" />
          <Bone className="h-9 flex-1" />
        </div>
      ))}
    </div>
  );
}

function TileBones({ count }) {
  return (
    <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="rounded-lg border border-zinc-200 bg-white p-4 space-y-3 dark:border-zinc-800 dark:bg-zinc-900">
          <Bone className="h-3 w-20" />
          <Bone className="h-7 w-16" />
        </div>
      ))}
    </div>
  );
}

// --- Empty, not set up, not allowed ---------------------------------------

function Picture({ children, tone = 'zinc' }) {
  const cls = tone === 'teal'
    ? 'bg-teal-50 text-teal-700 dark:bg-teal-950/60 dark:text-teal-300'
    : 'bg-zinc-100 text-zinc-500 dark:bg-zinc-800 dark:text-zinc-400';
  return (
    <span aria-hidden="true" className={`mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-full ${cls}`}>
      {children}
    </span>
  );
}

// The button that fills the page: a route (to), or a click (onClick).
function Action({ action, primary = true }) {
  if (!action) return null;
  const cls = primary
    ? 'inline-flex items-center justify-center min-h-9 px-4 rounded-md text-sm font-medium bg-teal-600 text-white hover:bg-teal-700 dark:bg-teal-600 dark:hover:bg-teal-500'
    : 'inline-flex items-center justify-center min-h-9 px-4 rounded-md text-sm font-medium border border-zinc-300 text-zinc-800 hover:bg-zinc-100 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800';
  if (action.to) return <Link to={action.to} className={cls}>{action.label}</Link>;
  return (
    <button type="button" onClick={action.onClick} className={cls}>
      {action.label}
    </button>
  );
}

// "No authors yet." + one line of what goes here + the button that fills it.
// "No matches" for a filter is the same card without a picture.
export function Empty({ title, children, action, icon = <InboxIcon />, compact = false }) {
  return (
    <div className={`rounded-lg border border-zinc-200 bg-white text-center dark:border-zinc-800 dark:bg-zinc-900 ${compact ? 'p-6' : 'p-8'}`}>
      {!compact && icon && <Picture>{icon}</Picture>}
      <p className="font-medium text-zinc-800 dark:text-zinc-200">{title}</p>
      {children && <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">{children}</p>}
      {action && <div className="mt-4"><Action action={action} /></div>}
    </div>
  );
}

// Grey info styling, never red: something isn't connected yet. The button
// goes straight to the settings card that fixes it.
export function NotSetUp({ title, children, to = '/settings', label = t('Set up'), compact = false }) {
  return (
    <div
      role="note"
      className={`rounded-lg border border-zinc-200 bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 ${compact ? 'p-3 flex flex-wrap items-center gap-x-3 gap-y-2' : 'p-6 text-center'}`}
    >
      {!compact && <Picture><PlugIcon /></Picture>}
      {compact && <span className="text-zinc-500 dark:text-zinc-400"><InfoIcon /></span>}
      <div className={compact ? 'flex-1 min-w-0' : ''}>
        <p className="text-sm font-medium text-zinc-800 dark:text-zinc-200">{title}</p>
        {children && <p className="mt-0.5 text-sm text-zinc-600 dark:text-zinc-400">{children}</p>}
      </div>
      <div className={compact ? '' : 'mt-4'}>
        <Action action={{ to, label }} primary={!compact} />
      </div>
    </div>
  );
}

// A page the person's role can't open (DESIGN-RULES A3.7, A8).
export function NotAllowed({ title = t('Only admins can open this page.'), children }) {
  return (
    <div role="alert" className="rounded-lg border border-zinc-200 bg-white p-8 text-center dark:border-zinc-800 dark:bg-zinc-900">
      <Picture><LockIcon /></Picture>
      <p className="font-medium text-zinc-800 dark:text-zinc-200">{title}</p>
      <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
        {children || t('Ask an admin if you need it.')}
      </p>
      <div className="mt-4"><Action action={{ to: '/', label: t('Go home') }} primary={false} /></div>
    </div>
  );
}

// --- Errors ----------------------------------------------------------------

// A card: what went wrong in a plain sentence, Try again, and Show details
// for the technical text. An error that means "connect X first" shows as
// the grey not-set-up card instead. compact is the one-line form for a
// card inside a page.
export function ErrorCard({ error, onRetry, title, setupTo, compact = false }) {
  // "Can't reach Bindarr": when the server answers again, Try again runs
  // by itself, so the page fills back in without a click.
  const offline = !!error && typeof error === 'object' && error.kind === 'offline';
  const retry = useRef(onRetry);
  useEffect(() => {
    retry.current = onRetry;
  });
  useEffect(() => {
    if (!offline) return undefined;
    return onConnectionChange((up) => {
      if (up) retry.current?.();
    });
  }, [offline]);
  if (!error) return null;
  if (isNotSetUp(error)) {
    return <NotSetUp title={errorText(error)} to={setupTo} compact={compact} />;
  }
  const details = errorDetails(error);
  return (
    <div
      role="alert"
      className={`rounded-lg border border-red-200 bg-red-50 text-red-900 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-100 ${compact ? 'p-3' : 'p-4'}`}
    >
      <div className="flex flex-wrap items-start gap-x-3 gap-y-2">
        <span className="mt-0.5 text-red-600 dark:text-red-400"><AlertIcon /></span>
        <div className="flex-1 min-w-[12rem]">
          {title && <p className="text-sm font-medium">{title}</p>}
          <p className={`text-sm ${title ? 'text-red-800 dark:text-red-200' : ''}`}>{errorText(error)}</p>
          {offline && <p className="mt-0.5 text-xs text-red-800 dark:text-red-300">{t('It tries again by itself when Bindarr answers.')}</p>}
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center min-h-9 px-3 rounded-md text-sm font-medium border border-red-300 bg-white text-red-800 hover:bg-red-100 dark:border-red-800 dark:bg-transparent dark:text-red-100 dark:hover:bg-red-900/40"
          >
            {t('Try again')}
          </button>
        )}
      </div>
      {details && (
        <details className="mt-2 pl-8 text-xs">
          <summary className="cursor-pointer select-none text-red-800 dark:text-red-300">{t('Show details')}</summary>
          <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-red-900 dark:text-red-200">{details}</pre>
        </details>
      )}
    </div>
  );
}

// --- Icons (Lucide, one import per icon) --------------------------------------

const ICON = { size: 20, 'aria-hidden': true };
export function InboxIcon() { return <Inbox {...ICON} />; }
export function PlugIcon() { return <Plug {...ICON} />; }
export function InfoIcon() { return <Info {...ICON} />; }
export function AlertIcon() { return <CircleAlert {...ICON} />; }
export function LockIcon() { return <Lock {...ICON} />; }
export function BookIcon() { return <Book {...ICON} />; }
export function SearchIcon() { return <Search {...ICON} />; }
export function CheckIcon() { return <Check {...ICON} />; }
export function XIcon({ size = 16 }) { return <X size={size} aria-hidden="true" />; }
