// ISO 639-1 → display name. Anything not in this map (rare languages, the
// "unknown" sentinel, or a 3-letter fallback from open_library when we
// couldn't normalize) renders the raw code so the data stays honest.
export const LANGUAGE_NAMES = {
  en: 'English', fr: 'French', de: 'German', es: 'Spanish', it: 'Italian',
  pt: 'Portuguese', ru: 'Russian', ja: 'Japanese', zh: 'Chinese', ko: 'Korean',
  ar: 'Arabic', hi: 'Hindi', nl: 'Dutch', sv: 'Swedish', no: 'Norwegian',
  da: 'Danish', fi: 'Finnish', pl: 'Polish', tr: 'Turkish', he: 'Hebrew',
  th: 'Thai', vi: 'Vietnamese', id: 'Indonesian', cs: 'Czech', el: 'Greek',
  la: 'Latin',
};

// "just now", "5m ago", "3h ago", "2d ago", "4mo ago" for a Date or an ISO
// time; empty for none or a bad one.
export function timeAgo(when) {
  if (!when) return '';
  const ms = Date.now() - new Date(when).getTime();
  if (Number.isNaN(ms)) return '';
  const s = Math.floor(ms / 1000);
  if (s < 60) return 'just now';
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m ago`;
  const h = Math.floor(m / 60);
  if (h < 24) return `${h}h ago`;
  const d = Math.floor(h / 24);
  if (d < 30) return `${d}d ago`;
  return `${Math.floor(d / 30)}mo ago`;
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
