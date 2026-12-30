// Books brought over from Readarr wait (search_hold) until Settings > Moving
// over > Start searching for them. A search of many books leaves them out and
// says how many; one book searched by hand still runs.
import { tp } from './i18n.js';

export function heldNote(result) {
  const n = result?.held || 0;
  if (!n) return '';
  return ` ${tp(n,
    '{n} brought-over book waits for Start searching (Settings → Moving over).',
    '{n} brought-over books wait for Start searching (Settings → Moving over).')}`;
}
