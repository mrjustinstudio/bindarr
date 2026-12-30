import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router';
import { getJSON } from '../api.js';
import { LANGUAGE_NAMES, formatBytes } from '../format.js';
import { usePageTitle } from '../usePageTitle.js';
import { Bone, Empty, ErrorCard, Loading } from '../components/states.jsx';
import { N, labels, t, tp } from '../i18n.js';

function Header({ children }) {
  return (
    <>
      <div className="text-sm">
        <Link to="/dashboard" className="text-zinc-500 hover:text-teal-700 dark:text-zinc-400 dark:hover:text-teal-300">
          {t('← Dashboard')}
        </Link>
      </div>
      <div>
        <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-100">{t('Library breakdowns')}</h1>
        <div className="mt-1 text-sm text-zinc-500 dark:text-zinc-400">{children}</div>
      </div>
    </>
  );
}

export default function Breakdowns() {
  usePageTitle(t('Breakdowns'));
  const [stats, setStats] = useState(null);
  const [loadError, setLoadError] = useState(null);

  const load = useCallback(() => {
    getJSON('/system/stats')
      .then((s) => {
        setStats(s);
        setLoadError(null);
      })
      .catch(setLoadError);
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  if (loadError) {
    return (
      <div className="space-y-8 max-w-5xl">
        <Header>{t('Your library sliced by format, quality, indexer and more.')}</Header>
        <ErrorCard
          error={loadError}
          onRetry={() => { setLoadError(null); load(); }}
          title={t('Couldn’t load the breakdowns.')}
        />
      </div>
    );
  }
  if (!stats) {
    return (
      <div className="space-y-8 max-w-5xl">
        <Header><Bone className="h-4 w-72 max-w-full" /></Header>
        <Section title={t('By format')}><Loading shape="tiles" label={t('Loading breakdowns')} /></Section>
        <Section title={t('By quality')}><Loading shape="rows" count={4} label={t('Loading breakdowns')} /></Section>
      </div>
    );
  }

  const total = stats.library_size_bytes || 0;

  if (!stats.totals?.books) {
    return (
      <div className="space-y-8 max-w-5xl">
        <Header>{t('Your library sliced by format, quality, indexer and more.')}</Header>
        <Empty title={t('Nothing to break down yet.')} action={{ to: '/ebooks', label: t('Add a book') }}>
          {t('Breakdowns fill in once your library has books in it.')}
        </Empty>
      </div>
    );
  }

  return (
    <div className="space-y-8 max-w-5xl">
      <Header>
        {tp(stats.totals?.books ?? 0, '{size} on disk across {n} book. Each section slices the imported library along a different axis.', '{size} on disk across {n} books. Each section slices the imported library along a different axis.', { size: formatBytes(total) })}
      </Header>

      <Section title={t('By format')}>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          {Object.entries(stats.formats || {}).map(([kind, data]) => (
            <FormatBreakdownCard key={kind} kind={kind} data={data} />
          ))}
        </div>
      </Section>

      {stats.qualities?.length > 0 && (
        <Section title={t('By quality')}>
          <QualityTable rows={stats.qualities} total={total} />
        </Section>
      )}

      {stats.indexers?.length > 0 && (
        <Section title={t('By indexer')}>
          <IndexerTable rows={stats.indexers} total={total} />
        </Section>
      )}

      {stats.publishers?.length > 0 && (
        <Section title={t('By publisher')}>
          <PublisherTable rows={stats.publishers} total={total} />
        </Section>
      )}

      {stats.languages?.length > 0 && (
        <Section title={t('By language')}>
          <LanguageTable rows={stats.languages} total={total} />
        </Section>
      )}

      {stats.page_count_ranges?.some((r) => r.count > 0) && (
        <Section title={t('By page count')}>
          <PageCountTable rows={stats.page_count_ranges} total={total} />
        </Section>
      )}

      {stats.edition_size_ranges?.some((r) => r.count > 0) && (
        <Section title={t('By edition file size')}>
          <EditionSizeTable rows={stats.edition_size_ranges} total={total} />
        </Section>
      )}

      {stats.author_book_count_ranges?.some((r) => r.author_count > 0) && (
        <Section title={t('By author depth (books per author)')}>
          <AuthorDepthTable rows={stats.author_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.series_book_count_ranges?.some((r) => r.series_count > 0) && (
        <Section title={t('By series depth (books per series)')}>
          <SeriesDepthTable rows={stats.series_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.publisher_book_count_ranges?.some((r) => r.publisher_count > 0) && (
        <Section title={t('By publisher depth (books per publisher)')}>
          <PublisherDepthTable rows={stats.publisher_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.language_book_count_ranges?.some((r) => r.language_count > 0) && (
        <Section title={t('By language depth (books per language)')}>
          <LanguageDepthTable rows={stats.language_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.indexer_book_count_ranges?.some((r) => r.indexer_count > 0) && (
        <Section title={t('By indexer depth (books per indexer)')}>
          <IndexerDepthTable rows={stats.indexer_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.download_client_book_count_ranges?.some((r) => r.client_count > 0) && (
        <Section title={t('By download client depth (books per client)')}>
          <ClientDepthTable rows={stats.download_client_book_count_ranges} total={total} />
        </Section>
      )}

      {stats.format_multiplicity_ranges?.some((r) => r.book_count > 0) && (
        <Section title={t('By format coverage (formats per book)')}>
          <FormatMultiplicityTable rows={stats.format_multiplicity_ranges} total={total} />
        </Section>
      )}

      {stats.top_authors?.rows?.length > 0 && (
        <Section title={t('Top authors by size (of {total})', { total: stats.top_authors.total_authors })}>
          <TopAuthorsTable
            rows={stats.top_authors.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_series?.rows?.length > 0 && (
        <Section title={t('Top series by size (of {total})', { total: stats.top_series.total_series })}>
          <TopSeriesTable
            rows={stats.top_series.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_publishers?.rows?.length > 0 && (
        <Section title={t('Top publishers by size (of {total})', { total: stats.top_publishers.total_publishers })}>
          <TopPublishersTable
            rows={stats.top_publishers.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_languages?.rows?.length > 0 && (
        <Section title={t('Top languages by size (of {total})', { total: stats.top_languages.total_languages })}>
          <TopLanguagesTable
            rows={stats.top_languages.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_indexers?.rows?.length > 0 && (
        <Section title={t('Top indexers by size (of {total})', { total: stats.top_indexers.total_indexers })}>
          <TopIndexersTable
            rows={stats.top_indexers.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_download_clients?.rows?.length > 0 && (
        <Section title={t('Top download clients by size (of {total})', { total: stats.top_download_clients.total_clients })}>
          <TopDownloadClientsTable
            rows={stats.top_download_clients.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_books?.rows?.length > 0 && (
        <Section title={t('Largest books on disk (of {total})', { total: stats.top_books.total_books })}>
          <TopBooksTable
            rows={stats.top_books.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_editions?.rows?.length > 0 && (
        <Section title={t('Largest editions on disk (of {total})', { total: stats.top_editions.total_editions })}>
          <TopEditionsTable
            rows={stats.top_editions.rows}
            total={total}
          />
        </Section>
      )}

      {stats.top_multi_format_authors?.rows?.length > 0 && (
        <Section title={t('Top authors by format pairing (of {total} with ≥2 formats)', { total: stats.top_multi_format_authors.total_authors_with_multi_format })}>
          <TopMultiFormatAuthorsTable
            rows={stats.top_multi_format_authors.rows}
            total={total}
          />
        </Section>
      )}

      {stats.completeness?.some((r) => r.book_count > 0) && (
        <Section title={t('By acquisition completeness')}>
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
        <Section title={t('By publication era')}>
          <PublicationEraTable rows={stats.publication_eras} total={total} />
        </Section>
      )}

      {stats.decades?.some((r) => r.count > 0) && (
        <Section title={t('By decade published')}>
          <DecadeTable rows={stats.decades} total={total} />
        </Section>
      )}

      {stats.decades_added?.some((r) => r.count > 0) && (
        <Section title={t('By decade added')}>
          <DecadeTable rows={stats.decades_added} total={total} />
        </Section>
      )}

      {stats.decade_published_vs_added?.some(
        (r) => r.published_count + r.added_count > 0,
      ) && (
        <Section title={t('Decade published vs decade added')}>
          <DecadeComparisonTable rows={stats.decade_published_vs_added} />
        </Section>
      )}

      {stats.time_of_day?.some((r) => r.count > 0) && (
        <Section title={t('By time of day (download)')}>
          <TimeOfDayTable rows={stats.time_of_day} total={total} />
        </Section>
      )}

      {stats.hours_of_day?.some((r) => r.count > 0) && (
        <Section title={t('By hour of day (download)')}>
          <HourOfDayTable rows={stats.hours_of_day} total={total} />
        </Section>
      )}

      {stats.minutes_of_hour?.some((r) => r.count > 0) && (
        <Section title={t('By minute of hour (download)')}>
          <MinuteOfHourTable rows={stats.minutes_of_hour} total={total} />
        </Section>
      )}

      {stats.seconds_of_minute?.some((r) => r.count > 0) && (
        <Section title={t('By second of minute (download)')}>
          <SecondOfMinuteTable rows={stats.seconds_of_minute} total={total} />
        </Section>
      )}

      {stats.day_of_week?.some((r) => r.count > 0) && (
        <Section title={t('By day of week (download)')}>
          <DayOfWeekTable rows={stats.day_of_week} total={total} />
        </Section>
      )}

      {stats.month_of_year?.some((r) => r.count > 0) && (
        <Section title={t('By month of year (download)')}>
          <MonthOfYearTable rows={stats.month_of_year} total={total} />
        </Section>
      )}

      {stats.weeks_of_year?.some((r) => r.count > 0) && (
        <Section title={t('By week of year (download)')}>
          <WeekOfYearTable rows={stats.weeks_of_year} total={total} />
        </Section>
      )}

      {stats.year_months?.some((r) => r.count > 0) && (
        <Section title={t('By month (timeline)')}>
          <YearMonthTable rows={stats.year_months} total={total} />
        </Section>
      )}

      {stats.years?.some((r) => r.count > 0) && (
        <Section title={t('By year (download)')}>
          <YearTable rows={stats.years} total={total} />
        </Section>
      )}

      {stats.quarters?.some((r) => r.count > 0) && (
        <Section title={t('By quarter (download)')}>
          <QuarterTable rows={stats.quarters} total={total} />
        </Section>
      )}

      {stats.halves?.some((r) => r.count > 0) && (
        <Section title={t('By half year (download)')}>
          <HalfTable rows={stats.halves} total={total} />
        </Section>
      )}

      {stats.year_weeks?.some((r) => r.count > 0) && (
        <Section title={t('By week (timeline)')}>
          <YearWeekTable rows={stats.year_weeks} total={total} />
        </Section>
      )}

      {stats.days?.some((r) => r.count > 0) && (
        <Section title={t('By day (timeline)')}>
          <DayTable rows={stats.days} total={total} />
        </Section>
      )}

      {stats.download_clients?.length > 0 && (
        <Section title={t('By download client')}>
          <ClientTable rows={stats.download_clients} total={total} />
        </Section>
      )}

      {stats.monitor_states?.some((r) => r.count > 0) && (
        <Section title={t('By monitor state')}>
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
        <Section title={t('By author monitor state')}>
          <div className="grid grid-cols-2 gap-3">
            {stats.author_monitor_states.map((r) => (
              <MonitorCard
                key={r.state}
                state={r.state}
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
                labelMonitored={t('Monitored author')}
                labelUnmonitored={t('Unmonitored author')}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.series_monitor_states?.some((r) => r.count > 0) && (
        <Section title={t('By series monitor state')}>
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
        <Section title={t('By ISBN presence')}>
          <div className="grid grid-cols-2 gap-3">
            {stats.isbn_states.map((r) => (
              <PresenceCard
                key={r.state}
                isPresent={r.state === 'with_isbn'}
                presentLabel={t('Has ISBN')}
                missingLabel={t('Missing ISBN')}
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.cover_states?.some((r) => r.count > 0) && (
        <Section title={t('By cover presence')}>
          <div className="grid grid-cols-2 gap-3">
            {stats.cover_states.map((r) => (
              <PresenceCard
                key={r.state}
                isPresent={r.state === 'with_cover'}
                presentLabel={t('Has cover')}
                missingLabel={t('Missing cover')}
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.description_states?.some((r) => r.count > 0) && (
        <Section title={t('By description presence')}>
          <div className="grid grid-cols-2 gap-3">
            {stats.description_states.map((r) => (
              <PresenceCard
                key={r.state}
                isPresent={r.state === 'with_description'}
                presentLabel={t('Has description')}
                missingLabel={t('Missing description')}
                count={r.count}
                sizeBytes={r.size_bytes}
                total={total}
              />
            ))}
          </div>
        </Section>
      )}

      {stats.statuses?.some((r) => r.count > 0) && (
        <Section title={t('By book status')}>
          <StatusTable rows={stats.statuses} total={total} />
        </Section>
      )}

      {stats.grab_statuses?.some((r) => r.count > 0) && (
        <Section title={t('By grab status')}>
          <GrabStatusTable rows={stats.grab_statuses} total={total} />
        </Section>
      )}

      {stats.time_periods?.some((r) => r.count > 0) && (
        <Section title={t('By download age')}>
          <TimePeriodTable rows={stats.time_periods} total={total} />
        </Section>
      )}

      {stats.quality_profiles?.some((p) => p.at_or_above.count + p.below.count > 0) && (
        <Section title={t('By quality profile (upgrade eligibility)')}>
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

const FORMAT_LABEL_SHORT = labels({
  ebook: N('eBook'),
  audiobook: N('Audiobook'),
  comic: N('Comic'),
  magazine: N('Magazine'),
});

// The section heading for each format, in the plural.
const FORMAT_LABEL_PLURAL = labels({
  ebook: N('eBooks'),
  audiobook: N('Audiobooks'),
  comic: N('Comics'),
  magazine: N('Magazines'),
});

function FormatBreakdownCard({ kind, data }) {
  return (
    <div className="rounded-lg border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900">
      <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
        {FORMAT_LABEL_PLURAL[kind] || `${kind}s`}
      </div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums text-teal-700 dark:text-teal-400">
          {data.have}
        </span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400">
          {t('have / {wanted} wanted', { wanted: data.wanted })}
        </span>
      </div>
      {data.size_bytes > 0 && (
        <div className="mt-1 text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {t('{size} on disk', { size: formatBytes(data.size_bytes) })}
        </div>
      )}
    </div>
  );
}

function QualityTable({ rows, total }) {
  return (
    <BreakdownTable
      headers={[t('Format'), t('Quality'), t('Editions'), t('Size'), t('Share')]}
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
      headers={[t('Day'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: r.day ?? `unknown-${i}`,
        cells: [
          r.day === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown day')}</span>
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
    return t('Week {week}, {year}', { week, year });
  };
  return (
    <BreakdownTable
      headers={[t('Week'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: r.year_week ?? `unknown-${i}`,
        cells: [
          r.year_week === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown week')}</span>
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
      headers={[t('Half'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: r.half ?? `unknown-${i}`,
        cells: [
          r.half === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown half')}</span>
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
      headers={[t('Quarter'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: r.quarter ?? `unknown-${i}`,
        cells: [
          r.quarter === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown quarter')}</span>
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
      headers={[t('Year'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: r.year ?? `unknown-${i}`,
        cells: [
          r.year === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown year')}</span>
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
    t('Jan'), t('Feb'), t('Mar'), t('Apr'), t('May'), t('Jun'),
    t('Jul'), t('Aug'), t('Sep'), t('Oct'), t('Nov'), t('Dec'),
  ];
  // "2024-03" → "Mar 2024" — readable, but keep the chronological sort
  // intact (which the backend already provides). Unknown rows render
  // italicized at the end.
  const formatYM = (ym) => {
    if (!ym) return null;
    const [year, month] = ym.split('-');
    const monthIdx = parseInt(month, 10) - 1;
    return t('{month} {year}', { month: MONTH_NAMES_SHORT[monthIdx], year });
  };
  return (
    <BreakdownTable
      headers={[t('Month'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: r.year_month ?? `unknown-${i}`,
        cells: [
          r.year_month === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown month')}</span>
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
      headers={[t('Week'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: r.week ?? `unknown-${i}`,
        cells: [
          r.week === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown week')}</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300 tabular-nums">
              {t('Week {week}', { week: String(r.week).padStart(2, '0') })}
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
    t('January'), t('February'), t('March'), t('April'), t('May'), t('June'),
    t('July'), t('August'), t('September'), t('October'), t('November'), t('December'),
  ];
  // Months with no content in this library are noise — hide them
  // client-side. Calendar order preserved across whichever months remain.
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Month'), t('Editions'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.month ?? 'unknown',
        cells: [
          r.month === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown month')}</span>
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
    mon: t('Monday'),
    tue: t('Tuesday'),
    wed: t('Wednesday'),
    thu: t('Thursday'),
    fri: t('Friday'),
    sat: t('Saturday'),
    sun: t('Sunday'),
    unknown: t('Unknown day'),
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Day'), t('Editions'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.day,
        cells: [
          r.day === 'unknown' ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{DOW_LABELS[r.day]}</span>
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
      headers={[t('Second'), t('Editions'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.second ?? 'unknown',
        cells: [
          r.second === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown second')}</span>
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
      headers={[t('Minute'), t('Editions'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.minute ?? 'unknown',
        cells: [
          r.minute === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown minute')}</span>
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
      headers={[t('Hour'), t('Editions'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.hour ?? 'unknown',
        cells: [
          r.hour === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown hour')}</span>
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
    night: t('Night (00–05)'),
    morning: t('Morning (06–11)'),
    afternoon: t('Afternoon (12–17)'),
    evening: t('Evening (18–23)'),
    unknown: t('Unknown time'),
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Window'), t('Editions'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.period,
        cells: [
          r.period === 'unknown' ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{TOD_LABELS[r.period]}</span>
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
      return <span className="text-zinc-500 dark:text-zinc-400">—</span>;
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
      headers={[t('Decade'), t('Published'), t('Added')]}
      rows={rows.map((r, i) => ({
        key: r.decade ?? `unknown-${i}`,
        cells: [
          r.decade === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown / no date')}</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{t('{decade}s', { decade: r.decade })}</span>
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
      headers={[t('Decade'), t('Books'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: r.decade ?? `unknown-${i}`,
        cells: [
          r.decade === null ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{t('Unknown date')}</span>
          ) : (
            <span className="text-zinc-700 dark:text-zinc-300">{t('{decade}s', { decade: r.decade })}</span>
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
    pre_1900: t('Before 1900'),
    '1900_1949': '1900–1949',
    '1950_1979': '1950–1979',
    '1980_1999': '1980–1999',
    '2000_2009': t('2000s'),
    '2010_2019': t('2010s'),
    '2020_plus': t('2020 onwards'),
    unknown: t('Unknown date'),
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Era'), t('Books'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.era,
        cells: [
          r.era === 'unknown' ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{ERA_LABELS[r.era]}</span>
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
        {isComplete ? t('Complete (intent realized)') : t('Partial (formats still missing)')}
      </div>
      <div className="mt-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums text-zinc-900 dark:text-zinc-100">
          {formatBytes(sizeBytes)}
        </span>
        <span className="text-xs text-zinc-500 dark:text-zinc-400 tabular-nums">
          {tp(count, '{n} book', '{n} books')} · {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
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
      headers={[t('Rank'), t('Author'), t('Multi-format'), t('Total books'), t('Coverage'), t('Size (paired)'), t('Share')]}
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
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.name}</span>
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
  const FORMAT_LABEL = { ebook: t('eBook'), audiobook: t('Audiobook'), comic: t('Comic'), magazine: t('Magazine') };
  return (
    <BreakdownTable
      headers={[t('Rank'), t('Title'), t('Author'), t('Format'), t('Quality'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => {
        const isRollup = r.edition_id === null;
        return {
          key: r.edition_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.book_title}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">{r.book_title}</span>
            ),
            isRollup || !r.author_id ? (
              <span className="text-zinc-500 dark:text-zinc-400">—</span>
            ) : (
              <Link
                to={`/authors/${r.author_id}`}
                className="text-teal-700 hover:text-teal-600 dark:text-teal-400 dark:hover:text-teal-300"
              >
                {r.author}
              </Link>
            ),
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400">—</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300 text-xs">
                {FORMAT_LABEL[r.format] || r.format || '—'}
              </span>
            ),
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400">—</span>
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
      headers={[t('Rank'), t('Title'), t('Author'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => {
        const isRollup = r.book_id === null;
        return {
          key: r.book_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.title}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">{r.title}</span>
            ),
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400">—</span>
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
      headers={[t('Rank'), t('Client'), t('Books'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => {
        const isRollup = r.client === null;
        return {
          key: r.client ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.name}</span>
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
      headers={[t('Rank'), t('Indexer'), t('Books'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => {
        const isRollup = r.source === null;
        return {
          key: r.source ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.name}</span>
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
      headers={[t('Rank'), t('Language'), t('Books'), t('Size'), t('Share')]}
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
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.name}</span>
            ) : (
              <span className="text-zinc-700 dark:text-zinc-300">
                {friendly || r.language}
                {friendly && (
                  <span className="ml-1.5 font-mono text-xs text-zinc-500 dark:text-zinc-400">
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
      headers={[t('Rank'), t('Publisher'), t('Books'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => {
        const isRollup = r.publisher === null;
        return {
          key: r.publisher ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.name}</span>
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
      headers={[t('Rank'), t('Series'), t('Books'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => {
        const isRollup = r.series_id === null;
        return {
          key: r.series_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.name}</span>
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
      headers={[t('Rank'), t('Author'), t('Books'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => {
        const isRollup = r.author_id === null;
        return {
          key: r.author_id ?? `rest-${i}`,
          cells: [
            <span className="tabular-nums text-zinc-500 dark:text-zinc-400">
              {isRollup ? '—' : `${i + 1}.`}
            </span>,
            isRollup ? (
              <span className="text-zinc-500 dark:text-zinc-400 italic">{r.name}</span>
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
      headers={[t('Coverage'), t('Books'), t('Size'), t('Share')]}
      rows={visible.map((r) => {
        const isMulti = r.formats > 1;
        const label = tp(r.formats, '{n} format per book', '{n} formats per book');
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
    '1': t('Single book'),
    '2_to_5': t('2–5 books'),
    '6_to_10': t('6–10 books'),
    '11_to_25': t('11–25 books'),
    '26_plus': t('26+ books'),
  };
  const visible = rows.filter((r) => r.client_count > 0);
  return (
    <BreakdownTable
      headers={[t('Depth'), t('Clients'), t('Books'), t('Size'), t('Share')]}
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
    '1': t('Single book'),
    '2_to_5': t('2–5 books'),
    '6_to_10': t('6–10 books'),
    '11_to_25': t('11–25 books'),
    '26_plus': t('26+ books'),
  };
  const visible = rows.filter((r) => r.indexer_count > 0);
  return (
    <BreakdownTable
      headers={[t('Depth'), t('Indexers'), t('Books'), t('Size'), t('Share')]}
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
    '1': t('Single book'),
    '2_to_5': t('2–5 books'),
    '6_to_10': t('6–10 books'),
    '11_to_25': t('11–25 books'),
    '26_plus': t('26+ books'),
  };
  const visible = rows.filter((r) => r.language_count > 0);
  return (
    <BreakdownTable
      headers={[t('Depth'), t('Languages'), t('Books'), t('Size'), t('Share')]}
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
    '1': t('Single book'),
    '2_to_5': t('2–5 books'),
    '6_to_10': t('6–10 books'),
    '11_to_25': t('11–25 books'),
    '26_plus': t('26+ books'),
  };
  const visible = rows.filter((r) => r.publisher_count > 0);
  return (
    <BreakdownTable
      headers={[t('Depth'), t('Publishers'), t('Books'), t('Size'), t('Share')]}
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
    '1': t('Single book'),
    '2_to_5': t('2–5 books'),
    '6_to_10': t('6–10 books'),
    '11_to_25': t('11–25 books'),
    '26_plus': t('26+ books'),
  };
  const visible = rows.filter((r) => r.series_count > 0);
  return (
    <BreakdownTable
      headers={[t('Depth'), t('Series'), t('Books'), t('Size'), t('Share')]}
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
    '1': t('One-shot (1 book)'),
    '2_to_5': t('2–5 books'),
    '6_to_10': t('6–10 books'),
    '11_to_25': t('11–25 books'),
    '26_plus': t('26+ books'),
  };
  const visible = rows.filter((r) => r.author_count > 0);
  return (
    <BreakdownTable
      headers={[t('Depth'), t('Authors'), t('Books'), t('Size'), t('Share')]}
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
    tiny: t('Tiny (under 1 MiB)'),
    small: t('Small (1–10 MiB)'),
    medium: t('Medium (10–100 MiB)'),
    large: t('Large (100 MiB – 1 GiB)'),
    huge: t('Huge (1 GiB+)'),
    unknown: t('Unknown size'),
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Bucket'), t('Editions'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          r.range === 'unknown' ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{SIZE_LABELS[r.range]}</span>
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
    '0_to_100': t('Under 100 pages'),
    '101_to_300': t('101–300 pages'),
    '301_to_500': t('301–500 pages'),
    '501_to_800': t('501–800 pages'),
    '801_plus': t('Over 800 pages'),
    unknown: t('Unknown length'),
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Length'), t('Books'), t('Size'), t('Share')]}
      rows={visible.map((r) => ({
        key: r.range,
        cells: [
          r.range === 'unknown' ? (
            <span className="text-zinc-500 dark:text-zinc-400 italic">{PAGE_LABELS[r.range]}</span>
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
      headers={[t('Language'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => {
        const name = LANGUAGE_NAMES[r.language];
        const cell = r.language === 'unknown' ? (
          <span className="text-zinc-500 dark:text-zinc-400 italic">{t('unknown')}</span>
        ) : (
          <span className="text-zinc-700 dark:text-zinc-300">
            {name || r.language}
            {name && (
              <span className="ml-1.5 font-mono text-xs text-zinc-500 dark:text-zinc-400">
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
      headers={[t('Publisher'), t('Editions'), t('Size'), t('Share')]}
      rows={rows.map((r, i) => ({
        key: `${r.publisher}-${i}`,
        cells: [
          <span className={r.publisher === 'unknown'
            ? 'text-zinc-500 dark:text-zinc-400 italic'
            : 'text-zinc-700 dark:text-zinc-300'}>
            {r.publisher === 'unknown' ? t('unknown') : r.publisher}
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
      headers={[t('Source'), t('Editions'), t('Size'), t('Share')]}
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
      headers={[t('Client'), t('Editions'), t('Size'), t('Share')]}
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
    wanted: t('Wanted'),
    downloading: t('Downloading'),
    downloaded: t('Downloaded'),
    missing: t('Missing'),
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Status'), t('Editions'), t('Size'), t('Share')]}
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
    grabbed: t('Grabbed'),
    importing: t('Importing'),
    imported: t('Imported'),
    failed: t('Failed'),
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Grab status'), t('Grabs'), t('Size'), t('Share')]}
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
    last_7d: t('Last 7 days'),
    '8_to_30d': t('8–30 days ago'),
    '31_to_90d': t('31–90 days ago'),
    '91_to_365d': t('91–365 days ago'),
    older: t('Older than 1 year'),
    never: t('Unknown date'),
  };
  const visible = rows.filter((r) => r.count > 0);
  return (
    <BreakdownTable
      headers={[t('Window'), t('Editions'), t('Size'), t('Share')]}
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
            <th className="px-4 py-2 text-left">{t('Profile')}</th>
            <th className="px-4 py-2 text-left">{t('Cutoff')}</th>
            <th className="px-4 py-2 text-right">{t('At cutoff')}</th>
            <th className="px-4 py-2 text-right">{t('Below cutoff')}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-zinc-200 bg-white dark:divide-zinc-800 dark:bg-zinc-900">
          {visible.map((p) => (
            <tr key={p.format}>
              <td className="px-4 py-2 text-zinc-700 dark:text-zinc-300">
                {FORMAT_LABEL_SHORT[p.format] || p.format}
              </td>
              <td className="px-4 py-2 font-mono text-xs text-zinc-700 dark:text-zinc-300">
                {p.cutoff || <span className="text-zinc-500 dark:text-zinc-400 font-sans">{t('none')}</span>}
              </td>
              <td className="px-4 py-2 text-right text-zinc-700 dark:text-zinc-300 tabular-nums">
                {formatBytes(p.at_or_above.size_bytes)}
                <span className="ml-1.5 text-xs text-zinc-500 dark:text-zinc-400">
                  ({p.at_or_above.count})
                </span>
              </td>
              <td className="px-4 py-2 text-right tabular-nums">
                {p.below.count > 0 ? (
                  <span className="text-amber-700 dark:text-amber-400">
                    {formatBytes(p.below.size_bytes)}
                    <span className="ml-1.5 text-xs opacity-75">
                      ({p.below.count})
                    </span>
                  </span>
                ) : (
                  <span className="text-zinc-500 dark:text-zinc-400">—</span>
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
  const label = monitored ? (labelMonitored || t('Monitored')) : (labelUnmonitored || t('Unmonitored'));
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
          {tp(count, '{n} edition', '{n} editions')} · {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
        </span>
      </div>
    </div>
  );
}

function SeriesStateCard({ state, count, sizeBytes, total }) {
  const LABELS = {
    monitored: t('Monitored series'),
    unmonitored: t('Unmonitored series'),
    no_series: t('No series'),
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
          {tp(count, '{n} edition', '{n} editions')} · {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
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
          {tp(count, '{n} edition', '{n} editions')} · {pct < 0.1 && pct > 0 ? '<0.1%' : `${pct.toFixed(1)}%`}
        </span>
      </div>
    </div>
  );
}
