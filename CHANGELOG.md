All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0),
and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- ✨(oidc) tell the issuer of the sub on token introspection

### Changed

- ✨(oidc) rewrite the introspected sub only when the app policy asks

## [v0.8.0] - 2026-12-28

### Changed

- 💄(frontend) update background login page for dsfr-dark theme
- ⬆️(dependencies) update Python to 3.14.11
- ⬆️(dependencies) update sentry-sdk to 3.1.0
- ⬆️(dependencies) update django-lasuite to 1.3.0
- ⬆️(dependencies) update other Python dependencies and Docker images

### Fixed

- 🌐(frontend) restore the translations of the sign-in error page

### Security

- ⬆️(dependencies) update Django to 6.1.4
- ⬆️(frontend) update nginx to 1.31.11

### Fixed

- 🐛(auth) refuse the sign-in when the email belongs to another user, instead
  of a 500 error

## [v0.7.0] - 2026-12-02

### Added

- 🚩(auth) require MFA on ProConnect sign-in behind the
  `SOCIAL_AUTH_PRO_CONNECT_MFA_REQUIRED` feature flag
- ✨(auth) store a sign-in history with the requested and returned ACR and AMR
- ✨(auth) purge the sign-ins after `SIGN_IN_RETENTION_DAYS` with the new
  `clearsignins` cronjob
- 📈(analytics) send the ACR and AMR of the sign-ins to PostHog, and the
  failed sign-ins in the new `auth:log-in-failed` event

## [v0.6.1] - 2026-11-30

### Changed

- 🦺(imports) check the emails are likewise for accounts' sub

### Fixed

- 🐛(auth) redirect to an error page when the identity provider fails,
  requires the new `FRONTEND_LOGIN_ERROR_URL` setting

## [v0.6.0] - 2026-11-25

### Added

- ✨(users) add the users import endpoint for the products
- ✨(analytics) track the users imports

### Fixed

- ⚡️(admin) remove the `assoc_type` filter of the associations admin

## [v0.5.1] - 2026-11-19

### Fixed

- 👔(authentication) update the email on IdP connection
- 🐛(auth) forward the product's `login_hint` to ProConnect

## [v0.5.0] - 2026-11-10

### Added

- ✨(oidc) add `iss`, `aud` and `iat` claims to the UserInfo JWT
- ✨(oidc) forward ProConnect roles to products as `proconnect:roles`

## [v0.4.0] - 2026-11-05

### Added

- ✨(admin) filter users whose email is not normalized

### Fixed

- 💚(ci) scope Playwright browsers cache to the runner image
- 🐛(auth) read ProConnect `email_verified` from the `custom` claim

### Changed

- 🔥(users) remove unused get_user_by_sub_or_email
- ♻️(users) match emails in a single normalized form

## [v0.3.0] - 2026-11-02

### Added

- ✨(login) add "Projets" logo
- ✨(login) brand header login by product
- ✨(admin) add read-only identity providers admin
- 📈(auth) allow requesting ProConnect `roles` scope and track public agent roles

### Fixed

- ✅(users) pin logged-in user name to fix flaky search API tests
- ✅(auth) fix flaky `auth_time` assertion in OIDC e2e test
- ⏪️(auth) downgrade python-social-auth to 6.x to fix a crash
- 🐛(oidc) fix `iss` authorization response parameter
- 🐛(oidc) forward the upstream sub when no accounts user is linked

## [v0.2.1] - 2026-10-26

### Fixed

- 🐛(auth) fix crash on failed login to the Django admin
- 🥅(OIDC Provider) recover from invalid token in RP-Initiated logout

## [v0.2.0] - 2026-10-07

### Added

- 📈(backend) track login, logout, and some OIDC events
- 📈(backend) track django's auth events
- 🔒(OP) Enable most of the RFC 9700 Security Best Current Practice
- 📈(auth) track accounts creation and association

## [v0.1.0] - 2026-09-24

### Added

- 💄(frontend) add userMenu on footer
- 💄(frontend) add profile home page
- 💄(frontend) add intermediate login page
- ✨(frontend) init the frontend app (webapp + e2e)
- ✨(authentication) support multiple identity providers
- ✨(OIDC Provider) configure and customize the Authorization Server
- ✨(OIDC Provider) add a `guest` claim and the `account` scope
- ✨(OIDC Provider) handle POST request for RP-initiated logout

### Changed

- ✨(users) make `email` our username
- ✨(authentication) encrypt identity providers' `extra_data`
- 🔒(authentication) make the logout view POST-only
- 👽(authentication) handle Social Auth's login views requiring POST requests
- 🦖(OIDC Provider) make introspection endpoint fall back to PSA backends
- ✨(OIDC Provider) relay RP-Initiated logout confirmation to the frontend
- 🏗️ (authentication) generate our own `sub`
- ✨(auth) also logout from the upstream OIDC Provider when logging out

### Fixed

- 🩹(frontend) remove unused language
- 🩹(frontend) enable trailingSlash to fix static export routes

[unreleased]: https://github.com/suitenumerique/accounts/compare/v0.8.0...main
[v0.8.0]: https://github.com/suitenumerique/accounts/compare/v0.7.0...v0.8.0
[v0.7.0]: https://github.com/suitenumerique/accounts/compare/v0.6.1...v0.7.0
[v0.6.1]: https://github.com/suitenumerique/accounts/compare/v0.6.0...v0.6.1
[v0.6.0]: https://github.com/suitenumerique/accounts/compare/v0.5.1...v0.6.0
[v0.5.1]: https://github.com/suitenumerique/accounts/compare/v0.5.0...v0.5.1
[v0.5.0]: https://github.com/suitenumerique/accounts/compare/v0.4.0...v0.5.0
[v0.4.0]: https://github.com/suitenumerique/accounts/compare/v0.3.0...v0.4.0
[v0.3.0]: https://github.com/suitenumerique/accounts/compare/v0.2.1...v0.3.0
[v0.2.1]: https://github.com/suitenumerique/accounts/compare/v0.2.0...v0.2.1
[v0.2.0]: https://github.com/suitenumerique/accounts/compare/v0.1.0...v0.2.0
[v0.1.0]: https://github.com/suitenumerique/accounts/releases/v0.1.0
