import { N, labels, t, tp } from './i18n.js';

// ISO 639-1 → display name. Anything not in this map (rare languages, the
// "unknown" sentinel, or a 3-letter fallback from open_library when we
// couldn't normalize) renders the raw code so the data stays honest.
// Reading a name gives it in the page's language (labels()).
export const LANGUAGE_NAMES = labels({
  en: N('English'), fr: N('French'), de: N('German'), es: N('Spanish'), it: N('Italian'),
  pt: N('Portuguese'), ru: N('Russian'), ja: N('Japanese'), zh: N('Chinese'), ko: N('Korean'),
  ar: N('Arabic'), hi: N('Hindi'), nl: N('Dutch'), sv: N('Swedish'), no: N('Norwegian'),
  da: N('Danish'), fi: N('Finnish'), pl: N('Polish'), tr: N('Turkish'), he: N('Hebrew'),
  th: N('Thai'), vi: N('Vietnamese'), id: N('Indonesian'), cs: N('Czech'), el: N('Greek'),
  la: N('Latin'),
});

// "just now", "5m ago", "3h ago", "2d ago", "4mo ago" for a Date or an ISO
// time; empty for none or a bad one.
export function timeAgo(when) {
  if (!when) return '';
  const ms = Date.now() - new Date(when).getTime();
  if (Number.isNaN(ms)) return '';
  const s = Math.floor(ms / 1000);
  if (s < 60) return t('just now');
  const m = Math.floor(s / 60);
  if (m < 60) return tp(m, '{n}m ago', '{n}m ago');
  const h = Math.floor(m / 60);
  if (h < 24) return tp(h, '{n}h ago', '{n}h ago');
  const d = Math.floor(h / 24);
  if (d < 30) return tp(d, '{n}d ago', '{n}d ago');
  const mo = Math.floor(d / 30);
  return tp(mo, '{n}mo ago', '{n}mo ago');
}

export function formatBytes(bytes) {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let n = bytes;
  let i = 0;
  while (n >= 1024 && i < units.length - 1) {
    n /= 1024;
    i++;
  }
  return `${n.toFixed(n < 10 && i > 0 ? 1 : 0)} ${units[i]}`;
}

// "14:05" today, "Tue 14:05" within a week, else the date: for "paused until".
export function formatUntil(iso, now = new Date()) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  if (d.toDateString() === now.toDateString()) return time;
  if (d - now < 6 * 24 * 3600 * 1000 && d > now) {
    return `${d.toLocaleDateString([], { weekday: 'short' })} ${time}`;
  }
  return `${d.toLocaleDateString()} ${time}`;
}

// The shared date (DESIGN-RULES A2.4): "Dec 29, 2026" in the person's
// language. Empty for a missing or unreadable date.
export function formatDate(when) {
  if (!when) return '';
  const d = when instanceof Date ? when : new Date(when);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}
