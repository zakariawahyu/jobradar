# JobRadar — Web (Next.js)

Frontend platform JobRadar, sekaligus **satu-satunya origin** yang diajak bicara
oleh browser. Setiap panggilan ke backend Python lewat **BFF** (Backend-For-
Frontend) kecil di sisi server Next.js yang menyimpan JWT di cookie
**httpOnly** — token tidak pernah terlihat oleh JavaScript klien.

> Dokumentasi ini mencakup: **instalasi → cara pakai → deployment**.
> Untuk backend, lihat [`../backend/README.md`](../backend/README.md).
> Untuk gambaran sistem lengkap, lihat [`../README.md`](../README.md).

---

## 1. Arsitektur BFF

```
browser ──fetch /api/*──▶ Next.js BFF ──Authorization: Bearer──▶ FastAPI
        ◀── httpOnly cookie (jr_token) ──
```

Kenapa BFF, bukan CORS/cookie lintas situs:

- Browser hanya berkomunikasi dengan origin Next.js → tidak ada isu CORS dan
  tidak ada cookie lintas situs.
- JWT disimpan di cookie `jr_token` (httpOnly, SameSite=Lax) dan hanya dibaca di
  server. `Authorization: Bearer` ditambahkan saat meneruskan ke backend.
- Upload `multipart` (CV) mengalir utuh lewat proxy.

| Berkas | Peran |
|---|---|
| `app/api/auth/{register,login}/route.ts` | memanggil backend, lalu menyimpan JWT di cookie |
| `app/api/auth/logout/route.ts` | menghapus cookie |
| `app/api/me/route.ts` | user saat ini (dari backend) |
| `app/api/proxy/[...path]/route.ts` | meneruskan request terautentikasi ke backend |
| `proxy.ts` | penjaga route `/dashboard` (pengganti `middleware.ts` di Next 16) |
| `lib/backend.ts` | `BACKEND_URL`, nama cookie, helper fetch |
| `lib/types.ts` | tipe bersama untuk profil, crawl, lowongan |

---

## 2. Prasyarat

| Kebutuhan | Versi | Catatan |
|---|---|---|
| Node.js | **20+** | proyek memakai Next.js 16 |
| npm | bawaan Node | (atau pnpm/yarn bila disesuaikan) |
| Backend JobRadar | — | harus berjalan di `BACKEND_URL` (lihat `../backend/README.md`) |

---

## 3. Instalasi (development)

```bash
# backend harus berjalan di :8000
cd web
cp .env.example .env.local
npm install
npm run dev            # http://localhost:3000
```

Alur pertama kali: buka <http://localhost:3000> → diarahkan ke `/login` →
daftar akun → unggah CV → periksa profil → atur lokasi & radius → cek data →
jalankan crawl → lihat hasil.

> Bila backend berjalan di port/host lain, ubah `BACKEND_URL` di `.env.local`.

---

## 4. Konfigurasi (environment)

| Variabel | Default | Arti |
|---|---|---|
| `BACKEND_URL` | `http://127.0.0.1:8000` | alamat backend FastAPI yang dipanggil BFF |
| `COOKIE_SECURE` | `NODE_ENV === "production"` | paksa cookie `Secure`. Set `false` untuk `next start` lokal lewat http |

Catatan:

- **Tidak ada** variabel `NEXT_PUBLIC_*` — semua rahasia/alamat backend tetap di
  server; tidak ada yang di-embed ke bundle klien.
- Di produksi (HTTPS) biarkan `COOKIE_SECURE` tidak di-set (default `true`).
  Set `false` **hanya** untuk pengujian lokal via http.

---

## 5. Route

| Route | Isi |
|---|---|
| `/` | redirect ke `/dashboard` |
| `/login` | form login / daftar |
| `/dashboard` | wizard (CV → profil → lokasi → preflight → crawl) dan hasil |

---

## 6. Verifikasi

```bash
cd web
npm run typecheck      # tsc --noEmit
npm run build          # build produksi (standalone)
```

`next.config.ts` memakai `output: "standalone"` agar image Docker produksi
ramping. `npm start` (atau `npm run dev`) tetap bekerja seperti biasa.

---

## 7. Deployment

### 7a. Ringkas — Docker Compose (disarankan)

Repo menyediakan `web/Dockerfile` dan stack produksi `../docker-compose.prod.yml`
(Postgres + API + web):

```bash
# dari root repo
cp .env.docker.example .env          # isi POSTGRES_PASSWORD & JWT_SECRET
docker compose -f docker-compose.prod.yml up -d --build
# Web: http://localhost:3000
```

Di dalam jaringan compose, `BACKEND_URL=http://api:8000` (nama service backend).
Jangan pakai `http://127.0.0.1:8000` di dalam container — itu menunjuk ke
container web sendiri.

### 7b. Build image web secara manual

```bash
# context adalah folder web/ ini
docker build -t jobradar-web ./web

docker run --rm -p 3000:3000 \
  -e BACKEND_URL="http://host.docker.internal:8000" \
  -e COOKIE_SECURE=false \
  jobradar-web
```

Image multi-stage: `npm ci` → `next build` → runner hanya berisi
`.next/standalone` + `.next/static`. Berjalan sebagai user `node` (non-root),
`node server.js` di port 3000. `BACKEND_URL` dibaca **saat runtime**, bukan
di-bake saat build — jadi satu image bisa dipakai untuk banyak environment.

### 7c. Vercel

1. Import repo, set **Root Directory** ke `web/`.
2. Environment variables: `BACKEND_URL` = URL HTTPS backend produksi Anda.
   (Jangan set `COOKIE_SECURE=false`; biarkan default `true`.)
3. Backend harus dapat diakses publik lewat HTTPS.

### 7d. Self-host (Node + reverse proxy)

```bash
cd web
npm ci
npm run build
NODE_ENV=production COOKIE_SECURE=true BACKEND_URL=http://127.0.0.1:8000 \
  npx next start -p 3000
```

Caddy (TLS otomatis) di depan web:

```
jobradar.example.com {
    reverse_proxy 127.0.0.1:3000
}
```

Dengan Nginx: `proxy_pass http://127.0.0.1:3000;` dan teruskan header
`Host`, `X-Forwarded-For`, `X-Forwarded-Proto`.

### 7e. Checklist produksi

- [ ] Dilayani lewat **HTTPS**; biarkan `COOKIE_SECURE` default (`true`).
- [ ] `BACKEND_URL` menunjuk ke backend yang **bisa dijangkau server web**
      (bukan browser), biasanya `http://api:8000` atau URL internal.
- [ ] Backend di belakang HTTPS juga (bila beda host) agar tidak ada mixed
      content; atau jaga backend hanya di jaringan internal.
- [ ] Build produksi (`npm run build`), bukan `dev`.
- [ ] Health: pastikan `/login` mengembalikan `200`.

---

## 8. Troubleshooting

| Gejala | Sebab / solusi |
|---|---|
| Redirect bolak-balik login ⇄ dashboard | cookie tidak tersimpan: pakai HTTPS, atau set `COOKIE_SECURE=false` untuk http lokal |
| Login berhasil tapi API 401 | `BACKEND_URL` salah / backend mati; cek log server Next |
| `fetch failed` di log | `BACKEND_URL` tidak terjangkau dari **server** web (mis. pakai `127.0.0.1` di dalam container) |
| Halaman tanpa CSS di server standalone | lupa menyalin `.next/static` (Dockerfile sudah menangani ini) |
| Upload CV gagal | backend menolak berkas (kosong/PDF rusak) — lihat pesan `detail` |
| `next build` error tipe | jalankan `npm run typecheck` untuk detail |

---

## 9. Lisensi & tanggung jawab

Untuk pemakaian pribadi dalam mencari kerja. Anda bertanggung jawab mematuhi
Terms of Service tiap portal dan aturan perlindungan data yang berlaku.
