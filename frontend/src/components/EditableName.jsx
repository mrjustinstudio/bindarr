import { useEffect, useState } from 'react';

/**
 * Click pencil → swap heading for input; Save commits via the caller's
 * onSave (async); Cancel / ESC restores. Inline error surfaces a
 * validation failure without blowing up the page.
 *
 * Used on AuthorDetail and SeriesDetail to rename the row, since both
 * PATCH endpoints accept name updates but had no UI surface.
 */
export default function EditableName({ value, onSave }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState(null);

  useEffect(() => {
    setDraft(value);
    setEditing(false);
    setSaveError(null);
  }, [value]);

  async function commit() {
    const next = draft.trim();
    if (!next || next === value) {
      setEditing(false);
      setDraft(value);
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      await onSave(next);
      setEditing(false);
    } catch (e) {
      setSaveError(e.message);
    } finally {
      setSaving(false);
    }
  }

  if (!editing) {
    return (
      <div className="flex items-center gap-2 group">
        <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-100">
          {value}
        </h1>
        <button
          onClick={() => setEditing(true)}
          title="Rename"
          className="p-1 rounded-sm text-zinc-400 hover:text-zinc-700 dark:hover:text-zinc-200 opacity-0 group-hover:opacity-100 transition"
        >
          <PencilIcon />
        </button>
      </div>
    );
  }

  return (
    <div>
      <div className="flex items-center gap-2 flex-wrap">
        <input
          autoFocus
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commit();
            if (e.key === 'Escape') { setEditing(false); setDraft(value); setSaveError(null); }
          }}
          className="text-2xl font-semibold px-2 py-0.5 rounded-md bg-white border border-teal-500 text-zinc-900 focus:outline-hidden focus:ring-1 focus:ring-teal-500 dark:bg-zinc-950 dark:text-zinc-100"
        />
        <button
          onClick={commit}
          disabled={saving || !draft.trim() || draft.trim() === value}
          className="text-xs px-2 py-1 rounded-sm bg-teal-600 text-white hover:bg-teal-700 disabled:opacity-40 dark:bg-teal-500 dark:hover:bg-teal-400 dark:text-zinc-950"
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
        <button
          onClick={() => { setEditing(false); setDraft(value); setSaveError(null); }}
          disabled={saving}
          className="text-xs px-2 py-1 rounded-sm border border-zinc-300 text-zinc-700 hover:bg-zinc-50 dark:border-zinc-700 dark:text-zinc-200 dark:hover:bg-zinc-800"
        >
          Cancel
        </button>
      </div>
      {saveError && (
        <p className="mt-1 text-xs text-red-600 dark:text-red-400">{saveError}</p>
      )}
    </div>
  );
}

function PencilIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4z" />
    </svg>
  );
}
