import { SLOW_WORDS, searchingFor, useSlow } from '../searching.js';

// What every search shows while it runs, the same way in all our apps: a
// spinner and "Searching…", pulsing placeholders shaped like the results,
// and a line after 8 seconds. With reduced motion on, nothing moves but the
// words stay.

export function Spinner({ className = 'size-3.5' }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden="true" className={`${className} shrink-0 motion-safe:animate-spin`}>
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeWidth="3" className="opacity-25" />
      <path d="M21 12a9 9 0 0 0-9-9" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
}

// A spinner beside the words, for inside a button or next to a search box.
export function Working({ children = 'Searching…' }) {
  return (
    <span className="inline-flex items-center justify-center gap-1.5">
      <Spinner />
      {children}
    </span>
  );
}

const Bar = ({ className }) => <div className={`rounded-sm bg-zinc-200 dark:bg-zinc-700/80 ${className}`} />;

// Grey lines shaped like a search dropdown's books (`cover`) or a list of
// releases.
export function GreyRows({ count = 4, cover = false }) {
  return (
    <div aria-hidden="true" data-testid="searching" className="motion-safe:animate-pulse">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="flex items-center gap-3 px-3 py-2">
          {cover && <Bar className="h-14 w-10 shrink-0" />}
          <div className="min-w-0 flex-1 space-y-2">
            <Bar className={`h-4 ${i % 2 ? 'w-3/5' : 'w-4/5'}`} />
            <Bar className="h-3 w-2/5" />
          </div>
          {!cover && <Bar className="h-6 w-16 shrink-0" />}
        </div>
      ))}
    </div>
  );
}

// The 8-second line. `searching` names the search (what was asked for); null
// when none runs. The box is there from the start, so screen readers notice
// when the words arrive.
export function SlowLine({ searching, className = '' }) {
  const slow = useSlow(searching);
  return (
    <div aria-live="polite">
      {searching && slow && <p className={`text-sm text-zinc-600 dark:text-zinc-300 ${className}`}>{SLOW_WORDS}</p>}
    </div>
  );
}

// On top of a search dropdown: which search is running, then the 8-second
// line. `words` are the ones searched for; null when none runs.
export function SearchingFor({ words }) {
  return (
    <>
      {words && <p className="px-3 pt-3 text-sm wrap-anywhere text-zinc-600 dark:text-zinc-300">{searchingFor(words)}</p>}
      <SlowLine searching={words} className="px-3 pt-1" />
    </>
  );
}

// The releases section of a book while the indexers are asked.
export function SearchingReleases({ searching }) {
  return (
    <div className={searching ? 'space-y-2' : ''}>
      <div aria-live="polite" className="text-sm text-zinc-500 dark:text-zinc-400">
        {searching && <Working>Searching indexers…</Working>}
      </div>
      <SlowLine searching={searching} />
      {searching && (
        <div className="rounded-md border border-zinc-200 dark:border-zinc-800"><GreyRows count={5} /></div>
      )}
    </div>
  );
}
