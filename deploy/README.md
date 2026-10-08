# Deployment — Blue-Green (zero downtime)

Panduan ini menjelaskan cara men-deploy JobRadar ke satu VPS dengan
**GitHub Actions (CI/CD)** dan **blue-green** agar setiap rilis tanpa downtime
dan bisa di-rollback cepat.

> Untuk deploy satu-stack yang lebih sederhana, lihat `../docker-compose.prod.yml`.
> Dokumen ini untuk jalur produksi dengan dua warna.

---

## 1. Arsitektur

```
                      Internet
                         │  :80 / :443  (TLS otomatis)
                         ▼
                   ┌───────────┐
                   │   caddy   │  reverse proxy — mengarah ke SATU warna
                   └─────┬─────┘
              ┌──────────┴───────────┐
              ▼                      ▼
      ┌───────────────┐      ┌───────────────┐
      │  web-blue     │      │  web-green    │      (hanya satu yang jalan)
      │   ↓ BFF       │      │   ↓ BFF       │
      │  api-blue     │      │  api-green    │
      └───────┬───────┘      └───────┬───────┘
              └──────────┬───────────┘
                         ▼
                   ┌───────────┐
                   │    db     │  Postgres — SELALU hidup, di luar siklus
                   └───────────┘
```

- **Caddy** adalah satu-satunya yang mengekspos port 80/443 dan menangani TLS
  (Let's Encrypt) untuk `WEB_DOMAIN`.
- **api-blue/api-green** dan **web-blue/web-green** adalah dua salinan aplikasi.
  Hanya satu warna menerima trafik; warna lama dihentikan setelah switch sukses.
- **db** (Postgres) dan volume `jobradar_data` (workspace/cache per user) dibagi
  bersama kedua warna — di luar siklus deploy.
- Browser hanya berbicara ke `web`; `web` mem-proxy `/api/*` ke `api` setara
  warna yang sama (`BACKEND_URL=http://api-<color>:8000`).

Bagaimana **zero downtime** dijamin:

1. Warna baru ditarik & dijalankan **di samping** warna lama.
2. Skrip menunggu **healthcheck** `api-<color>` dan `web-<color>` benar-benar
   `healthy` (bukan sekadar container hidup).
3. Trafik dialihkan lewat `caddy reload` (memuat konfigurasi baru tanpa memutus
   koneksi yang sedang berjalan).
4. Baru setelah itu warna lama dihentikan.

Jika langkah 2 gagal, deploy dibatalkan dan **warna lama tetap melayani**.

---

## 2. Prasyarat

- **VPS** (Linux) dengan **Docker Engine + Compose plugin**.
- **Domain** yang A/AAAA-nya mengarah ke IP VPS (untuk TLS otomatis Caddy).
- Port **80** dan **443** terbuka.
- Repo GitHub ini, dan akses ke **GHCR** (`ghcr.io`) untuk menarik image.
- Repo sudah di-**clone di VPS** (workflow melakukan `git fetch`/`checkout` di
  sana). Mis. `/opt/jobradar`.

---

## 3. Setup sekali (sekali saja)

### 3.1 Di VPS

```bash
git clone https://github.com/<owner>/<repo>.git /opt/jobradar
cd /opt/jobradar/deploy
cp env.example .env
$EDITOR .env          # isi IMAGE_PREFIX, POSTGRES_PASSWORD, JWT_SECRET, WEB_DOMAIN, dll.
```

Nilai penting di `deploy/.env`:

| Variabel | Keterangan |
|---|---|
| `IMAGE_PREFIX` | `owner/repo` GitHub (image jadi `ghcr.io/owner/repo-api` & `-web`) |
| `POSTGRES_PASSWORD` | password DB yang kuat |
| `JWT_SECRET` | acak ≥ 32 karakter: `python3 -c "import secrets;print(secrets.token_urlsafe(48))"` |
| `WEB_DOMAIN` | domain publik; DNS harus sudah mengarah ke VPS ini |
| `COOKIE_SECURE` | `true` (produksi HTTPS) |

> `deploy/.env`, `deploy/state/`, dan `deploy/caddy/Caddyfile` **tidak di-commit**
> (lihat `.gitignore`) — aman untuk `git checkout --force` saat deploy.

### 3.2 Secrets & Variables di GitHub

**Settings → Secrets and variables → Actions → Secrets:**

| Secret | Isi |
|---|---|
| `VPS_HOST` | IP/domain VPS |
| `VPS_USER` | user SSH (mis. `deploy`) |
| `VPS_SSH_KEY` | private key SSH (PEM) untuk user itu |
| `VPS_PORT` | opsional, default `22` |
| `GHCR_USER` | username GitHub (untuk `docker login` di VPS) |
| `GHCR_TOKEN` | **PAT** dengan scope `read:packages` |

**Settings → Secrets and variables → Actions → Variables:**

| Variable | Isi |
|---|---|
| `DEPLOY_PATH` | path repo di VPS, mis. `/opt/jobradar` |

> `GITHUB_TOKEN` bawaan dipakai workflow untuk **push** image ke GHCR; VPS butuh
> `GHCR_TOKEN` (PAT, `read:packages`) untuk **pull**.

### 3.3 Akses GHCR di VPS

Cukup andalkan `GHCR_USER`/`GHCR_TOKEN` dari workflow (skrip login otomatis),
atau login manual sekali:

```bash
echo "$GHCR_TOKEN" | docker login ghcr.io -u "$GHCR_USER" --password-stdin
```

### 3.4 Bila sudah menjalankan stack sederhana (`docker-compose.prod.yml`)

Stack blue-green memakai **project name dan volume yang sama** (`jobradar`,
`jobradar_pgdata`) sehingga **data Postgres Anda dipakai ulang**, tidak mulai
dari kosong. Yang harus diperhatikan:

1. **Kredensial DB harus sama.** Postgres hanya membuat user/password saat
   volume pertama kali diinisialisasi. Pastikan `POSTGRES_USER`,
   `POSTGRES_PASSWORD`, dan `POSTGRES_DB` di `deploy/.env` **sama** dengan yang
   ada di `.env` root yang sudah berjalan. Kalau tidak, `api` akan gagal
   terhubung ke DB yang sudah ada.
2. **Jangan jalankan dua stack bersamaan.** Nama service `db` sama, jadi container
   bisa bentrok. Hentikan stack lama dulu:
   ```bash
   docker compose -f docker-compose.prod.yml down   # TANPA -v: volume & data tetap aman
   ```
3. Deploy: `cd deploy && cp env.example .env` (samakan kredensial) lalu
   `./scripts/deploy.sh --tag <sha>`.

> `down` **tanpa** `-v` tidak menghapus volume — data Postgres tetap ada.

---

## 4. Deploy

### 4.1 Lewat GitHub Actions (cara normal)

**Actions → "Deploy (blue-green)" → Run workflow**, pilih branch, biarkan
`image_tag` kosong (pakai commit SHA) → Run.

Workflow akan:

1. Build image `-api` dan `-web`, push ke GHCR dengan tag `← SHA` dan `latest`.
2. SSH ke VPS, `git fetch`/`checkout` ke commit itu, lalu menjalankan
   `deploy/scripts/deploy.sh --tag <SHA>` (blue-green switch).

Input opsional:

| Input | Fungsi |
|---|---|
| `image_tag` | deploy tag tertentu (mis. `v1.2.0`) alih-alih SHA |
| `skip_build` | lewati build; deploy tag yang sudah ada di GHCR |
| `rollback` | kembalikan trafik ke warna/tag sebelumnya |

### 4.2 Manual di VPS (tanpa Actions)

```bash
cd /opt/jobradar/deploy
GHCR_USER=<user> GHCR_TOKEN=<pat> ./scripts/deploy.sh --tag <git-sha>
```

---

## 5. Rollback

```bash
cd /opt/jobradar/deploy
./scripts/rollback.sh
```

Atau lewat Actions: **Run workflow** → centang `rollback`.

Rollback memakai jalur yang sama (pull → start → healthcheck → switch), jadi juga
tanpa downtime. Warna & tag tujuan dibaca dari `deploy/state/previous_*`.

---

## 6. Cara kerja skrip

`deploy/scripts/deploy.sh` (idempoten, aman diulang):

```
1/6  docker compose up -d db                 # DB selalu hidup (di luar warna)
2/6  docker compose pull   api-<target> web-<target>
3/6  docker compose up -d  api-<target> web-<target>
4/6  tunggu healthcheck api-<target>, lalu web-<target>
5/6  tulis deploy/caddy/Caddyfile (upstream = web-<target>) + caddy reload
6/6  simpan state, hentikan api-<lama> web-<lama>
```

State tersimpan di `deploy/state/`: `active_color`, `active_tag`,
`previous_color`, `previous_tag`.

---

## 7. Aturan penting (karena dua versi hidup bersamaan sesaat)

- **Migrasi DB harus aditif** (tambah tabel/kolom, jangan hapus/ubah tipe).
  Sementara warna baru menyala, warna lama masih melayani dan membaca DB yang
  sama. Migrasi di proyek ini sudah dibuat aditif (`backend/app/db.py`
  `_add_missing_columns`) — pertahankan sifat itu.
- **Worker antrean**: set `WORKER_ENABLED=true`. Karena hanya warna aktif yang
  dijalankan (warna lama `stop` setelah switch), hanya ada satu worker. Jangan
  menjalankan kedua warna dalam waktu lama, agar tidak ada dua crawl paralel
  yang membebani portal.
- **Volume `jobradar_data` dibagi** kedua warna (workspace/cache per user). Yang
  aman: hanya warna aktif yang menulis.

---

## 8. Backup

Yang perlu di-backup:

1. **Database** — `pg_dump` rutin. Contoh (host): gunakan `DB_PORT` dari `.env`:
   ```bash
   docker compose exec -T db pg_dump -U jobradar jobradar | gzip > backup-$(date +%F).sql.gz
   ```
2. **Volume `jobradar_data`** — berisi cache/laporan per user. Tidak fatal bila
   hilang (crawl berikutnya mengulang), tapi ikut di-backup bila ingin cepat.

---

## 9. Troubleshooting

| Gejala | Sebab / solusi |
|---|---|
| Deploy berhenti di langkah 4 (`timeout`) | Container target tidak sehat. Lihat `docker compose logs api-<color>`; deploy dibatalkan, warna lama tetap jalan. |
| `pull access denied` saat menarik image | `GHCR_TOKEN`/`GHCR_USER` salah atau PAT tanpa `read:packages`; atau `IMAGE_PREFIX` tidak cocok dengan pemilik paket. |
| Caddy gagal menerbitkan sertifikat | DNS `WEB_DOMAIN` belum mengarah ke VPS, port 80/443 tertutup, atau domain sedang dipakai proses lain. Cek `docker compose logs caddy`. |
| Halaman tampil 502 | Warna aktif belum sehat atau `BACKEND_URL` salah. Cek `docker compose ps` dan log `web-<color>`. |
| Login bolak-balik ke halaman masuk | Cookie tidak tersimpan: pastikan HTTPS + `COOKIE_SECURE=true`. |
| Ingin paksa warna tertentu | `./scripts/deploy.sh --tag <sha> --color blue`. |
| Healthcheck API selalu gagal | Pastikan DB sehat (`docker compose ps db`) — `/api/health` mengecek koneksi DB. |

---

## 10. Keamanan

- Jangan commit `deploy/.env`. Simpan secret hanya di server & GitHub Secrets.
- `JWT_SECRET` acak ≥ 32 karakter; `POSTGRES_PASSWORD` kuat.
- Port DB di-bind ke `127.0.0.1` saja (untuk inspeksi via GUI dari VPS).
- API & web tidak dipublikasikan ke host — hanya lewat Caddy.

---

## Berkas terkait

| Berkas | Isi |
|---|---|
| `deploy/docker-compose.yml` | stack blue-green (db + caddy + api/web blue & green) |
| `deploy/caddy/Caddyfile.template` | template Caddy; upstream di-set saat deploy |
| `deploy/scripts/deploy.sh` | deploy & switch |
| `deploy/scripts/rollback.sh` | kembalikan ke warna sebelumnya |
| `deploy/env.example` | template `deploy/.env` |
| `.github/workflows/ci.yml` | tes backend + crawler + build web |
| `.github/workflows/deploy.yml` | build ke GHCR + deploy blue-green (manual) |
