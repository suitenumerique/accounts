import Head from 'next/head';
import { useRouter } from 'next/router';
import { Button } from '@gouvfr-lasuite/cunningham-react';
import { useTranslation } from 'react-i18next';

import { AppHeaderLayout } from '@/components/Layout/AppHeaderLayout';
import { login } from '@/features/auth/Auth';

export default function LoginErrorPage() {
  const { t } = useTranslation();
  const { query } = useRouter();
  const emailAlreadyUsed = query.error === 'email_already_used';
  const reference =
    typeof query.reference === 'string' ? query.reference : undefined;

  return (
    <div className="login-error-page">
      <Head>
        <title>{t('Sign-in failed')} | La Suite</title>
      </Head>
      <AppHeaderLayout>
        <div className="login-error-page__canvas">
          <div className="login-error-page__content">
            <div className="login-error-page__illustration" aria-hidden="true">
              <img
                className="login-error-page__illustration-image login-error-page__illustration-image--light"
                src="/assets/union.svg"
                alt=""
                width="160"
                height="160"
              />
              <img
                className="login-error-page__illustration-image login-error-page__illustration-image--dark"
                src="/assets/union-dsfr-dark.svg"
                alt=""
                width="160"
                height="160"
              />
            </div>

            <h1>{t('Sign-in failed')}</h1>
            {emailAlreadyUsed ? (
              <p>
                {t(
                  'We could not sign you in, as your email address is linked to another account. The support can help you with the reference below.',
                )}
              </p>
            ) : (
              <p>
                {t(
                  'A technical issue is preventing sign-in right now. Please try again in a few moments.',
                )}
              </p>
            )}
            {emailAlreadyUsed && reference && (
              <p>{t('Error reference: {{reference}}', { reference })}</p>
            )}

            <div className="login-error-page__actions">
              <Button fullWidth onClick={() => login()}>
                {t('Try again')}
              </Button>
            </div>
          </div>
        </div>
      </AppHeaderLayout>
    </div>
  );
}
