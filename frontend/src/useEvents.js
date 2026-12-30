import { useEffect, useRef } from 'react';
import { withBase } from './api.js';

// Real-time event-stream hook. Connects to /api/ws/events; on each
// matching event, calls the supplied handler. Auto-reconnects with
// exponential backoff (capped) when the socket drops.
//
// Usage:
//   useEvents(['imported', 'grab_failed'], (e) => { reload(); });
//
// Or:
//   useEvents('*', (e) => { … });
//
// Pass enabled=false to stay off (no socket at all): the signed-out page
// opens none, since the server would only refuse it and the browser log
// the refusal as an error.
//
// Polling endpoints we replace with this stay in place as a fallback;
// the real-time path is best-effort. If the WebSocket is closed or
// unreachable, the page's existing setInterval refresh keeps working
// — operators don't notice. Real-time just makes the refresh feel
// instant when it's available.

const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 30_000;

export function useEvents(types, handler, enabled = true) {
  // Keep refs stable so the effect doesn't re-fire when the caller
  // passes a new arrow function each render.
  const handlerRef = useRef(handler);
  const typesRef = useRef(types);
  useEffect(() => { handlerRef.current = handler; }, [handler]);
  useEffect(() => { typesRef.current = types; }, [types]);

  useEffect(() => {
    if (!enabled) return undefined;
    let socket = null;
    let reconnectAt = null;
    let backoff = RECONNECT_BASE_MS;
    let cancelled = false;

    function connect() {
      if (cancelled) return;
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const url = `${proto}//${window.location.host}${withBase('/api/ws/events')}`;
      try {
        socket = new WebSocket(url);
      } catch {
        scheduleReconnect();
        return;
      }
      socket.onopen = () => {
        backoff = RECONNECT_BASE_MS;
      };
      socket.onmessage = (event) => {
        let data;
        try {
          data = JSON.parse(event.data);
        } catch {
          return;
        }
        if (data?.type === 'hello') return;
        const wanted = typesRef.current;
        if (wanted === '*' || (Array.isArray(wanted) && wanted.includes(data.type))) {
          handlerRef.current?.(data);
        }
      };
      socket.onclose = scheduleReconnect;
      socket.onerror = () => { /* let onclose handle the reconnect */ };
    }

    function scheduleReconnect() {
      if (cancelled) return;
      reconnectAt = setTimeout(() => {
        backoff = Math.min(backoff * 2, RECONNECT_MAX_MS);
        connect();
      }, backoff);
    }

    connect();

    return () => {
      cancelled = true;
      if (reconnectAt) clearTimeout(reconnectAt);
      if (socket) {
        socket.onclose = null; // suppress the auto-reconnect from the close
        socket.close();
      }
    };
  }, [enabled]);
}
