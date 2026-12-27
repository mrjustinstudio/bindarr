import { useEffect } from 'react';

const SUFFIX = 'Bindarr';

/**
 * Sets document.title to "<title> · Bindarr" while this component is
 * mounted. Pass a falsy value (null/undefined/empty string) to skip —
 * useful when the page has dynamic data and the title shouldn't flash
 * during the loading state. The previous title is restored on unmount.
 */
export function usePageTitle(title) {
  useEffect(() => {
    if (!title) return;
    const previous = document.title;
    document.title = `${title} · ${SUFFIX}`;
    return () => {
      document.title = previous;
    };
  }, [title]);
}
