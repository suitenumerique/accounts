'use client';

import { Button } from '@gouvfr-lasuite/cunningham-react';
import Script from 'next/script';
import { type ComponentRef, useEffect, useRef } from 'react';

import { AppHelpMenu } from '@/components/AppHelpMenu/AppHelpMenu';
import { AppUserMenu } from '@/components/AppUserMenu/AppUserMenu';
import { labelsFor } from '@/features/widget/widgets/lagaufre/labels';
import { useLocales } from '@/i18n/useLocale';

const WaffleIcon = () => (
  <svg width="18" height="18" viewBox="0 0 18 18" fill="none" aria-hidden="true">
    <defs>
      <path
        id="gaufre-cell"
        fill="currentColor"
        d="M2.796.5c.469 0 .704 0 .892.064.351.12.627.397.748.748.064.188.064.423.064.892v.592c0 .469 0 .704-.064.892-.12.351-.397.627-.748.748-.188.064-.423.064-.892.064h-.592c-.469 0-.704 0-.892-.064a1.2 1.2 0 0 1-.748-.748C.5 3.5.5 3.265.5 2.796v-.592c0-.469 0-.704.064-.892.12-.351.397-.627.748-.748C1.5.5 1.735.5 2.204.5z"
      />
    </defs>
    <use href="#gaufre-cell" />
    <use href="#gaufre-cell" transform="translate(6.5)" />
    <use href="#gaufre-cell" transform="translate(13)" />
    <use href="#gaufre-cell" transform="translate(0 6.5)" />
    <use href="#gaufre-cell" transform="translate(6.5 6.5)" />
    <use href="#gaufre-cell" transform="translate(13 6.5)" />
    <use href="#gaufre-cell" transform="translate(0 13)" />
    <use href="#gaufre-cell" transform="translate(6.5 13)" />
    <use href="#gaufre-cell" transform="translate(13 13)" />
  </svg>
);

export const AppFooter = () => {
  const gaufreRef = useRef<ComponentRef<typeof Button>>(null);
  const locale = useLocales();

  useEffect(() => {
    window._lasuite_widget ??= [];
    window._lasuite_widget.push(['lagaufre', 'init', { buttonElement: gaufreRef.current, locale }]);
  }, [locale]);

  return (
    <footer className="suite__footer">
      <div className="suite__footer__user">
        <AppUserMenu />
      </div>
      <div className="suite__footer__gaufre">
        <Script src="/widgets/lagaufre.js" strategy="lazyOnload" />
        <Button
          ref={gaufreRef}
          variant="tertiary"
          aria-label={labelsFor(locale).title}
          icon={<WaffleIcon />}
        />
      </div>
      <div className="suite__footer__help">
        <AppHelpMenu />
      </div>
    </footer>
  );
};
