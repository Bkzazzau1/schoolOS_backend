# website/

The public marketing site for [SkulGen](https://skulgen.com) — a static site,
no build step, no framework. Deployed by copying these files straight onto
the server; nginx serves them directly (see `deploy/README.md` for the
server layout this lives alongside — it's the same VPS as the backend,
just a separate nginx server block with nothing dynamic behind it).

## Layout

- `index.html` — the main site (`skulgen.com`, `www.skulgen.com`)
- `app/index.html` — a placeholder at `app.skulgen.com` until the app has a
  real public store listing to send people to
- `privacy/index.html` — the privacy policy, served at `privacy.skulgen.com` (its own nginx server block) and
  also at `skulgen.com/privacy/`; the app and the store listings link to `https://privacy.skulgen.com/`
- `thanks/index.html` — where the "Request a demo" form (`#contact` on the main page) lands once a request is sent. The form
  itself posts to the backend, `api.skulgen.com/demo-request/` (`apps/leads/web.py`), and each request becomes a lead in the
  console (Marketing → Leads)
- `delete-account/index.html` — how to delete an account (`skulgen.com/delete-account/`), required by Google Play;
  its button goes to the working form the backend serves at `api.skulgen.com/account/delete/`
- `features/index.html` — every feature and the packages (`skulgen.com/features/`). Don't edit it by hand: it is written
  by `python manage.py write_features_page` from `apps/billing/features_list.py` (the template is
  `apps/billing/templates/billing/features_page.html`), and in the browser it reads the packages and final prices from
  `api.skulgen.com/api/v1/public/packages/`
- `assets/` — logo, icon and favicon, derived from the brand kit

## Changing it

Edit the HTML/CSS directly (everything is inlined in each page, on purpose —
there's nothing here that needs a build step). To publish a change:

```
scp -i ~/.ssh/tgcg_claude_ed25519 -r index.html assets features privacy delete-account thanks root@159.198.75.103:/var/www/skulgen-site/
```

Copy only what you changed. Two folders on the server are **not** in this repo and must never be overwritten from here:
`app/` there is the real web app (app.skulgen.com, put there by `deploy/release-app.sh`), not the placeholder in `app/` here,
and `download/` is the APK download page that the same script keeps up to date.

No restart needed — nginx serves these files directly from disk.
