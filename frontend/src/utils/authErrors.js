export function authErrorKey(err, fallback) {
  const data = err?.response?.data;
  const message = String(data?.error || data?.message || '');
  if (message === 'MAIL_DELIVERY_FAILED') return 'auth.errors.mailDelivery';
  if (message === 'Email is already registered') return 'auth.errors.duplicateEmail';
  if (message.includes('chưa được kích hoạt')) return 'auth.errors.pendingVerification';
  if (/invalid credentials|invalid email or password|^bad credentials$/i.test(message)) return 'auth.errors.invalidCredentials';
  if (message === 'Validation failed') return 'auth.errors.validation';
  if (err?.response?.status === 429) return 'auth.errors.rateLimited';
  if (!err?.response && err?.isAxiosError) return 'auth.errors.network';
  return fallback;
}
