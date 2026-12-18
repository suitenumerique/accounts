# La Gaufre

The script is served from `http://compte.numerique.gouv.fr/widgets/lagaufre.js`. The frontend serves it with `Cache-Control: max-age=3600`. The integration page is [`public/widgets/index.html`](../src/frontend/apps/accounts/public/widgets/index.html).

Source: `src/frontend/apps/accounts/src/features/widget/widgets/lagaufre`. `yarn widget:build` writes `public/widgets/lagaufre.js`.
