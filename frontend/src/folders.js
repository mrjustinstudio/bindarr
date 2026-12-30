import { useEffect, useState } from 'react';

import { getJSON } from './api.js';
import { N } from './i18n.js';

// Several library folders: shared by Settings > Library folders and the
// folder picker on books, authors and series.

// Marked with N(): show one with t(KIND_LABELS[kind]).
export const KIND_LABELS = {
  ebook: N('eBooks'),
  audiobook: N('Audiobooks'),
  comic: N('Comics'),
  manga: N('Manga'),
  magazine: N('Magazines'),
};

// The folder list, or null while it loads ([] when it can't be read).
export function useLibraryFolders() {
  const [folders, setFolders] = useState(null);
  useEffect(() => {
    let live = true;
    getJSON('/library-folders')
      .then((r) => { if (live) setFolders(r.folders); })
      .catch(() => { if (live) setFolders([]); });
    return () => { live = false; };
  }, []);
  return folders;
}
