import React from 'react';
import ReactDOM from 'react-dom/client';
import { RouterProvider } from 'react-router/dom';

import { URL_BASE, coverFallback } from './api.js';
import { setLanguage, startingLanguage, useLanguage } from './i18n.js';
import { router } from './router.jsx';
import './index.css';

// The pages draw again in a new language when it changes (My account, the
// user menu): keyed on the language, so every t() reads the new words.
function Root() {
  const language = useLanguage();
  return <RouterProvider key={language} router={router} />;
}

// Opened outside the URL base (http://nas:8000/settings after a base was
// set): move under it. Done here, not by the server, so a proxy that strips
// the prefix can't make a redirect loop.
const path = window.location.pathname;
if (URL_BASE && path !== URL_BASE && !path.startsWith(`${URL_BASE}/`)) {
  window.location.replace(URL_BASE + path + window.location.search + window.location.hash);
} else {
  // The last language used on this device, else the browser's; the account's
  // own choice replaces it once /auth/status says who is signed in.
  coverFallback();
  setLanguage(startingLanguage(), { remember: false }).finally(() => {
    ReactDOM.createRoot(document.getElementById('root')).render(
      <React.StrictMode>
        <Root />
      </React.StrictMode>,
    );
  });
}
