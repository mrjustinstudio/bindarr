// Who is signed in (DESIGN-RULES A8). AuthGate in App.jsx fills this from
// /api/auth/status; pages read it with useMe() / useIsAdmin().
//
// Roles: "admin" can do everything; "user" browses read-only. With sign-in
// off everyone is an admin. The server checks every call too; hiding a
// button here is only so people never see one they can't use.
import { useSyncExternalStore } from 'react';

// Until /api/auth/status answers, `known` is false. The role defaults to
// admin so pages rendered on their own (tests) keep every control; App
// waits for `known` before anything that only admins may call.
let me = { known: false, method: 'none', role: 'admin', username: null, userId: null, language: null };
const listeners = new Set();

export function setMe(status) {
  me = {
    known: true,
    method: status?.method ?? 'none',
    role: status?.role ?? (status?.method === 'forms' ? 'user' : 'admin'),
    username: status?.username ?? null,
    userId: status?.user_id ?? null,
    // The language kept on the account (null: follow the browser).
    language: status?.language ?? null,
  };
  listeners.forEach((l) => l());
}

export function getMe() {
  return me;
}

function subscribe(l) {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function useMe() {
  return useSyncExternalStore(subscribe, getMe, getMe);
}

export function useIsAdmin() {
  return useMe().role === 'admin';
}
