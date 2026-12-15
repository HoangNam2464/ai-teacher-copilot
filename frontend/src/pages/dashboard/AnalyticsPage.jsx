import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { StudyHeatmap } from '@/components/StudyHeatmap';
import { StreakCalendar } from '@/components/StreakCalendar';
import { Spinner } from '@/components/ui/Spinner';
import { useWorkspaceActivity } from '@/hooks/useWorkspaceActivity';
import { useWorkspaceStore } from '@/stores/workspaceStore';

const RANGE_DAYS = { '7d': 7, '30d': 30, '90d': 90 };
const BLOOM_LEVELS = ['Remember', 'Understand', 'Apply', 'Analyze', 'Evaluate', 'Create'];

function filterRange(items, days) {
  if (!items || !days) return items;
  const start = new Date();
  start.setUTCHours(0, 0, 0, 0);
  start.setUTCDate(start.getUTCDate() - days + 1);
  return items.filter((item) => item.createdAt && new Date(item.createdAt) >= start);
}

export function AnalyticsPage() {
  const { t } = useTranslation();
  const workspace = useWorkspaceStore((state) => state.activeWorkspace);
  const { documents, history, hasError, isLoading } = useWorkspaceActivity(workspace?.id);
  const [range, setRange] = useState('30d');

  const filteredDocuments = filterRange(documents, RANGE_DAYS[range]);
  const filteredHistory = filterRange(history, RANGE_DAYS[range]);
  const lessons = filteredHistory?.filter((entry) => entry.contentType === 'LESSON_PLAN');
  const quizzes = filteredHistory?.filter((entry) => entry.contentType === 'QUIZ');
  const activity = {};
  for (const item of [...(filteredDocuments ?? []), ...(filteredHistory ?? [])]) {
    if (!item.createdAt) continue;
    const timestamp = new Date(item.createdAt);
    if (Number.isNaN(timestamp.getTime())) continue;
    const day = timestamp.toISOString().slice(0, 10);
    activity[day] = (activity[day] ?? 0) + 1;
  }

  const bloomCounts = {};
  for (const quiz of quizzes ?? []) {
    const questions = quiz.contentData?.questions;
    if (!Array.isArray(questions)) continue;
    for (const question of questions) {
      const level = question?.bloom_taxonomy_level;
      if (BLOOM_LEVELS.includes(level)) bloomCounts[level] = (bloomCounts[level] ?? 0) + 1;
    }
  }
  const canShowActivity = Boolean(documents && history);
  const activeDays = new Set(canShowActivity ? Object.keys(activity) : []);
  const bloomTotal = Object.values(bloomCounts).reduce((total, count) => total + count, 0);

  return (
    <div className="w-full min-w-0 space-y-6 pb-12">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight">{t('analytics.title')}</h1>
          {workspace && <p className="mt-1 break-words text-sm text-muted-foreground">{workspace.name}</p>}
        </div>
        {workspace && (
          <div className="flex flex-wrap items-center gap-1 self-start rounded-lg bg-muted p-1">
            {[...Object.keys(RANGE_DAYS), 'all'].map((option) => (
              <button
                key={option}
                type="button"
                aria-pressed={range === option}
                onClick={() => setRange(option)}
                className={`rounded-md px-3 py-2 text-xs font-medium focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary ${range === option ? 'bg-background text-foreground' : 'text-muted-foreground'}`}
              >
                {t(`analytics.dateRange.${option}`)}
              </button>
            ))}
          </div>
        )}
      </div>

      {!workspace && <p className="text-sm text-muted-foreground">{t('analytics.selectWorkspace')}</p>}
      {isLoading && <div role="status"><Spinner /></div>}
      {hasError && <p role="status" className="text-sm text-muted-foreground">{t('analytics.loadError')}</p>}

      {workspace && !isLoading && (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
            {[
              [t('nav.documents'), filteredDocuments?.length],
              [t('nav.lessonPlanner'), lessons?.length],
              [t('nav.quizGenerator'), quizzes?.length],
            ].map(([label, count]) => (
              <div key={label} className="rounded-xl border border-border bg-card p-4">
                <p className="text-xl font-bold">{count ?? '—'}</p>
                <p className="text-sm text-muted-foreground">{label}</p>
              </div>
            ))}
          </div>

      )}

      <section className="min-w-0 rounded-xl border border-border bg-card p-5">
        <h2 className="mb-4 font-medium">{t('analytics.workspaceActivity')}</h2>
        <div className="overflow-x-auto">
          <StudyHeatmap data={canShowActivity ? activity : undefined} weeks={range === 'all' ? 52 : Math.ceil(RANGE_DAYS[range] / 7) + 1} showValues={activeDays.size > 0} />
        </div>
        {canShowActivity && activeDays.size === 0 && (
          <p className="mt-3 text-sm text-muted-foreground">{t('analytics.noWorkspaceActivity')}</p>
        )}
      </section>

      <div className="grid gap-4 md:grid-cols-2">
        <section className="min-w-0 rounded-xl border border-border bg-card p-5">
          <h2 className="mb-4 font-medium">{t('analytics.activityCalendar')}</h2>
          <StreakCalendar activeDays={activeDays} />
        </section>
        <section className="rounded-xl border border-border bg-card p-5">
          <h2 className="mb-4 font-medium">{t('analytics.bloomDistribution')}</h2>
          <ul className="space-y-2">
            {BLOOM_LEVELS.map((level) => {
              const count = bloomCounts[level] ?? 0;
              return (
                <li key={level} className="space-y-1 text-sm">
                  <div className="flex justify-between gap-4">
                    <span>{t(`analytics.bloomLevels.${level}`)}</span>
                    {bloomTotal > 0 && <span>{count}</span>}
                  </div>
                  <div aria-hidden="true" className="h-2 overflow-hidden rounded-full bg-muted">
                    {count > 0 && <div className="h-full bg-primary" style={{ width: `${(count / bloomTotal) * 100}%` }} />}
                  </div>
                </li>
              );
            })}
          </ul>
          {quizzes && bloomTotal === 0 && (
            <p className="mt-3 text-sm text-muted-foreground">{t('analytics.noBloomData')}</p>
          )}
        </section>
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        {['sourceGroundingChart', 'aiInteractionChart'].map((chart) => (
          <section key={chart} className="min-w-0 rounded-xl border border-border bg-card p-5">
            <h2 className="mb-4 font-medium">{t(`analytics.${chart}`)}</h2>
            <div aria-hidden="true" className="flex h-40 flex-col justify-between border-b border-l border-border">
              {Array.from({ length: 4 }, (_, index) => <div key={index} className="border-t border-border" />)}
            </div>
            <p className="mt-3 text-sm text-muted-foreground">{t('analytics.measurementUnavailable')}</p>
          </section>
        ))}
      </div>
    </div>
  );
}

export default AnalyticsPage;
