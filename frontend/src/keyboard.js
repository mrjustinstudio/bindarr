import { useEffect, useRef } from 'react';

// Shared keyboard utilities. Three consumers today:
//   - ShortcutsModal: the `?` help dialog.
//   - LibraryToolbar: `/` to focus the filter input.
//   - MediaTab: `Ctrl/⌘ K` to focus the metadata-search input.
//
// All three share the same gate: a shortcut should NOT fire while
// the operator is typing into a text input, textarea, select, or
// contenteditable region — those keystrokes belong to the field.

const TYPING_TAGS = new Set(['INPUT', 'TEXTAREA', 'SELECT']);

export function isTypingTarget(el) {
  if (!el) return false;
  if (TYPING_TAGS.has(el.tagName)) return true;
  return Boolean(el.isContentEditable);
}

/**
 * Register a global keyboard shortcut.
 *
 * @param matcher  (event) => boolean — return true to fire.
 * @param handler  (event) => void — runs when matcher returns true.
 *
 * The matcher runs after the typing-target gate, so consumers don't
 * need to repeat that check. The handler ref is kept fresh across
 * renders without re-registering the listener.
 */
export function useKeyboardShortcut(matcher, handler) {
  const handlerRef = useRef(handler);
  useEffect(() => {
    handlerRef.current = handler;
  });

  useEffect(() => {
    function onKey(e) {
      if (isTypingTarget(e.target)) return;
      if (matcher(e)) {
        e.preventDefault();
        handlerRef.current(e);
      }
    }
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [matcher]);
}
