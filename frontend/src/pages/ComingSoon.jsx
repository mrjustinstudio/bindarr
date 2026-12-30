import { t } from '../i18n.js';

export default function ComingSoon({ name }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-10 text-center dark:border-zinc-800 dark:bg-zinc-900/50">
      <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">{name}</h2>
      <p className="mt-2 text-sm text-zinc-500 dark:text-zinc-400">
        {t("Planned for a future release. The architecture supports it — the UI and pipeline aren't wired up yet.")}
      </p>
    </div>
  );
}
