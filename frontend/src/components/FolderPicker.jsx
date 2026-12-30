import { useLibraryFolders } from '../folders.js';
import { t } from '../i18n.js';

// Where this book, author or series puts its new files. Hidden while there's
// only one library folder (nothing to choose). "Default" leaves it to the
// next level up: the series, the author, then the folder for its kind.
// Changing it never moves files that are already there.
export default function FolderPicker({ value, onChange, label = t('Library folder'), disabled = false }) {
  const folders = useLibraryFolders();
  if (!folders || folders.length < 2) return null;
  const writable = folders.filter((f) => !f.read_only || f.id === value);
  return (
    <label className="flex flex-wrap items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
      <span>{label}</span>
      <select
        value={value ?? ''}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}
        className="rounded-md border border-zinc-300 bg-white px-2 py-1 text-sm dark:border-zinc-700 dark:bg-zinc-950"
      >
        <option value="">{t('Default')}</option>
        {writable.map((f) => (
          <option key={f.id} value={f.id}>{f.name}</option>
        ))}
      </select>
      <span className="text-xs text-zinc-500 dark:text-zinc-400">{t('For new files; nothing already there moves.')}</span>
    </label>
  );
}
