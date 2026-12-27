import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { getJSON } from '../api.js';
import { LANGUAGE_NAMES, formatBytes } from '../format.js';
import { usePageTitle } from '../usePageTitle.js';

export default function Breakdowns() {
  usePageTitle('Breakdowns');
  const [stats, setStats] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    getJSON('/system/stats')
      .then(setStats)
      .catch((e) => setError(e.message));
  }, []);

  if (error) return <p className="text-sm text-red-600 dark:text-red-400">{error}</p>;
  if (!stats) return <p className="text-sm text-zinc-500 dark:text-zinc-400">Loading…</p>;

  const total = stats.library_size_bytes || 0;

  return (
    <div className="space-y-8 max-w-5xl">
      <div className="text-sm">
        <Link to="/dashboard" className="text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
          ← Dashboard
        </Link>
      </div>
      <div>
        <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-100">Library breakdowns</h1>
        <p className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">
          {formatBytes(total)} on disk across {(stats.totals?.books ?? 0).toLocaleString()} books.
          Each section slices the imported library along a different axis.
        </p>
      </div>

      <Section title="By format">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {Object.entries(stats.formats || {}).map(([kind, data]) => (
            <FormatBreakdownCard key={kind} kind={kind} data={data} />
          ))}
        </div>
      </Section>

      {stats.qualities?.length > 0 && (
        <Section title="By quality">
          <QualityTable rows={stats.qualities} total={total} />
        </Section>
      )}

      {stats.indexers?.length > 0 && (
        <Section title="By indexer">
          <IndexerTable rows={stats.indexers} total={total} />
        </Section>
      )}

      {stats.publishers?.length > 0 && (
        <Section title="By publisher">
          <PublisherTable rows={stats.publishers} total={total} />
        </Section>
      )}

      {stats.languages?.length > 0 && (
        <Section title="By language">
          <LanguageTable rows={stats.languages} total={total} />
        </Section>
      )}

      {stats.page_count_ranges?.some((r) => r.count > 0) && (
        <Section title="By page count">
          <PageCountTable rows={stats.page_count_ranges} total={total} />
        </Section>
      )}

      {stats.edition_size_ranges?.some((r) => r.count > 0) && (
        <Section title="By edition file size">
          <EditionSizeTable rows={stats.edition_size_ranges} total={total} />
        </Section>
      )}

      {stats.author_book_count_ranges?.some((r) => r.author_count > 0) && (
        <Section title="By author depth (books per author)">
          <AuthorDepthTable rows={stats.author_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.series_book_count_ranges?.some((r) => r.series_count > 0) && (
        <Section title="By series depth (books per series)">
          <SeriesDepthTable rows={stats.series_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.publisher_book_count_ranges?.some((r) => r.publisher_count > 0) && (
        <Section title="By publisher depth (books per publisher)">
          <PublisherDepthTable rows={stats.publisher_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.language_book_count_ranges?.some((r) => r.language_count > 0) && (
        <Section title="By language depth (books per language)">
          <LanguageDepthTable rows={stats.language_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.indexer_book_count_ranges?.some((r) => r.indexer_count > 0) && (
        <Section title="By indexer depth (books per indexer)">
          <IndexerDepthTable rows={stats.indexer_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.download_client_book_count_ranges?.some((r) => r.client_count > 0) && (
        <Section title="By download client depth (books per client)">
          <ClientDepthTable rows={stats.download_client_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.format_multiplicity_ranges?.some((r) => r.book_count > 0) && (
        <Section title="By format coverage (formats per book)">
          <FormatMultiplicityTable rows={stats.format_multiplicity_ranges} total={total} />
        </Section>
      )}

      {stats.top_authors?.rows?.length > 0 && (
        <Section title={`Top authors by size (of ${stats.top_authors.total_authors})`}>
          <TopAuthorsTable
            rows={stats.top_authors.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_series?.rows?.length > 0 && (
        <Section title={`Top series by size (of ${stats.top_series.total_series})`}>
          <TopSeriesTable
            rows={stats.top_series.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_publishers?.rows?.length > 0 && (
        <Section title={`Top publishers by size (of ${stats.top_publishers.total_publishers})`}>
          <TopPublishersTable
            rows={stats.top_publishers.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_languages?.rows?.length > 0 && (
        <Section title={`Top languages by size (of ${stats.top_languages.total_languages})`}>
          <TopLanguagesTable
            rows={stats.top_languages.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_indexers?.rows?.length > 0 && (
        <Section title={`Top indexers by size (of ${stats.top_indexers.total_indexers})`}>
          <TopIndexersTable
            rows={stats.top_indexers.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_download_clients?.rows?.length > 0 && (
        <Section title={`Top download clients by size (of ${stats.top_download_clients.total_clients})`}>
          <TopDownloadClientsTable
            rows={stats.top_download_clients.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_books?.rows?.length > 0 && (
        <Section title={`Largest books on disk (of ${stats.top_books.total_books})`}>
          <TopBooksTable
            rows={stats.top_books.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_editions?.rows?.length > 0 && (
        <Section title={`Largest editions on disk (of ${stats.top_editions.total_editions})`}>
          <TopEditionsTable
            rows={stats.top_editions.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_multi_format_authors?.rows?.length > 0 && (
        <Section title={`Top authors by format pairing (of ${stats.top_multi_format_authors.total_authors_with_multi_format} with ≥2 formats)`}>
          <TopMultiFormatAuthorsTable
            rows={stats.top_multi_format_authors.rows}
            total={total}
          />
        </Section>
      )}

      {stats.completeness?.some((r) => r.book_count > 0) && (
        <Section title="By acquisition completeness">
          <div className="grid grid-cols-2 gap-3">
            {stats.completeness.map((r) => (
              <CompletenessCard
                key={r.state}
                state={r.state}
                count={r.book_count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.publication_eras?.some((r) => r.count > 0) && (
        <Section title="By publication era">
          <PublicationEraTable rows={stats.publication_eras} total={total} />
        </Section>
      )}

      {stats.decades?.some((r) => r.count > 0) && (
        <Section title="By decade published">
          <DecadeTable rows={stats.decades} total={total} />
        </Section>
      )}

      {stats.decades_added?.some((r) => r.count > 0) && (
        <Section title="By decade added">
          <DecadeTable rows={stats.decades_added} total={total} />
        </Section>
      )}

      {stats.decade_published_vs_added?.some(
        (r) => r.published_count + r.added_count > 0,
      ) && (
        <Section title="Decade published vs decade added">
          <DecadeComparisonTable rows={stats.decade_published_vs_added} />
        </Section>
      )}

      {stats.time_of_day?.some((r) => r.count > 0) && (
        <Section title="By time of day (download)">
          <TimeOfDayTable rows={stats.time_of_day} total={total} />
        </Section>
      )}

      {stats.hours_of_day?.some((r) => r.count > 0) && (
        <Section title="By hour of day (download)">
          <HourOfDayTable rows={stats.hours_of_day} total={total} />
        </Section>
      )}

      {stats.minutes_of_hour?.some((r) => r.count > 0) && (
        <Section title="By minute of hour (download)">
          <MinuteOfHourTable rows={stats.minutes_of_hour} total={total} />
        </Section>
      )}

      {stats.seconds_of_minute?.some((r) => r.count > 0) && (
        <Section title="By second of minute (download)">
          <SecondOfMinuteTable rows={stats.seconds_of_minute} total={total} />
        </Section>
      )}

      {stats.day_of_week?.some((r) => r.count > 0) && (
        <Section title="By day of week (download)">
          <DayOfWeekTable rows={stats.day_of_week} total={total} />
        </Section>
      )}

      {stats.month_of_year?.some((r) => r.count > 0) && (
        <Section title="By month of year (download)">
          <MonthOfYearTable rows={stats.month_of_year} total={total} />
        </Section>
      )}

      {stats.weeks_of_year?.some((r) => r.count > 0) && (
        <Section title="By week of year (download)">
          <WeekOfYearTable rows={stats.weeks_of_year} total={total} />
        </Section>
      )}

      {stats.year_months?.some((r) => r.count > 0) && (
        <Section title="By month (timeline)">
          <YearMonthTable rows={stats.year_months} total={total} />
        </Section>
      )}

      {stats.years?.some((r) => r.count > 0) && (
        <Section title="By year (download)">
          <YearTable rows={stats.years} total={total} />
        </Section>
      )}

      {stats.quarters?.some((r) => r.count > 0) && (
        <Section title="By quarter (download)">
          <QuarterTable rows={stats.quarters} total={total} />
        </Section>
      )}

      {stats.halves?.some((r) => r.count > 0) && (
        <Section title="By half year (download)">
          <HalfTable rows={stats.halves} total={total} />
        </Section>
      )}

      {stats.year_weeks?.some((r) => r.count > 0) && (
        <Section title="By week (timeline)">
          <YearWeekTable rows={stats.year_weeks} total={total} />
        </Section>
      )}

      {stats.days?.some((r) => r.count > 0) && (
        <Section title="By day (timeline)">
          <DayTable rows={stats.days} total={total} />
        </Section>
      )}

      {stats.download_clients?.length > 0 && (
        <Section title="By download client">
          <ClientTable rows={stats.download_clients} total={total} />
        </Section>
      )}

      {stats.monitor_states?.some((r) => r.count > 0) && (
        <Section title="By monitor state">
          <div className="grid grid-cols-2 gap-3">
            {stats.monitor_states.map((r) => (
              <MonitorCard
                key={r.state}
                state={r.state}
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.author_monitor_states?.some((r) => r.count > 0) && (
        <Section title="By author monitor state">
          <div className="grid grid-cols-2 gap-3">
            {stats.author_monitor_states.map((r) => (
              <MonitorCard
                key={r.state}
                state={r.state}
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
                labelMonitored="Monitored author"
                labelUnmonitored="Unmonitored author"
              />
            ))}
          </div>
        </Section>
      )}

      {stats.series_monitor_states?.some((r) => r.count > 0) && (
        <Section title="By series monitor state">
          <div className="grid grid-cols-3 gap-3">
            {stats.series_monitor_states.map((r) => (
              <SeriesStateCard
                key={r.state}
                state={r.state}
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.isbn_states?.some((r) => r.count > 0) && (
        <Section title="By ISBN presence">
          <div className="grid grid-cols-2 gap-3">
            {stats.isbn_states.map((r) => (
              <PresenceCard
                key={r.state}
                isPresent={r.state === 'with_isbn'}
                presentLabel="Has ISBN"
                missingLabel="Missing ISBN"
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.cover_states?.some((r) => r.count > 0) && (
        <Section title="By cover presence">
          <div className="grid grid-cols-2 gap-3">
            {stats.cover_states.map((r) => (
              <PresenceCard
                key={r.state}
                isPresent={r.state === 'with_cover'}
                presentLabel="Has cover"
                missingLabel="Missing cover"
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.description_states?.some((r) => r.count > 0) && (
        <Section title="By description presence">
          <div className="grid grid-cols-2 gap-3">
            {stats.description_states.map((r) => (
              <PresenceCard
                key={r.state}
                isPresent={r.state === 'with_description'}
                presentLabel="Has description"
                missingLabel="Missing description"
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.statuses?.some((r) => r.count > 0) && (
        <Section title="By book status">
          <StatusTable rows={stats.statuses} total={total} />
        </Section>
      )}

      {stats.grab_statuses?.some((r) => r.count > 0) && (
        <Section title="By grab status">
          <GrabStatusTable rows={stats.grab_statuses} total={total} />
        </Section>
      )}

      {stats.time_periods?.some((r) => r.count > 0) && (
        <Section title="By download age">
          <TimePeriodTable rows={stats.time_periods} total={total} />
        </Section>
      )}

      {stats.quality_profiles?.some((p) => p.at_or_above.count + p.below.count > 0) && (
        <Section title="By quality profile (upgrade eligibility)">
          <QualityProfileTable rows={stats.quality_profiles} />
        </Section>
      )}
    </div>
  );
}

function Section({ title, children }) {
  return (
    <section>
      <h2 className="text-sm font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400 mb-3">
        {title}
      </h2>
      {children}
    </section>
  );
}

const FORMAT_LABEL_SHORT = {
  ebook: 'eBook',
  audiobook: 'Audiobook',
  comic: 'Comic',
  magazine: 'Magazine',
};

function FormatBreakdownCard({ kind, data }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
        {FORMAT_LABEL_SHORT[kind] || kind}s
      </div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums text-teal-700 dark:text-teal-400">
          {data.have}
        </span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400">
          have / {data.wanted} wanted
        </span>
      </div>
      {data.size_bytes > 0 && (
        <div className="mt-1 text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {formatBytes(data.size_bytes)} on disk
        </div>
      )}
    </div>
  );
}

function QualityTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Format', 'Quality', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: `${r.format}-${r.quality}-${i}`,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{FORMAT_LABEL_SHORT[r.format] || r.format}</span>,
          <span className="font-mono text-xs text-zinc-700 dark:text-zinc-300">{r.quality}</span>,
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function DayTable({ rows, total }) {
  // ISO YYYY-MM-DD is already operator-readable; leave as-is so the
  // tabular column lines up with the chronological sort.
  return (
    <BreakdownTable
      headers={['Day', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: r.day ?? `unknown-${i}`,
        cells: [
          r.day === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown day</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums font-mono text-xs">
              {r.day}
            </span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function YearWeekTable({ rows, total }) {
  // "2024-10" → "Week 10, 2024" — readable while preserving the stable
  // YYYY-WW key for React.
  const formatYW = (yw) => {
    if (!yw) return null;
    const [year, week] = yw.split('-');
    return `Week ${week}, ${year}`;
  };
  return (
    <BreakdownTable
      headers={['Week', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: r.year_week ?? `unknown-${i}`,
        cells: [
          r.year_week === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown week</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums">
              {formatYW(r.year_week)}
            </span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function HalfTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Half', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: r.half ?? `unknown-${i}`,
        cells: [
          r.half === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown half</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums">{r.half}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function QuarterTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Quarter', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: r.quarter ?? `unknown-${i}`,
        cells: [
          r.quarter === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown quarter</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums">{r.quarter}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function YearTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Year', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: r.year ?? `unknown-${i}`,
        cells: [
          r.year === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown year</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums">{r.year}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function YearMonthTable({ rows, total }) {
  const MONTH_NAMES_SHORT = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];
  // "2024-03" → "Mar 2024" — readable, but keep the chronological sort
  // intact (which the backend already provides). Unknown rows render
  // italicized at the end.
  const formatYM = (ym) => {
    if (!ym) return null;
    const [year, month] = ym.split('-');
    const monthIdx = parseInt(month, 10) - 1;
    return `${MONTH_NAMES_SHORT[monthIdx]} ${year}`;
  };
  return (
    <BreakdownTable
      headers={['Month', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: r.year_month ?? `unknown-${i}`,
        cells: [
          r.year_month === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown month</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums">
              {formatYM(r.year_month)}
            </span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function WeekOfYearTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Week', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: r.week ?? `unknown-${i}`,
        cells: [
          r.week === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown week</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums">
              Week {String(r.week).padStart(2, '0')}
            </span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function MonthOfYearTable({ rows, total }) {
  const MONTH_NAMES = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
  ];
  // Months with no content in this library are noise — hide them
  // client-side. Calendar order preserved across whichever months remain.
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Month', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.month ?? 'unknown',
        cells: [
          r.month === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown month</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{MONTH_NAMES[r.month - 1]}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function DayOfWeekTable({ rows, total }) {
  const DOW_LABELS = {
    mon: 'Monday',
    tue: 'Tuesday',
    wed: 'Wednesday',
    thu: 'Thursday',
    fri: 'Friday',
    sat: 'Saturday',
    sun: 'Sunday',
    unknown: 'Unknown day',
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Day', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.day,
        cells: [
          r.day === 'unknown' ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">{DOW_LABELS[r.day]}</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{DOW_LABELS[r.day]}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function SecondOfMinuteTable({ rows, total }) {
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Second', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.second ?? 'unknown',
        cells: [
          r.second === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown second</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums font-mono">
              :{String(r.second).padStart(2, '0')}
            </span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function MinuteOfHourTable({ rows, total }) {
  // 61 rows wide; collapse empties so the operator sees only minutes
  // that actually fired imports.
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Minute', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.minute ?? 'unknown',
        cells: [
          r.minute === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown minute</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums font-mono">
              :{String(r.minute).padStart(2, '0')}
            </span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function HourOfDayTable({ rows, total }) {
  // 25 rows wide; collapse the 24-hour empties so the operator sees only
  // hours that actually fired imports. Stable order from the backend
  // (clock order with unknown last) survives the filter.
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Hour', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.hour ?? 'unknown',
        cells: [
          r.hour === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown hour</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums font-mono">
              {String(r.hour).padStart(2, '0')}:00
            </span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function TimeOfDayTable({ rows, total }) {
  const TOD_LABELS = {
    night: 'Night (00–05)',
    morning: 'Morning (06–11)',
    afternoon: 'Afternoon (12–17)',
    evening: 'Evening (18–23)',
    unknown: 'Unknown time',
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Window', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.period,
        cells: [
          r.period === 'unknown' ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">{TOD_LABELS[r.period]}</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{TOD_LABELS[r.period]}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function DecadeComparisonTable({ rows }) {
  // Two timelines side-by-side. The empty-on-this-axis case renders a
  // dim em-dash so a glance shows "this decade has nothing on this side"
  // rather than "0 B" which reads as a real measurement.
  const renderSide = (count, sizeBytes) => {
    if (count === 0) {
      return <span className="text-zinc-300 dark:text-zinc-700">—</span>;
    }
    return (
      <span className="text-zinc-700 dark:text-zinc-300 tabular-nums">
        {formatBytes(sizeBytes)}
        <span className="ml-1.5 text-xs text-zinc-500 dark:text-zinc-400">({count})</span>
      </span>
    );
  };
  return (
    <BreakdownTable
      headers={['Decade', 'Published', 'Added']}
      rows={rows.map((r, i) => ({
        key: r.decade ?? `unknown-${i}`,
        cells: [
          r.decade === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown / no date</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{r.decade}s</span>
          ),
          renderSide(r.published_count, r.published_size_bytes),
          renderSide(r.added_count, r.added_size_bytes),
        ],
      }))}
    />
  );
}

function DecadeTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Decade', 'Books', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: r.decade ?? `unknown-${i}`,
        cells: [
          r.decade === null ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">Unknown date</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{r.decade}s</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function PublicationEraTable({ rows, total }) {
  const ERA_LABELS = {
    pre_1900: 'Before 1900',
    '1900_1949': '1900–1949',
    '1950_1979': '1950–1979',
    '1980_1999': '1980–1999',
    '2000_2009': '2000s',
    '2010_2019': '2010s',
    '2020_plus': '2020 onwards',
    unknown: 'Unknown date',
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Era', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.era,
        cells: [
          r.era === 'unknown' ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">{ERA_LABELS[r.era]}</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{ERA_LABELS[r.era]}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function CompletenessCard({ state, count, sizeBytes, total }) {
  // "Complete" is the goal state — accent it teal. "Partial" is the
  // actionable bucket (auto-grab still has work to do) — accent amber.
  const isComplete = state === 'complete';
  const pct = total > 0 ? (sizeBytes / total) * 100 : 0;
  const cls = isComplete
    ? 'border-teal-300 dark:border-teal-700/60 bg-teal-50/60 dark:bg-teal-950/30'
    : 'border-amber-300 dark:border-amber-700/60 bg-amber-50/60 dark:bg-amber-950/30';
  const labelCls = isComplete
    ? 'text-teal-700 dark:text-teal-300'
    : 'text-amber-700 dark:text-amber-400';
  return (
    <div className={`rounded-lg border p-4 ${cls}`}>
      <div className={`text-xs uppercase tracking-wide font-semibold ${labelCls}`}>
        {isComplete ? 'Complete (intent realized)' : 'Partial (formats still missing)'}
      </div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums text-zinc-900 dark:text-zinc-100">
          {formatBytes(sizeBytes)}
        </span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {count} book{count === 1 ? '' : 's'} · {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
        </span>
      </div>
    </div>
  );
}

function TopMultiFormatAuthorsTable({ rows, total }) {
  // Coverage = multi_format_books / total_books, displayed as a percentage
  // — surfaces "this author has 12 of their 15 books fully paired" at a
  // glance. Multi-format size column lets the operator weigh raw disk
  // share against pairing realization.
  return (
    <BreakdownTable
      headers={['Rank', 'Author', 'Multi-format', 'Total books', 'Coverage', 'Size (paired)', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.author_id === null;
        const pct = r.total_books > 0
          ? (r.multi_format_books / r.total_books) * 100
          : 0;
        return {
          key: r.author_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.name}</span>
            ) : (
              <Link
                to={`/authors/${r.author_id}`}
                className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
              >
                {r.name}
              </Link>
            ),
            <NumCell value={r.multi_format_books} />,
            <NumCell value={r.total_books} />,
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {r.total_books === 0 ? '—' : `${pct.toFixed(0)}%`}
            </span>,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function TopEditionsTable({ rows, total }) {
  // Edition rows surface the file properties (format + quality) since
  // those tell the operator what kind of file is huge — a 4 GB PDF
  // and a 4 GB audiobook have very different cleanup implications.
  const FORMAT_LABEL = { ebook: 'eBook', audiobook: 'Audiobook', comic: 'Comic', magazine: 'Magazine' };
  return (
    <BreakdownTable
      headers={['Rank', 'Title', 'Author', 'Format', 'Quality', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.edition_id === null;
        return {
          key: r.edition_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.book_title}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">{r.book_title}</span>
            ),
            isRollup || !r.author_id ? (
              <span className="text-zinc-400 dark:text-zinc-500">—</span>
            ) : (
              <Link
                to={`/authors/${r.author_id}`}
                className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
              >
                {r.author}
              </Link>
            ),
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500">—</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300 text-xs">
                {FORMAT_LABEL[r.format] || r.format || '—'}
              </span>
            ),
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500">—</span>
            ) : (
              <span className="font-mono text-xs text-zinc-700 dark:text-zinc-300">
                {r.quality || '—'}
              </span>
            ),
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function TopBooksTable({ rows, total }) {
  // No per-book detail page (the drawer lives on each format tab and
  // doesn't have its own URL), so we link the author name to navigate
  // into the author detail. Title is plain text. Multi-edition books
  // typically dominate this leaderboard so the edition_count column
  // earns its place beside the size.
  return (
    <BreakdownTable
      headers={['Rank', 'Title', 'Author', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.book_id === null;
        return {
          key: r.book_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.title}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">{r.title}</span>
            ),
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500">—</span>
            ) : (
              <Link
                to={`/authors/${r.author_id}`}
                className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
              >
                {r.author}
              </Link>
            ),
            <NumCell value={r.edition_count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function TopDownloadClientsTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Rank', 'Client', 'Books', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.client === null;
        return {
          key: r.client ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.name}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">{r.client}</span>
            ),
            <NumCell value={r.book_count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function TopIndexersTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Rank', 'Indexer', 'Books', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.source === null;
        return {
          key: r.source ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.name}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">{r.source}</span>
            ),
            <NumCell value={r.book_count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function TopLanguagesTable({ rows, total }) {
  // Reuses LANGUAGE_NAMES (already defined for the depth breakdown) so
  // codes display as friendly names with the raw code dimmed beside.
  return (
    <BreakdownTable
      headers={['Rank', 'Language', 'Books', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.language === null;
        const friendly = !isRollup ? LANGUAGE_NAMES[r.language] : null;
        return {
          key: r.language ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.name}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">
                {friendly || r.language}
                {friendly && (
                  <span className="ml-1.5 font-mono text-xs text-zinc-400 dark:text-zinc-500">
                    {r.language}
                  </span>
                )}
              </span>
            ),
            <NumCell value={r.book_count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function TopPublishersTable({ rows, total }) {
  // No detail page to link into — publishers are free-form strings.
  // Rollup row uses the explicit `name` field set by the backend
  // ("All other publishers (N)") since publisher itself is null
  // for that row.
  return (
    <BreakdownTable
      headers={['Rank', 'Publisher', 'Books', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.publisher === null;
        return {
          key: r.publisher ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.name}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">{r.publisher}</span>
            ),
            <NumCell value={r.book_count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function TopSeriesTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Rank', 'Series', 'Books', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.series_id === null;
        return {
          key: r.series_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.name}</span>
            ) : (
              <Link
                to={`/series/${r.series_id}`}
                className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
              >
                {r.name}
              </Link>
            ),
            <NumCell value={r.book_count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function TopAuthorsTable({ rows, total }) {
  // Top author rows link to /authors/{id}; the rollup row has author_id=null
  // and renders as a dimmed plain row to read as a sentinel.
  return (
    <BreakdownTable
      headers={['Rank', 'Author', 'Books', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const isRollup = r.author_id === null;
        return {
          key: r.author_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-400 dark:text-zinc-500 italic">{r.name}</span>
            ) : (
              <Link
                to={`/authors/${r.author_id}`}
                className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
              >
                {r.name}
              </Link>
            ),
            <NumCell value={r.book_count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function FormatMultiplicityTable({ rows, total }) {
  // 2+ formats is the marquee Bindarr pairing — accent the multi-format
  // rows teal so a glance shows how much of the library realized that
  // goal versus single-format adds.
  const visible = rows.filter((r) => r.book_count > 0);
  return (
    <BreakdownTable
      headers={['Coverage', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => {
        const isMulti = r.formats > 1;
        const label = `${r.formats} format${r.formats === 1 ? '' : 's'} per book`;
        return {
          key: r.formats,
          cells: [
            <span className={isMulti ? 'text-teal-700 dark:text-teal-300' : 'text-zinc-700 dark:text-zinc-300'}>
              {label}
            </span>,
            <NumCell value={r.book_count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function ClientDepthTable({ rows, total }) {
  const DEPTH_LABELS = {
    '1': 'Single book',
    '2_to_5': '2–5 books',
    '6_to_10': '6–10 books',
    '11_to_25': '11–25 books',
    '26_plus': '26+ books',
  };
  const visible = rows.filter((r) => r.client_count > 0);
  return (
    <BreakdownTable
      headers={['Depth', 'Clients', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{DEPTH_LABELS[r.range] || r.range}</span>,
          <NumCell value={r.client_count} />,
          <NumCell value={r.book_count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function IndexerDepthTable({ rows, total }) {
  const DEPTH_LABELS = {
    '1': 'Single book',
    '2_to_5': '2–5 books',
    '6_to_10': '6–10 books',
    '11_to_25': '11–25 books',
    '26_plus': '26+ books',
  };
  const visible = rows.filter((r) => r.indexer_count > 0);
  return (
    <BreakdownTable
      headers={['Depth', 'Indexers', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{DEPTH_LABELS[r.range] || r.range}</span>,
          <NumCell value={r.indexer_count} />,
          <NumCell value={r.book_count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function LanguageDepthTable({ rows, total }) {
  const DEPTH_LABELS = {
    '1': 'Single book',
    '2_to_5': '2–5 books',
    '6_to_10': '6–10 books',
    '11_to_25': '11–25 books',
    '26_plus': '26+ books',
  };
  const visible = rows.filter((r) => r.language_count > 0);
  return (
    <BreakdownTable
      headers={['Depth', 'Languages', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{DEPTH_LABELS[r.range] || r.range}</span>,
          <NumCell value={r.language_count} />,
          <NumCell value={r.book_count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function PublisherDepthTable({ rows, total }) {
  const DEPTH_LABELS = {
    '1': 'Single book',
    '2_to_5': '2–5 books',
    '6_to_10': '6–10 books',
    '11_to_25': '11–25 books',
    '26_plus': '26+ books',
  };
  const visible = rows.filter((r) => r.publisher_count > 0);
  return (
    <BreakdownTable
      headers={['Depth', 'Publishers', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{DEPTH_LABELS[r.range] || r.range}</span>,
          <NumCell value={r.publisher_count} />,
          <NumCell value={r.book_count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function SeriesDepthTable({ rows, total }) {
  const DEPTH_LABELS = {
    '1': 'Single book',
    '2_to_5': '2–5 books',
    '6_to_10': '6–10 books',
    '11_to_25': '11–25 books',
    '26_plus': '26+ books',
  };
  const visible = rows.filter((r) => r.series_count > 0);
  return (
    <BreakdownTable
      headers={['Depth', 'Series', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{DEPTH_LABELS[r.range] || r.range}</span>,
          <NumCell value={r.series_count} />,
          <NumCell value={r.book_count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function AuthorDepthTable({ rows, total }) {
  const DEPTH_LABELS = {
    '1': 'One-shot (1 book)',
    '2_to_5': '2–5 books',
    '6_to_10': '6–10 books',
    '11_to_25': '11–25 books',
    '26_plus': '26+ books',
  };
  const visible = rows.filter((r) => r.author_count > 0);
  return (
    <BreakdownTable
      headers={['Depth', 'Authors', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{DEPTH_LABELS[r.range] || r.range}</span>,
          <NumCell value={r.author_count} />,
          <NumCell value={r.book_count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function EditionSizeTable({ rows, total }) {
  const SIZE_LABELS = {
    tiny: 'Tiny (under 1 MiB)',
    small: 'Small (1–10 MiB)',
    medium: 'Medium (10–100 MiB)',
    large: 'Large (100 MiB – 1 GiB)',
    huge: 'Huge (1 GiB+)',
    unknown: 'Unknown size',
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Bucket', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          r.range === 'unknown' ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">{SIZE_LABELS[r.range]}</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{SIZE_LABELS[r.range]}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function PageCountTable({ rows, total }) {
  const PAGE_LABELS = {
    '0_to_100': 'Under 100 pages',
    '101_to_300': '101–300 pages',
    '301_to_500': '301–500 pages',
    '501_to_800': '501–800 pages',
    '801_plus': 'Over 800 pages',
    unknown: 'Unknown length',
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Length', 'Books', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          r.range === 'unknown' ? (
            <span className="text-zinc-400 dark:text-zinc-500 italic">{PAGE_LABELS[r.range]}</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{PAGE_LABELS[r.range]}</span>
          ),
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function LanguageTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Language', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => {
        const name = LANGUAGE_NAMES[r.language];
        const cell = r.language === 'unknown' ? (
          <span className="text-zinc-400 dark:text-zinc-500 italic">unknown</span>
        ) : (
          <span className="text-zinc-700 dark:text-zinc-300">
            {name || r.language}
            {name && (
              <span className="ml-1.5 font-mono text-xs text-zinc-400 dark:text-zinc-500">
                {r.language}
              </span>
            )}
          </span>
        );
        return {
          key: `${r.language}-${i}`,
          cells: [
            cell,
            <NumCell value={r.count} />,
            <NumCell value={formatBytes(r.size_bytes)} />,
            <ShareCell sizeBytes={r.size_bytes} total={total} />,
          ],
        };
      })}
    />
  );
}

function PublisherTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Publisher', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: `${r.publisher}-${i}`,
        cells: [
          <span className={r.publisher === 'unknown'
            ? 'text-zinc-400 dark:text-zinc-500 italic'
            : 'text-zinc-700 dark:text-zinc-300'}>
            {r.publisher}
          </span>,
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function IndexerTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Source', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: `${r.source}-${i}`,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{r.source}</span>,
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function ClientTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={['Client', 'Editions', 'Size', 'Share']}
      rows={rows.map((r, i) => ({
        key: `${r.client}-${i}`,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{r.client}</span>,
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function StatusTable({ rows, total }) {
  const STATUS_LABELS = {
    wanted: 'Wanted',
    downloading: 'Downloading',
    downloaded: 'Downloaded',
    missing: 'Missing',
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Status', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.status,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{STATUS_LABELS[r.status] || r.status}</span>,
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function GrabStatusTable({ rows, total }) {
  const STATUS_LABELS = {
    grabbed: 'Grabbed',
    importing: 'Importing',
    imported: 'Imported',
    failed: 'Failed',
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Grab status', 'Grabs', 'Size', 'Share']}
      rows={visible.map((r) => {
        const isImported = r.status === 'imported';
        return {
          key: r.status,
          cells: [
            <span className="text-zinc-700 dark:text-zinc-300">{STATUS_LABELS[r.status] || r.status}</span>,
            <NumCell value={r.count} />,
            <NumCell value={isImported ? formatBytes(r.size_bytes) : '—'} />,
            isImported ? <ShareCell sizeBytes={r.size_bytes} total={total} /> : <NumCell value="—" muted />,
          ],
        };
      })}
    />
  );
}

function TimePeriodTable({ rows, total }) {
  const PERIOD_LABELS = {
    last_7d: 'Last 7 days',
    '8_to_30d': '8–30 days ago',
    '31_to_90d': '31–90 days ago',
    '91_to_365d': '91–365 days ago',
    older: 'Older than 1 year',
    never: 'Unknown date',
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={['Window', 'Editions', 'Size', 'Share']}
      rows={visible.map((r) => ({
        key: r.period,
        cells: [
          <span className="text-zinc-700 dark:text-zinc-300">{PERIOD_LABELS[r.period] || r.period}</span>,
          <NumCell value={r.count} />,
          <NumCell value={formatBytes(r.size_bytes)} />,
          <ShareCell sizeBytes={r.size_bytes} total={total} />,
        ],
      }))}
    />
  );
}

function QualityProfileTable({ rows }) {
  const visible = rows.filter((p) => p.at_or_above.count + p.below.count > 0);
  return (
    <div className="overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
      <table className="min-w-full text-sm">
        <thead className="bg-zinc-50 text-xs uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
          <tr>
            <th className="px-4 py-2 text-left">Profile</th>
            <th className="px-4 py-2 text-left">Cutoff</th>
            <th className="px-4 py-2 text-right">At cutoff</th>
            <th className="px-4 py-2 text-right">Below cutoff</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-200 bg-white dark:divide-zinc-800 dark:bg-zinc-900">
          {visible.map((p) => (
            <tr key={p.format}>
              <td className="px-4 py-2 text-zinc-700 dark:text-zinc-300">
                {FORMAT_LABEL_SHORT[p.format] || p.format}
              </td>
              <td className="px-4 py-2 font-mono text-xs text-zinc-700 dark:text-zinc-300">
                {p.cutoff || <span className="text-zinc-400 dark:text-zinc-500 font-sans">none</span>}
              </td>
              <td className="px-4 py-2 text-right text-zinc-700 dark:text-zinc-300 tabular-nums">
                {formatBytes(p.at_or_above.size_bytes)}
                <span className="ml-1.5 text-xs text-zinc-500 dark:text-zinc-400">
                  ({p.at_or_above.count})
                </span>
              </td>
              <td className="px-4 py-2 text-right tabular-nums">
                {p.below.count > 0 ? (
                  <span className="text-amber-600 dark:text-amber-400">
                    {formatBytes(p.below.size_bytes)}
                    <span className="ml-1.5 text-xs opacity-75">
                      ({p.below.count})
                    </span>
                  </span>
                ) : (
                  <span className="text-zinc-400 dark:text-zinc-600">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function BreakdownTable({ headers, rows }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-zinc-200 dark:border-zinc-800">
      <table className="min-w-full text-sm">
        <thead className="bg-zinc-50 text-xs uppercase tracking-wider text-zinc-500 dark:bg-zinc-800/60 dark:text-zinc-400">
          <tr>
            {headers.map((h, i) => (
              <th key={i} className={`px-4 py-2 ${i === 0 ? 'text-left' : 'text-right'}`}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-200 bg-white dark:divide-zinc-800 dark:bg-zinc-900">
          {rows.map((row) => (
            <tr key={row.key}>
              {row.cells.map((cell, i) => (
                <td key={i} className={`px-4 py-2 ${i === 0 ? '' : 'text-right'}`}>{cell}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function NumCell({ value, muted }) {
  return (
    <span className={`tabular-nums ${muted ? 'text-zinc-500 dark:text-zinc-400' : 'text-zinc-700 dark:text-zinc-300'}`}>
      {value}
    </span>
  );
}

function ShareCell({ sizeBytes, total }) {
  const pct = total > 0 ? (sizeBytes / total) * 100 : 0;
  return (
    <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
      {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
    </span>
  );
}

function MonitorCard({ state, count, sizeBytes, total, labelMonitored, labelUnmonitored }) {
  const monitored = state === 'monitored';
  const pct = total > 0 ? (sizeBytes / total) * 100 : 0;
  const cls = monitored
    ? 'border-teal-300 dark:border-teal-700/60 bg-teal-50/60 dark:bg-teal-950/30'
    : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900';
  const labelCls = monitored ? 'text-teal-700 dark:text-teal-300' : 'text-zinc-500 dark:text-zinc-400';
  const label = monitored ? (labelMonitored || 'Monitored') : (labelUnmonitored || 'Unmonitored');
  return (
    <div className={`rounded-lg border p-4 ${cls}`}>
      <div className={`text-xs uppercase tracking-wide font-semibold ${labelCls}`}>
        {label}
      </div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums text-zinc-900 dark:text-zinc-100">
          {formatBytes(sizeBytes)}
        </span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {count} edition{count === 1 ? '' : 's'} · {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
        </span>
      </div>
    </div>
  );
}

function SeriesStateCard({ state, count, sizeBytes, total }) {
  const LABELS = {
    monitored: 'Monitored series',
    unmonitored: 'Unmonitored series',
    no_series: 'No series',
  };
  const pct = total > 0 ? (sizeBytes / total) * 100 : 0;
  const accent = state === 'monitored';
  const cls = accent
    ? 'border-teal-300 dark:border-teal-700/60 bg-teal-50/60 dark:bg-teal-950/30'
    : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900';
  const labelCls = accent ? 'text-teal-700 dark:text-teal-300' : 'text-zinc-500 dark:text-zinc-400';
  return (
    <div className={`rounded-lg border p-4 ${cls}`}>
      <div className={`text-xs uppercase tracking-wide font-semibold ${labelCls}`}>
        {LABELS[state] || state}
      </div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums text-zinc-900 dark:text-zinc-100">
          {formatBytes(sizeBytes)}
        </span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {count} edition{count === 1 ? '' : 's'} · {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
        </span>
      </div>
    </div>
  );
}

function PresenceCard({ isPresent, presentLabel, missingLabel, count, sizeBytes, total }) {
  const pct = total > 0 ? (sizeBytes / total) * 100 : 0;
  const cls = isPresent
    ? 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-zinc-900'
    : 'border-amber-300 dark:border-amber-700/60 bg-amber-50/60 dark:bg-amber-950/30';
  const labelCls = isPresent ? 'text-zinc-500 dark:text-zinc-400' : 'text-amber-700 dark:text-amber-400';
  return (
    <div className={`rounded-lg border p-4 ${cls}`}>
      <div className={`text-xs uppercase tracking-wide font-semibold ${labelCls}`}>
        {isPresent ? presentLabel : missingLabel}
      </div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums text-zinc-900 dark:text-zinc-100">
          {formatBytes(sizeBytes)}
        </span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {count} edition{count === 1 ? '' : 's'} · {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
        </span>
      </div>
    </div>
  );
}
