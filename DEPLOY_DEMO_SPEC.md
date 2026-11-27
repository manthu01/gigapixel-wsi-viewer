# Spec — Live Public Demo

Hand this to Claude Code from the repo root:
> "Read DEPLOY_DEMO_SPEC.md and implement it phase by phase. Read the README's Deployment section first. Stop after each phase so I can review."

Prerequisite: the shared VM from `M:\Projects\SHARED_VM_SETUP.md`.

---

## Goal

A public URL (`https://slides.<domain>`) where anyone can zoom into a real gigapixel
slide, watch the pyramid inspector and minimap work, and draw annotations, without
being able to upload multi-GB files or fill the disk.

The README's **Deployment** section already lists every dev → prod change. This spec
turns that table into a working setup.

## Phase 1 — `DEMO_MODE`

Add `DEMO_MODE` (default `False`) to Django settings. When it's on:
1. **Uploads disabled**: `POST /api/slides/` returns 403 "Uploads are disabled in the
   public demo — run locally to ingest your own slides". The frontend hides the drop zone
   and shows that message.
2. **Slide delete disabled** for the demo slides.
3. **Annotations scoped per visitor**: set an anonymous cookie (`wsi_sid`), store it on
   each annotation (new nullable `owner_sid` field + migration), and only return
   annotations that are seeded (no owner) or owned by that visitor. Cap 50 annotations
   per visitor. A nightly management command `purge_demo_annotations` deletes visitor
   annotations older than 24h.
4. **Rate limit** the annotation write endpoints (DRF throttling, e.g. 30/min per IP).
   Tiles are **not** rate-limited: zooming legitimately fetches hundreds per second.
5. A small banner: "Public demo — uploads disabled. Source on GitHub."

Tests: upload returns 403 in demo mode; visitor A can't see visitor B's annotations.

## Phase 2 — Production compose (`docker-compose.prod.yml`)

Implement the README's dev → prod table:
- **Frontend**: multi-stage build that runs `vite build`, with the static bundle copied
  into the nginx image. The `frontend` container is removed.
- **nginx**: one HTTP server block on 8080. TLS is handled by the shared Caddy proxy, so
  remove the self-signed cert service and the 443 block. Container name
  `gigapixel-nginx`, joined to the external `demo-proxy` network. Keep the internal
  `X-Accel-Redirect` location exactly as it is.
- Add long cache headers on tile responses (`Cache-Control: public, max-age=31536000, immutable`,
  since tiles never change for a given slide ID). Check the `xaccel` path sets them.
- **Django**: `DJANGO_DEBUG=0`, generated `DJANGO_SECRET_KEY`, `ALLOWED_HOSTS=slides.<domain>`,
  `CSRF_TRUSTED_ORIGINS=https://slides.<domain>`, `SECURE_PROXY_SSL_HEADER` (behind Caddy),
  gunicorn without `--reload`, `WEB_CONCURRENCY` = cores.
- **Channels**: make sure the WebSocket route still works through Caddy (it does by
  default) and through nginx (`Upgrade` / `Connection` headers).
- **MinIO**: remove it if `STORAGE_BACKEND=filesystem` is used (simplest). If you keep
  it, change the default credentials and don't expose its ports.
- Postgres and Redis: volumes, no published ports, `restart: unless-stopped` everywhere.
- **ARM check**: if the VM is ARM (Oracle A1), confirm the backend image builds with
  libvips and openslide on `linux/arm64`. Fix the Dockerfile if a package name differs.

## Phase 3 — Demo content

1. Ingest **2–3 slides** on the server during setup (ingestion is a one-off admin step,
   not public):
   - The synthetic H&E fixture from the README (no licensing issues)
   - Optionally **one real public slide**, e.g. `CMU-1.svs` from the OpenSlide test data
     (freely redistributable). Check its license note and credit it in the UI and README.
2. Seed a few **example annotations** (no owner) on each slide, so the feature is visible
   immediately.
3. Make the home page land straight on the slide list (or open the first slide), not an
   empty state.
4. Check disk: tile pyramids for 2–3 slides should be a few GB. Confirm there's room.

## Phase 4 — Verify performance on the real deployment

1. Re-run the k6 warm benchmark against the **public URL** for the `xaccel` impl, from
   your laptop. Record p50/p95 and note it's measured over the internet (latency is
   higher than on localhost, which is expected).
2. Lighthouse run on the viewer page; note the score.
3. Add a "Live deployment" row to the README's numbers section.

## Phase 5 — README

- **Live demo** link at the very top, above the GIF
- One line under Deployment: "The live demo runs the production compose on a single
  VM behind Caddy; uploads are disabled publicly."
- Credit the real slide source if you used one

---

## Acceptance checklist

- [ ] `https://slides.<domain>` opens a slide and deep-zoom works smoothly
- [ ] Tiles come from nginx (check the response headers: served via X-Accel-Redirect, with long cache headers)
- [ ] Upload returns 403 publicly; annotations are per-visitor and capped
- [ ] WebSocket route works through the proxy (test by running an ingest via an admin command while the page is open)
- [ ] `DEBUG=0`; no DB/Redis/MinIO ports exposed (`ss -tlnp` on the VM shows only 22/80/443)
- [ ] Survives `sudo reboot`
- [ ] Live link in README
