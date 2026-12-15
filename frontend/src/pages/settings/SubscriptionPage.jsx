import React, { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Spinner } from '@/components/ui/Spinner';
import { userService } from '@/services/user';

export function SubscriptionPage() {
  const { t } = useTranslation();
  const [profile, setProfile] = useState(undefined);

  useEffect(() => {
    let cancelled = false;
    userService.getProfile()
      .then((response) => { if (!cancelled) setProfile(response?.data ?? null); })
      .catch(() => { if (!cancelled) setProfile(null); });
    return () => { cancelled = true; };
  }, []);

  const plan = profile?.plan?.toUpperCase();
  const label = plan === 'FREE' ? t('common.free') : plan;

  return (
    <div className="max-w-2xl space-y-4">
      <h1 className="text-2xl font-bold tracking-tight">{t('common.subscription')}</h1>
      <section className="space-y-3 rounded-xl border border-border bg-card p-5 sm:p-6">
        <h2 className="font-medium">{t('manageSubscriptionPage.currentPlanLabel')}</h2>
        {profile === undefined ? <div role="status"><Spinner /></div> : (
          <p className="text-sm text-muted-foreground">{label || t('manageSubscriptionPage.planLoadError')}</p>
        )}
        <p className="text-sm text-muted-foreground">{t('manageSubscriptionPage.billingUnavailable')}</p>
      </section>
    </div>
  );
}
