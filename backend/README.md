# JobRadar — Backend Platform (FastAPI)

API multi-user untuk platform JobRadar. Setiap akun punya profil sendiri (hasil
parse CV), workspace crawler/cache sendiri, dan riwayat crawl sendiri. Semua
data persisten disimpan di database relasional — **Postgres** di produksi,
**SQLite** untuk test dan menjalankan cepat tanpa setup.

Crawling sebenarnya dikerjakan paket `jobradar` di root repo; service ini hanya
mengorkestrasi dan menyimpan hasilnya. Frontend (Next.js di `../web`) tidak
pernah memanggil service ini langsung dari browser — semua lewat BFF di web.

> Dokumentasi ini mencakup: **instalasi → cara pakai → deployment**.
> Untuk frontend, lihat [`../web/README.md`](../web/README.md).
> Untuk gambaran seluruh sistem (crawler + dashboard stdlib + platform), lihat
> [`../README.md`](../README.md).

---

## 1. Arsitektur singkat

```
                 Authorization: Bearer <JWT>
browser ─▶ Next.js BFF ─────────────────────────▶ FastAPI (backend ini)
                                                      │
                            ┌─────────────────────────┼───────────────────────┐
                            ▼                         ▼                       ▼
                     Postgres/SQLite            jobradar package        data/users/<id>/
                  users, crawl_jobs,           (crawler + ranking)     workspace + cache
                  job_postings                                          (scratch/derived)
```

| Bagian | Isi |
|---|---|
| `app/main.py` | membuat app, memasang CORS, router, startup worker |
| `app/config.py` | semua konfigurasi dari environment (pydantic-settings) |
| `app/db.py` | engine + session async (asyncpg/aiosqlite) |
| `app/models.py` | tabel `users`, `crawl_jobs`, `job_postings` |
| `app/security.py` | hash password (`pbkdf2`, dipakai bersama CLI) + JWT |
| `app/deps.py` | dependency `get_current_user` (verifikasi Bearer token) |
| `app/schemas.py` | model request/response Pydantic |
| `app/queue.py` | antrean crawl berbasis tabel + worker asyncio |
| `app/services/` | jembatan ke crawler: workspace, parse CV, jalankan crawl |
| `app/routers/` | endpoint `auth`, `profile`, `preflight`, `crawls`, `jobs`, `health` |

Karena service ini mengimpor paket `jobradar` di root repo, **selalu jalankan
dari root repo** dan sertakan `--app-dir backend` (lihat bagian 3). Pytest juga
menemukan root lewat `sys.path` yang diatur `app/config.py`.

---

## 2. Prasyarat

| Kebutuhan | Versi | Catatan |
|---|---|---|
| Python | **3.11+** | sesuai `pyproject.toml` |
| Postgres | 14+ | opsional; SQLite cukup untuk dev/test |
| Docker | opsional | untuk Postgres lokal atau build image |
| Node.js | 20+ | hanya bila menjalankan frontend (`../web`) |

Semua dependensi Python ada di [`requirements.txt`](./requirements.txt).

---

## 3. Instalasi (development)

### 3a. Cara cepat tanpa database (SQLite)

```bash
# dari root repo
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt

DATABASE_URL="sqlite+aiosqlite:///./data/platform.db" \
JWT_SECRET="dev-secret-ganti-di-produksi-min-32-karakter" \
  backend/.venv/bin/uvicorn app.main:app --reload --app-dir backend --port 8000
```

- API: <http://127.0.0.1:8000>
- Dokumentasi OpenAPI (Swagger): <http://127.0.0.1:8000/docs>
- Health: <http://127.0.0.1:8000/api/health>

> `DATABASE_URL` opsional di sini: tanpa itu default-nya tetap SQLite di
> `data/platform.db`. Namun set `JWT_SECRET` (kalau tidak, dipakai default
> `dev-insecure-change-me`).

### 3b. Menggunakan `uv` (alternatif)

```bash
uv venv backend/.venv --python 3.11
uv pip install --python backend/.venv/bin/python -r backend/requirements.txt
```

### 3c. Dengan Postgres lokal

```bash
docker compose up -d db     # Postgres di 127.0.0.1:5433, kredensial jobradar/jobradar
export DATABASE_URL="postgresql+asyncpg://jobradar:jobradar@127.0.0.1:5433/jobradar"
export JWT_SECRET="dev-secret-ganti-di-produksi-min-32-karakter"
backend/.venv/bin/uvicorn app.main:app --reload --app-dir backend --port 8000
```

Tabel dibuat otomatis saat startup (`Base.metadata.create_all`) — tidak ada
langkah migrasi terpisah untuk saat ini (lihat bagian 9 soal Alembic).

---

## 4. Konfigurasi (environment)

Nilai dibaca dari variabel environment, atau file `.env` / `backend/.env`.
Salin contohnya:

```bash
cp backend/.env.example backend/.env    # lalu edit
```

| Variabel | Default | Arti |
|---|---|---|
| `DATABASE_URL` | `sqlite+aiosqlite:///<root>/data/platform.db` | DSN SQLAlchemy async. Postgres: `postgresql+asyncpg://user:pass@host:5432/db` |
| `DB_ECHO` | `false` | log semua SQL (debug) |
| `JWT_SECRET` | `dev-insecure-change-me` | **wajib diganti** di produksi, ≥ 32 karakter acak |
| `JWT_ALGORITHM` | `HS256` | algoritma tanda tangan token |
| `JWT_EXPIRE_MINUTES` | `10080` (7 hari) | masa berlaku token |
| `DATA_DIR` | `<root>/data` | lokasi workspace/cache per user |
| `CONFIG_DIR` | `<root>/config` | berisi `profile.template.yaml` (kosakata ekstraksi CV), plus `profile.yaml` + `sources.yaml` (seed workspace) |
| `WORKER_ENABLED` | `true` | jalankan worker antrean crawl di proses ini |
| `WORKER_POLL_SECONDS` | `1.0` | jeda polling antrean kosong |
| `MAX_KEYWORDS_DEFAULT` | `5` | default jumlah keyword crawl |
| `CORS_ORIGINS` | `http://localhost:3000,http://127.0.0.1:3000` | origin yang diizinkan (koma). Umumnya tidak perlu karena BFF |
| `JOBRADAR_RAPIDAPI_KEY` | _(kosong)_ | opsional; mengaktifkan sumber agregator resmi JSearch |

> **Catatan keamanan:** `JWT_SECRET` default hanya untuk dev. Di produksi pakai
> string acak panjang. Bisa dibuat dengan:
> `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`
>
> Sejak audit terakhir, backend **menolak start** bila `JWT_SECRET` masih default
> (`dev-insecure-change-me`) sementara `DATABASE_URL` bukan SQLite — secret itu
> publik, jadi siapa pun bisa menempa token untuk user id mana pun. Alur SQLite
> lokal (bagian 3a) tetap berjalan tanpa `JWT_SECRET`.

---

## 5. Cara pakai

### 5a. Alur utama

```
1. register / login          → dapat JWT (access_token)
2. unggah CV atau isi profil → POST /api/cv  (draft) → PUT /api/profile (simpan)
3. set pusat + radius        → POST /api/location   (+ GET /api/areas untuk pratinjau)
4. cek kesiapan              → POST /api/preflight
5. mulai crawl               → POST /api/crawls     → poll GET /api/crawls/{id}
6. lihat hasil               → GET /api/jobs
```

### 5b. Endpoint

Semua endpoint di bawah prefix `/api`. Endpoint selain `auth/*` dan `health`
butuh header `Authorization: Bearer <token>`.

| Method | Path | Auth | Fungsi |
|---|---|---|---|
| POST | `/api/auth/register` | — | buat akun, balikan JWT |
| POST | `/api/auth/login` | — | login, balikan JWT |
| GET | `/api/auth/me` | ✅ | user saat ini + profil + `warnings` |
| GET | `/api/profile` | ✅ | baca profil terstruktur |
| PUT | `/api/profile` | ✅ | simpan profil (divalidasi) |
| POST | `/api/cv` | ✅ | unggah CV (`multipart` field `file`) → draft profil |
| POST | `/api/location` | ✅ | atur pusat + radius (di-geocode via gazetteer offline) |
| GET | `/api/areas` | ✅ | daftar area dalam radius dari pusat |
| POST | `/api/preflight` | ✅ | checklist sebelum crawl (`{"live": true}` untuk probe portal) |
| POST | `/api/crawls` | ✅ | antrekan crawl (butuh profil sudah ada) |
| GET | `/api/crawls` | ✅ | riwayat crawl (20 terbaru) |
| GET | `/api/crawls/{id}` | ✅ | status satu crawl |
| POST | `/api/crawls/{id}/cancel` | ✅ | batalkan crawl yang masih `queued` |
| GET | `/api/jobs` | ✅ | lowongan hasil crawl (`?min_score=45&limit=500`). Tiap job punya `passed_filter`: `true` = lolos filter radius/skor, `false` = lowongan mentah yang tersaring |
| GET | `/api/health` | — | liveness + jenis database |

Status crawl: `queued → running → done` (atau `error` / `cancelled`).

**Aturan kepemilikan skor.** Setiap posting hanya berarti untuk profil yang
menghasilkannya. Karena itu `PUT /api/profile` dan `POST /api/location`
menghapus posting user tersebut begitu profil/pusat berubah (`clear_postings`),
jadi `/api/jobs` tidak pernah mencampur hasil dua kandidat. Menyimpan profil
yang identik tidak menghapus apa pun — hasil crawl terakhir tetap ada, cukup
jalankan crawl lagi setelah mengganti CV.

### 5c. Contoh dengan curl

```bash
BASE=http://127.0.0.1:8000

# 1) Register (201) — simpan token
TOKEN=$(curl -s -X POST "$BASE/api/auth/register" \
  -H 'Content-Type: application/json' \
  -d '{"email":"saya@contoh.com","password":"rahasia123","name":"Saya"}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
AUTH="Authorization: Bearer $TOKEN"

# 2) Unggah CV → draft profil
curl -s -X POST "$BASE/api/cv" -H "$AUTH" -F "file=@CV_Yunanda_Lesta_S_2026.pdf" > draft.json

# 3) Simpan profil (pakai objek 'profile' dari draft apa adanya)
python3 -c 'import json;print(json.dumps({"profile":json.load(open("draft.json"))["profile"]}))' > profile.json
curl -s -X PUT "$BASE/api/profile" -H "$AUTH" -H 'Content-Type: application/json' --data @profile.json

# 4) Set pusat + radius
curl -s -X POST "$BASE/api/location" -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"label":"Tebet","radius_km":15}'

# 5) Cek kesiapan (tanpa probe jaringan)
curl -s -X POST "$BASE/api/preflight" -H "$AUTH" \
  -H 'Content-Type: application/json' -d '{"live":false}'

# 6) Mulai crawl
CRAWL=$(curl -s -X POST "$BASE/api/crawls" -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"max_keywords":5,"max_pages":1,"min_score":45}' \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["id"])')

# 7) Poll status sampai "done"
curl -s "$BASE/api/crawls/$CRAWL" -H "$AUTH"

# 8) Ambil hasil
curl -s "$BASE/api/jobs?min_score=45" -H "$AUTH"
```

Opsi `POST /api/crawls` (semua opsional): `sources` (daftar id portal),
`max_keywords`, `max_pages`, `min_score`, `include_far`, `allow_risky`,
`refresh`, `enrich` (0–100). Portal berisiko (LinkedIn/Indeed) hanya jalan
dengan `allow_risky: true` — baca [`../README.md`](../README.md) bagian legal.

**`enrich`** menentukan berapa halaman detail yang dibuka untuk melengkapi
lowongan skor tertinggi yang deskripsinya masih tipis (Glints mengosongkan
deskripsi di halaman daftar; JobStreet hanya memberi teaser). Kalau opsi ini
**tidak dikirim**, dipakai default platform
`jobradar.pipeline.DEFAULT_ENRICH` = **20**; kirim `0` untuk mematikannya.
Nilai lain di luar `0..100` ditolak dengan `422`.

---

## 6. Model data & workspace

Tiga tabel membawa seluruh state platform:

| Tabel | Isi |
|---|---|
| `users` | akun + `profile` (hasil parse CV) sebagai JSON |
| `crawl_jobs` | antrean + status + riwayat tiap crawl |
| `job_postings` | setiap lowongan yang sudah diskor, unik per `(user_id, job_id)` |

Data turunan/sementara (cache HTTP, berkas laporan) disimpan per user di
`DATA_DIR/users/<user_id>/` agar tidak masuk database bersama:

```
data/users/<id>/
  profile.yaml        profil (juga di DB)
  sources.yaml        salinan config portal, path cache/output ditulis ulang
  jobradar.sqlite3    cache HTTP + riwayat lowongan
  out/                jobs.csv · jobs.xlsx · laporan.md · jobs.json
```

Isolasi terjaga: saat workspace dibuat, `app.cache_path` dan `app.output_dir`
di `sources.yaml` **ditulis ulang** ke folder user, sehingga tidak ada user yang
membaca hasil user lain.

---

## 7. Antrean crawl

`app/queue.py` sengaja kecil: tabel `crawl_jobs` **adalah** antreannya, dan satu
task asyncio mengambil baris `queued` tertua lalu mengubahnya ke `running` secara
atomik (`UPDATE ... WHERE status='queued'`). Ini membatasi crawl satu per satu
tanpa menambah Redis/Celery, dan baris `queued` tetap ada setelah restart. Untuk
menukar broker nanti, cukup ubah `enqueue()` dan `CrawlWorker`.

Tahapan yang dilaporkan ke UI lewat kolom `phase`: `menunggu` →
`menyiapkan workspace` → `mengambil lowongan` → `menyimpan hasil` → `selesai`.

---

## 8. Test

```bash
cd backend
.venv/bin/python -m pytest -q     # 33 test, tanpa jaringan
```

Test memakai SQLite sekali-pakai dan crawler palsu (fixture di
`tests/conftest.py` mengatur environment sebelum `app` diimpor). Yang diuji:
auth (register/login/token), profil & unggah CV, antrean & pembatalan, isolasi
antar-user, alur worker end-to-end, dan pemetaan opsi crawl ke `run_pipeline`
(termasuk default `enrich`). Dua test terakhir menjaga aturan "skor hanya milik
profil yang menghasilkannya": menyimpan profil kandidat lain menghapus posting
lama dari `/api/jobs`, sedangkan menyimpan profil yang sama tidak menghapus apa
pun.

---

## 9. Deployment

### 9a. Ringkas — Docker Compose (disarankan)

Repo sudah menyediakan **`backend/Dockerfile`** dan stack produksi
`../docker-compose.prod.yml` (Postgres + API + web).

```bash
# dari root repo
cp .env.docker.example .env          # isi POSTGRES_PASSWORD & JWT_SECRET
docker compose -f docker-compose.prod.yml up -d --build
curl http://localhost:8000/api/health
```

Apa yang dilakukan stack:

- `db` — Postgres 17 + healthcheck; data di volume `jobradar_pgdata`. Port
  dipublikasikan ke host di **`127.0.0.1:${DB_PORT:-5432}`** agar bisa dicek
  lewat GUI (DBeaver/pgAdmin/TablePlus). Sengaja bind ke `127.0.0.1`; ubah baris
  `ports` service `db` di `docker-compose.prod.yml` bila perlu diakses dari
  mesin lain.
- `api` — image dibuat dari `backend/Dockerfile` (context = root repo, karena
  butuh paket `jobradar` dan folder `config/`).
- `web` — image Next.js dari `web/Dockerfile`, `BACKEND_URL=http://api:8000`.

> **Koneksi DB untuk GUI** (kredensial dari `.env`):
> `postgresql://jobradar:<POSTGRES_PASSWORD>@127.0.0.1:5432/jobradar`

Lihat bagian 9e untuk langkah produksi (HTTPS, secret, dll).

### 9b. Build image backend secara manual

```bash
# context HARUS root repo (bukan folder backend/)
docker build -f backend/Dockerfile -t jobradar-api .

docker run --rm -p 8000:8000 \
  -e DATABASE_URL="postgresql+asyncpg://user:pass@host:5432/jobradar" \
  -e JWT_SECRET="$(python3 -c 'import secrets;print(secrets.token_urlsafe(48))')" \
  -v jobradar_data:/app/data \
  jobradar-api
```

Image berjalan sebagai user non-root (`appuser`). `DATA_DIR=/app/data` adalah
volume — **tanpa volume, workspace/cache hilang setiap container dibuat ulang**.
Karena build context-nya root, `../.dockerignore` menjaga konteks tetap kecil
(mengecualikan `web/`, `node_modules`, `.venv`, `data/`, test, dan `.pdf`).

### 9c. Tanpa Docker (venv + systemd)

```ini
# /etc/systemd/system/jobradar-api.service
[Unit]
Description=JobRadar API
After=network.target postgresql.service

[Service]
User=jobradar
WorkingDirectory=/opt/jobradar
EnvironmentFile=/opt/jobradar/backend/.env
ExecStart=/opt/jobradar/backend/.venv/bin/uvicorn app.main:app \
  --app-dir backend --host 127.0.0.1 --port 8000 --workers 1
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Penting: `--workers 1` bila worker antrean diaktifkan di proses yang sama
(lihat 9f). `ENVIRONMENTFILE` berisi `DATABASE_URL`, `JWT_SECRET`, `DATA_DIR`,
`CONFIG_DIR` yang menunjuk ke path absolut di server.

### 9d. Postgres produksi

- Gunakan Postgres terkelola (RDS/Cloud SQL/Neon/Supabase) atau Postgres
  self-hosted. DSN: `postgresql+asyncpg://user:pass@host:5432/db`.
- Driver `asyncpg` sudah terpasang. `pool_pre_ping` aktif sehingga koneksi mati
  otomatis diganti.
- Ukuran pool default SQLAlchemy (5 + 10 overflow); set lewat query string DSN
  (`?pool_size=10&max_overflow=20`) bila perlu.
- **Backup** rutin (pg_dump/otomatis). Yang perlu di-backup: database **dan**
  volume `DATA_DIR` (berisi cache/laporan per user; tidak fatal bila hilang,
  tapi crawl berikutnya akan mengulang).

### 9e. Checklist produksi

- [ ] `JWT_SECRET` acak ≥ 32 karakter, disimpan sebagai secret (bukan di repo).
- [ ] `POSTGRES_PASSWORD` kuat; hindari karakter yang perlu URL-encode.
- [ ] `COOKIE_SECURE=true` pada web + layanan di balik **HTTPS**.
- [ ] `CORS_ORIGINS` dibiarkan kosong bila hanya lewat BFF.
- [ ] `DATA_DIR` menunjuk ke volume/disk persisten.
- [ ] Reverse proxy (Caddy/Nginx/Traefik) menangani TLS dan meneruskan ke web
      (dan opsional ke API untuk `/docs` di jaringan internal).
- [ ] Health check memakai `GET /api/health` (`ok: true`).
- [ ] Rate limit / auth di endpoint publik bila API diekspos ke internet.
- [ ] `WORKER_ENABLED` dan jumlah replika diatur (lihat 9f).

Contoh Caddy (TLS otomatis):

```
jobradar.example.com {
    reverse_proxy web:3000
}
```

### 9f. Worker & skala

- Antrean memproses **satu crawl pada satu waktu**. Penulisan hasil crawl
  memakai `select ... for update`-style claim atomik, jadi aman walau ada lebih
  dari satu proses — tetapi banyak proses berarti banyak crawl paralel dan beban
  ke portal naik.
- Untuk skala aman: jalankan **web di banyak replika**, dan **API/worker di satu
  replika dengan `WORKER_ENABLED=true`**; replika API lain set
  `WORKER_ENABLED=false` dan hanya melayani request.
- Untuk memisahkan worker sepenuhnya (pola broker), jalankan proses kedua
  dengan `WORKER_ENABLED=true` dan endpoint HTTP yang tidak diekspos, lalu
  ganti `enqueue()`/`CrawlWorker` ke broker bila perlu.

### 9g. Migrasi skema

Tabel dibuat lewat `create_all` saat startup — cukup untuk greenfield dan
menambah tabel baru, **tetapi tidak mengubah kolom yang sudah ada**. Begitu
skema mulai berubah antar-rilis, tambahkan **Alembic**:

```bash
backend/.venv/bin/pip install alembic
backend/.venv/bin/alembic init backend/migrations
# arahkan env.py ke app.models.Base.metadata dan app.config DATABASE_URL
```

### 9h. Deployment platform terkelola (contoh)

| Platform | Backend | Catatan |
|---|---|---|
| Render / Railway / Fly.io | Web Service dari `backend/Dockerfile` | set env, mount volume untuk `DATA_DIR` |
| Vercel | — | untuk backend gunakan runner Node/Python; Vercel khusus web |
| Fly.io | `fly launch` + volume | cocok karena butuh disk persisten |

Isi: start command image sudah `uvicorn ... --host 0.0.0.0 --port 8000`;
platform harus menyediakan `DATABASE_URL`, `JWT_SECRET`, dan disk persisten
untuk `DATA_DIR`. Untuk web, lihat `../web/README.md`.

---

## 10. Troubleshooting

| Gejala | Sebab / solusi |
|---|---|
| `ModuleNotFoundError: jobradar` | jalankan dari root repo dengan `--app-dir backend` |
| `address already in use` | port 8000 terpakai; ganti `--port` |
| 401 di semua endpoint | header `Authorization: Bearer <token>` hilang/kedaluwarsa |
| 409 saat register | email sudah terdaftar |
| 400 saat `POST /api/crawls` | profil belum dibuat (`PUT /api/profile` dulu) |
| `ok: false` di `/api/health` | DB tidak bisa dihubungi; cek `DATABASE_URL` |
| Crawl macet `running` | worker mati (`WORKER_ENABLED=false` di replika yang salah); restart service |
| Hasil crawl kosong | portal memblokir/berubah; jalankan `python3 -m jobradar -v diagnose --all` dari root |

---

## 11. Lisensi & tanggung jawab

Untuk pemakaian pribadi dalam mencari kerja. Anda bertanggung jawab mematuhi
Terms of Service tiap portal, `robots.txt`, dan aturan perlindungan data yang
berlaku.
