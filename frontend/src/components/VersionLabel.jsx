import { useEffect, useState } from 'react';
import { getJSON } from '../api.js';

// Bindarr's own version, as the server reports it from the installed
// package (never written into the UI). Fetched once per page load.
let cached = null;

export default function VersionLabel({ className = '' }) {
  const [version, setVersion] = useState(cached);
  useEffect(() => {
    if (cached) return undefined;
    let live = true;
    getJSON('/system/status')
      .then((s) => {
        cached = s?.version || null;
        if (live) setVersion(cached);
      })
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);
  if (!version) return null;
  return <p className={`text-[11px] text-zinc-500 dark:text-zinc-400 ${className}`}>Bindarr {version}</p>;
}
