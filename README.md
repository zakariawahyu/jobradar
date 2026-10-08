# JobRadar

Crawler + ranking lowongan kerja Indonesia yang digerakkan oleh CV, dengan
filter jarak dari **Cawang, Jakarta Timur** (radius default 12 km) dan lapisan
anti-`429` yang adaptif.

Crawler-nya dibangun **tanpa dependency baru** — hanya `httpx`,
`beautifulsoup4`, `lxml`, `pyyaml`, dan `rapidfuzz` yang sudah tersedia di
environment ini. Excel ditulis lewat `zipfile` + XML, dashboard lewat
`http.server` (auth, sesi, dan penyimpanan user murni stdlib: `sqlite3` +
`hashlib.pbkdf2_hmac`). Satu-satunya dependency tambahan adalah **`pypdf`**, dan
hanya dipakai dashboard dinamis untuk membaca CV PDF; kalau tidak terpasang,
mode ekstraksi stdlib tetap jalan (lihat bagian 9).

---

## 1. Ringkasan hasil analisis CV

Sumber: `CV_Yunanda_Lesta_S_2026.pdf` → distrukturkan ke `config/profile.yaml`.

| Dimensi | Isi |
|---|---|
| Posisi target utama | Staff Export Import, Shipping Officer, Shipping Administration, Export-Import Admin |
| Posisi sekunder | Freight Forwarding Staff, Documentation Staff (PIB/PEB), Customs Clearance Staff, PPJK/EMKL Staff, Logistics Admin, Billing/SOA Admin |
| Domain industri | Freight forwarding, EMKL/ekspedisi, trading, manufaktur-eksportir, supply chain |
| Hard skill kunci | PIB, PEB, PPJK, HS Code, Bill of Lading (300 BL/bln), Delivery Order, EMKL & trucking, SOA, vendor invoice verification, fund settlement, petty cash, billing |
| Sistem | SAP, ERP, Infor Nexus, e-SPS V14, PEB System, Accurate, Excel |
| Pengalaman | 4+ tahun (Shipping Officer → Staff Export Import) |
| Edukasi | S1 Manajemen Telkom University — Cum Laude, Full Merit Scholarship |
| Constraint | On-site Jakarta, notice period 1 bulan |

**Model ranking** (`config/profile.yaml` → `weights`):

| Komponen | Bobot | Yang diukur |
|---|---:|---|
| `title` | 28% | Kemiripan judul (fuzzy + aturan token) terhadap 28 judul target |
| `skills` | 24% | Cakupan 9 kelompok skill dari CV (kepabeanan, BL/DO, EMKL, adm. ekspor-impor, keuangan, trucking, sistem, koordinasi, bahasa) |
| `sector` | 12% | Sektor perusahaan: forwarder/EMKL tinggi, trading/manufaktur menengah, perbankan/pendidikan rendah |
| `location` | 20% | Jarak haversine ke titik pusat, turun mulus dari 1.0 (≤3 km) ke 0.20 di tepi radius, lalu jatuh cepat ke 0 di luar radius |
| `seniority` | 8% | Level jabatan + tahun pengalaman yang diminta vs 4,2 tahun milik Anda |
| `freshness` | 8% | Umur posting dari kurva di `freshness_curve` |

Beberapa keputusan desain yang penting:

- **Matching skill word-boundary aware.** `erp` tidak cocok ke `enterprise`,
  `do` tidak cocok ke `document`. Substring naif menghasilkan skor palsu.
- **Lokasi kabur diturunkan.** Lokasi seperti `"Jakarta"` dapat confidence 0.55
  dan skornya dikali 0,70 — tetap tampil, tapi tidak menyaingi lowongan yang
  alamatnya spesifik.
- **Kota luar Jabodetabek punya koordinat.** Bandung, Surabaya, dan kota besar
  lain ikut ter-resolve (lihat `MAJOR_CITIES`), jadi jaraknya benar-benar
  dihitung dan otomatis tersaring oleh radius — bukan berakhir `null`.
- **Lokasi tak dikenal tidak lolos radius.** Posting yang lokasinya tidak bisa
  dipetakan dianggap di luar radius (kecuali `work_mode` remote), sehingga
  tidak lagi muncul sebagai hasil utama; tetap tersimpan di section "lowongan
  mentah — di luar filter".
- **Bobot mati dibuang otomatis.** Komponen yang skornya konstan untuk sebuah
  profil (mis. `sector` pada templat multi-user yang sengaja kosong, atau
  `skills` pada CV yang tidak menyebut satu pun skill) tidak lagi menahan
  12–24% bobot secara sia-sia. Bagiannya dibagikan ulang ke komponen yang
  benar-benar membedakan lowongan (`Ranker.effective_weights()`), sehingga
  rentang skor lebih lebar dan bobot yang ditampilkan UI sama dengan yang
  dipakai mesin. Profil pribadi `config/profile.yaml` yang lengkap tidak
  terpengaruh (bobot efektif = bobot terdeklarasi).

---

## 2. Cara pakai

```bash
# 1. Cek portal mana yang hidup (probe tiap endpoint kandidat; -v harus di depan)
python3 -m jobradar -v diagnose

# 2. Crawl + ranking (portal berisiko tinggi tetap OFF)
python3 -m jobradar -v run

# 3. Lihat cakupan area dalam radius 12 km
python3 -m jobradar areas

# 4. Dashboard web lokal (multi-user, dinamis)
python3 -m jobradar serve --open
#    register/login -> unggah CV -> profil -> lokasi & radius -> cek -> crawl
python3 -m jobradar serve --no-auth   # mode single-user lama

# 5. Bangun ulang laporan dari hasil terakhir tanpa crawl lagi
python3 -m jobradar report --top 40

# 6. Kelola cache (cache = penghemat request terbesar setelah rate limit)
python3 -m jobradar cache
python3 -m jobradar cache --clear

# 7. Jalankan test (tanpa jaringan, ~0,2 s)
python3 -m unittest discover -s tests -v
```

`report` memakai `data/out/jobs.json` bila ada. Kalau file itu sudah dihapus,
laporan dibangun ulang dari riwayat lowongan di SQLite — jadi hasil `run`
terakhir tetap bisa dilaporkan tanpa crawl ulang. Dashboard (`serve`) memakai
aturan fallback yang sama.

Opsi `run` yang sering dipakai:

```
--sources kalibrr,glints   batasi portal
--radius 15                ubah radius km
--include-far              jangan buang lowongan di luar radius (tetap skor rendah)
--keywords 8               jumlah keyword per portal (default 5)
--max-pages 3              halaman per keyword per portal
--refresh                  abaikan cache HTTP
--allow-risky              nyalakan LinkedIn & Indeed (baca bagian 6 dulu)
--min-score 45             buang lowongan berskor rendah
--top 25                   jumlah rekomendasi di konsol
--enrich 20                ambil halaman detail 20 lowongan teratas yang
                           deskripsinya masih tipis, lalu skor ulang
                           (CLI: default 0 = mati; di web/dashboard: default ON)
```

Output di `data/out/`: `jobs.csv`, `jobs.xlsx`, `laporan.md`, `jobs.json`.

---

## 3. Arsitektur

```
config/
  profile.yaml          profil pribadi untuk pemakaian CLI single-user
  profile.template.yaml templat generik (kosakata umum, tanpa identitas) untuk
                        ekstraksi CV tiap user di platform
  sources.yaml          portal, endpoint kandidat, selector, dan batas kesopanan

data/
  users.db              akun + sesi dashboard (SQLite)
  users/<id>/           workspace per user: profile.yaml, sources.yaml (path
                        ditulis ulang), jobradar.sqlite3, out/jobs.json

jobradar/
  cli.py                run | diagnose | report | areas | cache | serve
  users.py              UserStore (pbkdf2 + sesi cookie) & Workspace per user
  cvparse.py            PDF → teks (pypdf, fallback stdlib) + draft profil + validasi
  preflight.py          checklist per langkah (lokal + probe portal opsional)
  pipeline.py           fetch → dedupe lintas portal → geocode → skor → filter → rank
  scoring.py            mesin ranking 6 komponen yang bisa dijelaskan
  geo.py                haversine + resolver lokasi
  gazetteer.py          ~180 area Jabodetabek dengan koordinat (offline, tanpa API key)
  models.py             Job + SourceReport
  cache.py              SQLite: cache HTTP + state endpoint + riwayat lowongan
  xlsx.py               penulis .xlsx dari stdlib (zip + XML)
  report.py             CSV / XLSX / Markdown / JSON + ringkasan konsol
  dashboard.py          server dashboard stdlib
  static/index.html     UI filter & sortir (client-side)
  http/
    limiter.py          ★ token bucket adaptif + circuit breaker per domain
    client.py           ★ session per portal: cache, retry, rotasi identitas
    ua.py               pool User-Agent + header Sec-CH-UA yang konsisten
    proxies.py          pool proxy opsional, sadar kesehatan, default OFF
  sources/
    base.py             kontrak adapter + pagination + konstruksi Job + enrich()
    extract.py          penjalanan JSON path, selector CSS, payload __NEXT_DATA__
    detail.py           ekstraksi deskripsi dari halaman detail (--enrich N)
    generic.py          engine json | html | nextdata
```

### Kenapa adapter berbasis konfigurasi

Delapan portal itu punya delapan bentuk API yang tidak terdokumentasi dan
berubah tanpa pemberitahuan. Daripada menulis delapan kelas yang harus
diperbaiki di kode setiap kali portal berubah, satu engine generik membaca
**daftar endpoint kandidat** dan **daftar JSON path kandidat** dari
`sources.yaml`, lalu:

1. memprobe kandidat dengan **satu** request murah,
2. mengunci kandidat pertama yang benar-benar mengembalikan record,
3. menyimpannya di tabel `source_state` supaya run berikutnya tidak memprobe lagi,
4. kalau semua JSON path kandidat salah, **menemukan array lowongan secara
   struktural** (cari list of dict yang punya kunci mirip `title`).

Kalau portal berubah, yang diperbaiki adalah YAML — bukan Python.

---

## 4. Lapisan anti-429

Ini jawaban langsung untuk kebutuhan "tanpa kena limit 429". Tujuh mekanisme,
berurutan dari yang paling berpengaruh:

| # | Mekanisme | Di mana | Efek |
|---|---|---|---|
| 1 | **Jeda adaptif per domain** | `http/limiter.py` | Jeda dasar 3,5–20 s per portal + jitter acak. Saat kena 429, jeda domain itu **langsung 2×**; setelah sukses berturut-turut turun geometris (×0,8) sampai kembali ke dasar. Portal yang sehat kembali cepat, portal yang sedang marah dijauhi sendiri. |
| 2 | **Cache response SQLite** | `cache.py` | Re-run saat development tidak menyentuh server sama sekali. Response 429/403/503 **sengaja tidak di-cache** supaya run berikutnya tetap mencoba. Ini penghemat request terbesar setelah rate limit. |
| 3 | **Hormati `Retry-After`** | `http/client.py` | Kalau server bilang "coba lagi 120 detik", kita diam 138 detik (dikali 1,15 sebagai margin), bukan langsung menembak. |
| 4 | **Bahasa header konsisten** | `http/ua.py` | `User-Agent` dirotasi **beserta** `Sec-CH-UA`, `Sec-CH-UA-Platform`, `Sec-Fetch-*`, `Accept-Language: id-ID` yang cocok. Header yang tidak konsisten adalah alasan termurah bagi situs menolak Anda. |
| 5 | **Circuit breaker** | `http/limiter.py` | Setelah 3–4 kegagalan keras berturut-turut, domain itu dimatikan selama cooldown (3–10 menit) dan dilewati — bukan menggantungkan seluruh run. |
| 6 | **Satu sesi per portal** | `http/client.py` | Cookie jar dan identitas terpisah per portal, `concurrency: 1` secara default. Tidak ada request paralel ke domain yang sama. |
| 7 | **Pool proxy opsional** | `http/proxies.py` | Default **OFF**. Sadar kesehatan, sadar kooldown, kredensial dimask di log. |

Yang secara jujur **tidak** bisa dijamin: LinkedIn dan Indeed mengembalikan
403/429 bahkan di request pertama dari IP baru, terlepas dari desain di atas.
Karena itu keduanya `enabled: false`.

---

## 5. Status verifikasi

| Item | Status | Bukti |
|---|---|---|
| Semua modul compile | ✅ | `python3 -m compileall jobradar` bersih |
| Config load + validasi | ✅ | 9 portal terbaca, 6 aktif, 3 OFF |
| Resolusi lokasi | ✅ | 11 sampel: Tebet 2,2 km · Cawang 0,0 km · Kuningan 4,6 km · MT Haryono 0,9 km · Pasar Minggu 5,3 km · Cikarang 31,6 km (di luar radius, benar) |
| Mesin scoring | ✅ | Lowongan cocok → 97,5; Sales Executive & Manager Logistik turun sesuai desain |
| Penulis `.xlsx` | ✅ | 3 sheet, semua part XML well-formed, terbaca sebagai zip valid |
| CSV / Markdown | ✅ | `data/out/jobs.csv`, `data/out/laporan.md` |
| Dashboard | ✅ | diuji lewat HTTP: `/` 200 text/html, `/api/health`, `/api/jobs`, route tak dikenal 404; otomatis memakai riwayat SQLite bila `jobs.json` belum ada |
| Dashboard dinamis | ✅ | diuji lewat HTTP: register/login → `401` sebelum login, unggah CV asli (`CV_...pdf` → 4.876 karakter), simpan profil, geocode Tebet, pratinjau 92 area, preflight `ok` dengan 6 portal |
| Test otomatis | ✅ | 255 test lulus — `python3 -m unittest discover -s tests` |
| Audit QA (level, work mode, HTTP client, guard JWT) | ✅ | 4 modul diperiksa, 5 temuan diperbaiki dengan test yang gagal sebelum perbaikan (plus 2 regresi dari perbaikan level yang ikut ditutup) — lihat tabel bug di 7 |
| `diagnose` live | ✅ | 9 portal diprobe ke endpoint asli: 8 hidup, 1 butuh kuota — lihat bagian 7 |

---

## 6. Catatan legal — baca sebelum `--allow-risky`

- **LinkedIn** melarang crawling pada ToS-nya dan mendeteksi bot paling agresif
  di daftar ini. Scraping bisa berujung pembatasan akun.
- **Indeed** memakai Cloudflare dan sudah menutup Publisher API-nya.
- **JobStreet/SEEK** memakai API internal dengan proteksi; endpoint bisa berubah.
- Portal sisanya (Kalibrr, Dealls, Glints, Tech in Asia, Talentics) tidak
  memblokir sekeras itu, tapi tetap **tidak mendokumentasikan** API-nya.

Untuk data LinkedIn/Indeed, jalur yang saya sarankan adalah **aggregator resmi**
yang sudah dikonfigurasi sebagai sumber `jsearch`:

```bash
export JOBRADAR_RAPIDAPI_KEY="kunci-anda"
python3 -m jobradar run --sources jsearch
```

Sumber itu **aktif otomatis** begitu environment variable-nya ada. Ini legal,
tidak berisiko ban, dan memberi cakupan LinkedIn/Indeed/Glassdoor.

Untuk portal yang dikonfigurasi `enabled: true`, harap tetap gunakan
`--keywords` dan `--max-pages` secukupnya. Batas sopan yang wajar: jangan lebih
dari ~50 request per portal per hari.

---

## 7. Status pekerjaan lanjutan

### Sudah selesai

**Test otomatis — 255 test (plus 33 test backend), tanpa jaringan.**

```bash
python3 -m unittest discover -s tests -v
```

| Berkas | Yang dijamin |
|---|---|
| `tests/test_textutil.py` | normalisasi, `strip_html`, parsing umur posting (termasuk ISO dengan sufiks `Z`), deteksi pengalaman & work mode (`WFH 2 hari, WFO 3 hari` → hybrid, `kerja dari rumah` → remote) |
| `tests/test_geo.py` | haversine, resolver lokasi (kecamatan menang atas kota kabur), `annotate_distance`, cakupan radius |
| `tests/test_scoring.py` | `term_hit` word-boundary (`erp` vs `enterprise`, `do` vs `document`), batas tiap komponen, penalti judul yang di-exclude, normalisasi bobot, `effective_weights()` (bobot `sector`/`skills`/`title` yang mati dibuang lalu dinormalisasi ulang), pencocokan level: `Internal Audit` bukan magang, `General Manager` bukan `Manager` biasa, `Chief Operating Officer` bukan `officer` biasa |
| `tests/test_limiter.py` | 429 → jeda 2×, `Retry-After`, peluruhan saat sukses, circuit breaker, penjadwalan slot berikutnya |
| `tests/test_extract.py` | `dig`, `discover_item_path`, `first_key`, `maybe_json`, payload `__NEXT_DATA__`, selector CSS, penolakan daftar feature-flag/filter, `item_paths` terkonfigurasi menang atas pencarian struktural |
| `tests/test_xlsx.py` | semua part XML well-formed, escaping karakter khusus, autofilter, sanitasi nama sheet |
| `tests/test_config.py` | load config, ekspansi `${ENV}`, pemilihan portal (risky / `requires_env`) |
| `tests/test_pipeline.py` | dedupe lintas portal + pengisian field kosong, `select_sources`, `run_pipeline` penuh dengan adapter palsu, fallback laporan dari SQLite |
| `tests/test_ua.py` | `Accept-Encoding` hanya mengiklankan encoding yang bisa didekode |
| `tests/test_sources.py` | `parse_page()` tidak menghabiskan kunci dedupe instansi; token `url_template` (termasuk path bertitik); warm-up CSRF sekali saja dan diulang di tiap request API |
| `tests/test_client.py` | kunci cache HTTP memisahkan dua request POST yang hanya beda body; response hasil cache tetap melaporkan URL aslinya (bukan kunci cache); `503` diperlakukan sebagai throttle dan menghormati `Retry-After` |
| `tests/test_dashboard.py` | route `/`, `/api/jobs`, `/api/health`; fallback payload ke riwayat SQLite; state kosong tidak error; alur auth/wizard lewat HTTP (register → `401` saat belum login → unggah CV → simpan profil → lokasi → preflight → status crawl); worker latar belakang menulis laporan, melaporkan error, dan memakai `DEFAULT_ENRICH` saat opsi `enrich` tidak dikirim; ganti profil/ganti lokasi mengosongkan riwayat lowongan + `out/jobs.json`, sedangkan simpan ulang profil yang sama tidak menghapus hasil |
| `tests/test_users.py` | hash `pbkdf2` (salt beda tiap panggilan, hash rusak ditolak), `UserStore` (email duplikat, password pendek, sesi hidup/mati/kedaluwarsa), `Workspace` (seed profil, path per-user ditulis ulang, round-trip profil) |
| `tests/test_cvparse.py` | ekstraksi teks (teks biasa lolos, input kosong/PDF rusak error, koreksi offset font subset), draft profil dari CV, fallback ke template, validasi profil, heuristik anti-salah-baca (header CV bukan nama, label/gelar dilepas, rentang tahun tak dihitung ganda, baris kontak bukan headline, headline dari baris peran, judul cocok tanpa urutan kata, keyword dipimpin judul) |
| `tests/test_preflight.py` | checklist sehat `ok`, tanpa portal aktif `fail`, profil kurang `fail`, radius tanpa area `warn`, ringkasan probe live |
| `tests/test_report.py` | label status portal: `ok` hanya bila ada lowongan, `gagal` hanya untuk blokir/error, sisanya `kosong` |
| `tests/test_enrich.py` | `extract_description` (selector CSS, JSON embedded + pemilihan `record_id`, fallback `<meta>`, input kosong), `BaseSource.enrich` (isi deskripsi + refresh `work_mode`, tidak menimpa deskripsi yang lebih panjang, lewati tanpa URL, error HTTP tidak melempar), dan `run_pipeline(enrich=N)` (skor `skills` naik setelah enrich, tanpa `enrich` tidak ada fetch detail) |

**Bug yang ditemukan test dan sudah diperbaiki.**

| Bug | Dampak | Perbaikan |
|---|---|---|
| `parse_age_days` menurunkan huruf sebelum menormalkan sufiks `Z` | timestamp ISO (`2026-01-01T00:00:00Z`) gagal di-parse → skor freshness selalu netral 0,5 | `_parse_absolute()` menormalkan `Z`/`z` ke `+00:00` |
| `extract_embedded_payloads` mem-parse `__NEXT_DATA__` dua kali | payload yang sama dipindai dua kali per halaman | rentang script `__NEXT_DATA__`/state ditandai, pass `application/json` melewatinya |
| `Session.rotate_identity()` hanya mengganti User-Agent | cookie bot-wall tetap terpakai, padahal docstring mengklaim cookie ikut dibuang | cookie jar dibersihkan saat identitas dirotasi |
| fallback `textutil` tanpa `rapidfuzz` mengalikan skor 0–100 dengan 100 | skor kemiripan palsu saat rapidfuzz tidak terpasang | fallback dibuat konsisten 0–100 |
| `freshness_curve` mengikuti urutan YAML | kurva yang tidak terurut membalik skor kesegaran | kurva diurutkan di `Profile.from_dict()` |
| `report` berhenti kalau `jobs.json` tidak ada | perintah yang didokumentasikan tidak jalan | fallback ke riwayat job di SQLite |
| `report.py::_profile_years()` selalu `0.0`, parameternya tidak terpakai | kode mati yang menyesatkan | dihapus |
| `Accept-Encoding` mengiklankan `br` tanpa decoder Brotli terpasang | httpx mengembalikan byte Brotli mentah sebagai teks → Kalibrr, Glints, Talentics, Indeed selalu 0 item padahal HTTP 200 | `ua.py` hanya mengiklankan encoding yang bisa didekode (`gzip, deflate`; `br`/`zstd` bila paketnya ada) |
| `parse_page()` memanggil `dedupe()` pada jalur embedded, lalu `fetch()` memanggilnya lagi | kunci sudah tercatat di `_seen`, pass kedua membuang semua → **semua portal engine `nextdata`/`html` selalu 0 job** | dedupe dilakukan sekali saja, di `fetch()` |
| pencarian struktural menganggap daftar feature-flag/filter sebagai lowongan | Glints melaporkan 22 feature-flag lalu 20 `hierarchicalLocations` sebagai "job" | `looks_like_job_list` menuntut field job nyata; cabang `feature/flag/filter/…` dilewati |
| pencarian struktural hanya menembus 7 level kedalaman | array job Dealls ada di `dehydratedState.queries[0].state.data.pages[0].docs` (level 8+) → tidak pernah ditemukan, portal selalu 0 | `find_jobs_in_html()` mencoba `item_paths` terkonfigurasi lebih dulu, discovery jadi cadangan |
| kunci cache HTTP mengabaikan body POST | Tech in Asia menaruh keyword di body Algolia, jadi keyword ke-2 dst. dilayani response kosong keyword ke-1 → portal selalu 0 job | kunci cache menyertakan `json_body`/`data` |
| `diagnose` hanya memprobe keyword pertama | portal yang endpointnya hidup tapi keyword pertamanya tidak cocok (Tech in Asia, Talentics) dilaporkan "mati" | `diagnose` menyapu seluruh keyword sampai ada hasil, lalu menampilkan keyword yang berhasil |
| Portal bergantung data yang dirender klien tanpa jalur JSON | Dealls/Tech in Asia/Talentics selalu 0 item | mesin `nextdata` + Algolia + warm-up sesi/CSRF — lihat bagian 7A |
| laporan menandai portal tanpa hasil sebagai "gagal" | Tech in Asia tampak rusak padahal endpointnya sehat dan hanya tidak punya lowongan yang cocok | `status_label()`: `gagal` khusus blokir/error transport, selain itu `kosong` disertai alasan |
| `cvparse._guess_name` menerima baris boilerplate | `"Curriculum Vitae"` / `"Professional Summary"` (baris kapital 2–4 kata pertama) jadi nama kandidat; profil dapat nama palsu, validator lolos, laporan salah header | baris yang kata-katanya ada di daftar boilerplate (`curriculum`, `summary`, `experience`, `education`, `skills`, …), berakhir `:`, mengandung `|`, atau mengandung digit/`@` dilewati |
| `cvparse._guess_years` menjumlahkan rentang tahun mentah | dua peran yang tumpang tindih (2019–2025 dan 2020–2022) terhitung 8 tahun, bukan 6; `years_experience` membengkak → skor `seniority` dan label level salah | rentang digabung dulu (`_merge_year_spans`), irisan hanya dihitung sekali |
| `cvparse._guess_headline` menerima baris kontak | baris `"Jakarta \| email \| 0812…"` jadi headline — teks yang ditampilkan ke user salah | baris dengan digit/`@`/URL atau lebih dari 4 segmen dilewati |
| `cvparse._guess_languages` mengabaikan `fallback_to_template` | CV tanpa bagian bahasa tetap mewarisi `English (professional)` dari templat di alur multi-user, melanggar janji isolasi "tidak mewarisi data templat" | fallback dihormati (`_guess_languages(..., fallback=...)`); parameter sama juga diterapkan ke `work_modes` |
| `cvparse._guess_keywords` menaruh term skill sebelum judul | keyword pencarian portal dipenuhi token generik (`word`, `api`) alih-alih judul target/`freight forwarding` | judul primary/secondary dulu, lalu term skill multi-kata, baru token tunggal |
| judul target hanya cocok bila frasa persis | CV yang menulis "Export Import Staff" tidak cocok ke target "staff export import"; hasil `titles_primary` jadi kasar/ sedikit | `_title_matches` mencocokkan tanpa urutan (semua token signifikan ada) — CV asli naik dari 3 → 5 judul utama dan 8 judul sekunder |
| `cvparse._guess_name` menolak nama berlabel/bergelar | `Nama: Budi Santoso` jadi `"Nama: Budi Santoso"`; nama bergelar `Ir. … S.T.` ikut terbawa atau ditolak; nama 5 kata ditolak | label (`Nama:`/`Name:`) dibuang, honorifik (`Ir.`, `Hj.`) dan gelar beritik (`S.T.`, `M.Sc.`) dilepas, batas dilonggarkan ke 5 kata, pemindaian 15 baris |
| `cvparse._guess_headline` hanya menerima baris ber-`\|` | CV tanpa pemisah `\|` selalu kehilangan headline (medan wajib → wizard memblokir) | fallback baru: baris di dekat nama yang memuat kata peran (`officer`, `staff`, `logistik`, …) dan bukan header bagian/kontak |
| pencocokan skill menerima token tunggal yang ambigu | CV logistik yang menyebut lokasi "Central Java" tetap mendapat kelompok **"Rekayasa perangkat lunak"** walau tidak ada satu pun skill pemrograman; `api` (kata Indonesia untuk api kebakaran) juga memicu kelompok yang sama | `_AMBIGUOUS_TERMS` (`java`, `api`, `node`, `react`, `spring`, …) tidak lagi membuat kelompok sendirian — harus ada term tegas lain di kelompok yang sama atau dua term ambigu sekaligus |
| `dashboard._upload_cv` memakai `config/profile.yaml` (profil pribadi) sebagai templat CV **dengan fallback aktif** | setelah profil tersimpan, mengunggah CV lain yang tidak cocok apa pun tetap menampilkan seluruh kelompok skill lama (`Dokumen kepabeanan`, `Bill of Lading & Delivery Order`, …) di wizard — "kelompok skill masih ada data lama" | templat netral `profile.template.yaml` didahulukan (fallback ke `profile.yaml` untuk config lama) dan `draft_profile(..., fallback_to_template=False)`, jadi skill/judul/keyword draft selalu berasal dari CV yang baru — sama seperti alur backend |
| hasil crawl nyampur dua profil (backend) | `job_postings` menyimpan skor per `(user_id, job_id)` dan tidak pernah dihapus, jadi setelah menyimpan profil kandidat lain lowongan **kandidat pertama tetap muncul** dengan skornya yang lama — daftar mencampur dua orang | `PUT /profile` dan `POST /location` menghapus posting user itu ketika profil/pusatnya benar-benar berubah (`clear_postings`), jadi skor hanya pernah berasal dari profil yang menghasilkannya; simpan ulang yang identik tetap mempertahankan hasil |
| hasil crawl nyampur dua profil (dashboard stdlib) | riwayat SQLite per user dan `out/jobs.json` dari profil lama dibiarkan, sedangkan `_result_from_store` menempelkan bobot profil **baru** ke lowongan lama | `Store.purge_jobs()` baru; `_save_profile`/`_save_location` mengosongkan riwayat + `out/jobs.json` saat profil berubah, dan tidak menyentuhnya saat profil sama |
| `cache --purge-jobs` menulis lewat `store._conn` (API privat) | maintenance bergantung pada detail internal cache; mudah rusak saat skema berubah | diganti `Store.purge_jobs()` (publik) dan melaporkan jumlah baris yang dihapus |
| pesan hasil kosong menyuruh menjalankan CLI di mode multi-user | setelah mengganti profil (atau di akun baru), tab hasil menampilkan “Jalankan `python -m jobradar run`” — perintah itu menulis ke `config/`, bukan ke workspace user, jadi tidak akan pernah mengisi hasilnya | `_empty_payload(..., wizard=True)` dipakai pada alur multi-user: pesannya mengarahkan ke langkah 5 wizard |
| crawl bisa berjalan dengan profil lama di web | tab Hasil memakai daftar lama (`if (!jobs) loadJobs()`) sehingga hasil yang sudah dibatalkan server tetap tampil; dan menekan “mulai crawl” setelah mengunggah CV baru bisa mengirim crawl dengan **profil tersimpan yang lama** | tab Hasil selalu me-refresh; `startCrawl` menyimpan draft profil dulu (`PUT /profile`) sebelum `POST /crawls` |
| `seniority_score` mencocokkan sinyal sebagai substring dan urutannya generic-dulu | `Internal Audit Staff` kena penalti **magang** (0,20) hanya karena kata "intern" ada di dalam "Internal"; `General Manager` memakai bobot `manager` (0,40) karena entri generic dicocokkan lebih dulu, sehingga jabatan paling senior justru hilang | pencocokan sadar batas kata (`term_hit`, plus bentuk jamak `Data Analysts`/`Assistant Managers`), sinyal diurutkan paling spesifik dulu (`_SENIORITY_BY_LENGTH`), frasa C-level (`chief operating officer`, `ceo`, …) ditambahkan agar tidak jatuh ke "officer", dan kata fungsi (`admin`/`administrasi`/`administrator`) hanya dipakai bila judul tidak menyebut kata level sama sekali — `Manager Administrasi` tetap manager |
| `detect_work_mode` mengambil mode dari token yang muncul lebih dulu | iklan "3 hari WFO, 2 hari WFH" terbaca **remote** (bukan hybrid); frasa Indonesia "kerja dari rumah" tidak dikenali sama sekali → posting remote tanpa lokasi yang bisa di-resolve ikut **dibuang** dari radius | aturan baru: token hybrid/manifestasi campuran (remote **dan** onsite) → hybrid, plus token Indonesia (`kerja dari rumah`, `bekerja dari rumah`, `dari kantor`) |
| backend menerima `JWT_SECRET` default yang publik saat `DATABASE_URL` bukan SQLite | secret default ada di repo, jadi siapa pun bisa menempa bearer token untuk user id mana pun pada deployment yang lupa mengekspor `JWT_SECRET` | `Settings` menolak start (`model_validator`) bila secret masih default dan database bukan SQLite; SQLite lokal (alur dev yang didokumentasikan) tetap jalan |
| response dari cache melaporkan kunci cache sebagai `url` | re-run yang dilayani cache menampilkan "`GET https://portal...`" sebagai endpoint di laporan/`diagnose` | `Response.url` pada cache hit memakai URL request asli, bukan kunci `"METHOD url"` |
| `503` tidak diperlakukan sebagai throttle | `THROTTLE_STATUS` memuat 503, tetapi cabang kode hanya menangani 429/999, jadi `Retry-After` dari portal yang overload diabaikan dan delay hanya naik 1,5× | cabang memakai `THROTTLE_STATUS`, sehingga 503 menaikkan delay 2× (atau sesuai `Retry-After`) seperti 429 |
| `url_template` salah field untuk tiga portal | Kalibrr menautkan ke halaman perusahaan (`/c/<slug>/jobs`), Glints dan JobStreet ke `/.../jobs/` kosong → link di dashboard/report tidak membuka lowongan yang dimaksud | Kalibrr `{company.code}/jobs/{id}/{slug}`, Glints `{title_slug}/{id}` (token `title_slug` baru: slug dari judul), JobStreet `/id/job/{id}`; `field_keys` JobStreet juga menambah lokasi/gaji/tanggal/tipe |

Optimisasi kecil: `load_config` dulu membaca `sources.yaml` dua kali (kini sekali),
dan `report` sekarang menerima `--config-dir` untuk jalur fallback-nya.

### Belum selesai

#### A. Verifikasi endpoint portal — sudah dijalankan (live)

`python3 -m jobradar -v diagnose --all` dijalankan ke endpoint asli pada
2026-09-30. Hasil apa adanya:

| Portal | HTTP | Item | Status | Catatan |
|---|---|---|---|---|
| Kalibrr | 200 | 13 | ✅ hidup | `/kjs/job_board/search` (`json:jobs`) |
| JobStreet | 200 | 20 | ✅ hidup | API v5 houston (`json:data`) |
| Glints | 200 | 4 | ✅ hidup | `props.pageProps.initialJobs.jobsInPage` |
| LinkedIn (OFF) | 200 | 10 | ✅ hidup | fragmen guest; pakai `--allow-risky` |
| Indeed (OFF) | 200 | 16 | ✅ hidup | HTML hasil pencarian |
| **Dealls** | 200 | 1–18 | ✅ hidup | `/loker?search=` → `dehydratedState.queries[0].state.data.pages[0].docs` |
| **Tech in Asia** | 200 | 13 | ✅ hidup | Algolia index `job_postings` (`json:hits`) |
| **Talentics** | 200 | 10–20 | ✅ hidup | `/ajaxs/jobs` + warm-up cookie/CSRF (`json:data`) |
| JSearch | 401/429 | 0 | ⛔ kuota | butuh `JOBRADAR_RAPIDAPI_KEY` dengan kuota |

Tiga portal yang tadinya mati kini jalan, dan **seluruh 9 portal** kecuali JSearch
melaporkan `OK` pada `diagnose --all`:

```bash
python3 -m jobradar diagnose --all
```

Perbaikan per portal:

- **Dealls** — API lama `/api/v1/job-vacancies` sudah 404 dan `api.dealls.com`
  tidak resolve. Ternyata `/loker` adalah halaman Next.js yang menyertakan
  seluruh halaman pertama hasil pencarian di `__NEXT_DATA__` (state react-query),
  lengkap dengan `role`, `company.name`, `company.slug`, `city.name`,
  `publishedAt`, `employmentTypes`. Sumber kini `engine: nextdata` dengan
  `?search=<keyword>` dan `item_paths` eksplisit; URL lowongan mengikuti pola
  asli situs, `/loker/<slug>~<slug-perusahaan>`.
- **Tech in Asia** — halaman `/jobs/search` hanya kerangka SPA, dan gateway
  `/habitat/gateway/api/*` menolak semua route pencarian dengan 404. Kredensial
  Algolia-nya terbaca di bundle publik (`app.js`): `appId 219WX3MPV4`, search-only
  key, dan index `job_postings`. Kini `engine: json` dengan POST ke endpoint
  Algolia dan template URL `/jobs/{objectID}`.
- **Talentics** — host benar `jobs.talentics.id` (bukan `talentics.id`), tetapi
  `/ajaxs/jobs` butuh cookie sesi **dan** token CSRF dari halaman `/jobs`
  (tanpa itu: 401 `{"message":"Unauthorized"}`). Blok `warmup` baru mengambil
  halaman itu sekali per run, menyalin `<meta name="csrf-token">` menjadi header
  `X-CSRF-TOKEN`, dan cookie-nya dipakai ulang lewat `Session` yang sama.

Fitur mesin yang ditambahkan supaya ketiganya bisa dikonfigurasi:

- `warmup:` per portal (URL pemanasan + `csrf_meta` + `csrf_header` +
  `extra_headers`) — generik, tidak ada kode khusus portal.
- `url_template` kini menyelesaikan token apa pun dari record lewat jalur
  bertitik (`{slug}~{company.slug}`, `{organization.slug}/{slug}`,
  `{objectID}`), bukan cuma `{slug}`/`{id}`/`{url}`.
- `item_paths` yang dikonfigurasi dihormati oleh mesin `nextdata`/`html`, tidak
  hanya oleh mesin `json`.

Perbaikan yang lahir dari diagnosis ini:

- **Brotli tidak didekode.** `Accept-Encoding` mengiklankan `br`, padahal paket
  decoder-nya tidak terpasang, sehingga Kalibrr, Glints, Talentics, dan Indeed
  mengembalikan byte Brotli mentah → semua 0 item. Kini hanya encoding yang
  benar-benar bisa didekode yang diiklankan.
- **`parse_page` + `fetch` melakukan dedupe dua kali**, sehingga portal engine
  `nextdata`/`html` selalu pulang dengan 0 job. Dedupe kini sekali saja.
- **False positive Glints.** Pencarian struktural sempat mengembalikan 22
  feature-flag lalu 20 `hierarchicalLocations` sebagai "lowongan"; kini payload
  config/filter ditolak dan path job sebenarnya yang dipakai.

Verifikasi end-to-end:

```bash
python3 -m jobradar run --sources kalibrr,glints,jobstreet --keywords 1 --max-pages 1
python3 -m jobradar run --sources dealls,techinasia,talentics --keywords 8 --max-pages 1
```

Perintah pertama menghasilkan 37 lowongan mentah (Kalibrr 13, Glints 4,
JobStreet 20) dan rekomendasi relevan (Export Import Staff, PPJK & Kepabeanan,
dll). Perintah kedua kini menghasilkan 52 lowongan mentah (Dealls 18, Tech in
Asia 14, Talentics 20) → 51 unik → 35 lolos filter radius.

Menjalankan seluruh portal aktif dengan keyword default:

```bash
python3 -m jobradar run --keywords 5 --max-pages 1
```

menghasilkan 135 lowongan mentah → 133 unik → 118 lolos filter
(Kalibrr 38, Dealls 18, Glints 4, Talentics 20, JobStreet 55). Tech in Asia
muncul sebagai `kosong`, bukan `gagal`: endpointnya sehat, hanya saja kelima
keyword pertama profil tidak punya padanan di indeks tech-nya.

Dua catatan jujur soal portal yang baru diperbaiki:

- **Kata kunci itu harfiah.** `search`/`query` di ketiga portal mencari frasa apa
  adanya. `export import` mengembalikan 0 di Tech in Asia, sementara `logistik`
  mengembalikan 13. `--keywords 8` (semua kata kunci profil) lebih produktif
  daripada default 5 untuk portal-portal ini.
- **Cakupan Tech in Asia tipis untuk CV ini.** Indeksnya tech-heavy: pencarian
  judul (`restrictSearchableAttributes=title`) untuk seluruh kata kunci profil
  menghasilkan nol; yang ada hanyalah kecocokan pada nama perusahaan/deskripsi
  (karena itu muncul deretan lowongan Deliveree). Bila Anda lebih memilih
  presisi daripada cakupan, tambahkan
  `&restrictSearchableAttributes=title` ke `params` endpoint Algolia di
  `config/sources.yaml`.

Untuk portal baru yang ternyata juga SPA, **prosedur 5 menit** tetap berlaku:

1. Buka portal di Chrome, tekan F12 → tab **Network** → filter **Fetch/XHR**.
2. Cari request yang mengembalikan daftar lowongan.
3. Catat URL, query param, dan nama header khusus.
4. Tempel sebagai kandidat **paling atas** di `config/sources.yaml`.
5. Verifikasi: `python3 -m jobradar -v diagnose --sources <id>`
   (flag `-v` harus **sebelum** subcommand).

#### C. Peningkatan kualitas ranking (prioritas 3)

- **Enrichment halaman detail — aktif secara default di web dan dashboard.**
  Deskripsi lowongan sering kosong karena halaman daftar tidak memuatnya (Glints
  kosong, JobStreet hanya teaser), sehingga skor `skills` dan `sector` hanya
  menilai judul. Pass ini mengambil halaman detail N lowongan teratas yang
  deskripsinya masih tipis (di dalam radius), mengisi deskripsinya lewat
  `jobradar/sources/detail.py` (selector CSS → JSON embedded → `<meta>`, dengan
  `record_id` untuk memilih record yang benar), menghitung ulang field turunan
  (`years_required`, `work_mode`), lalu **menjalankan ulang penilaian** sebelum
  filter dan ranking. Sesi HTTP yang sama dipakai, jadi identitas dan cookie
  tetap konsisten dan jeda sopan per domain tetap berlaku. Blok `detail:` per
  portal di `config/sources.yaml` bersifat opsional (default generik sudah
  menangani sebagian besar portal).
  - **Web & dashboard:** field "Perbaiki deskripsi (N lowongan teratas)" di
    langkah 5, nilai awal **20**. Kalau opsi ini tidak dikirim sama sekali
    (panggilan API langsung), `jobradar.pipeline.DEFAULT_ENRICH` (20) yang
    dipakai; kirim `0` untuk mematikannya.
  - **CLI:** tetap opt-in — `run --enrich N` (default 0 = mati), supaya crawl
    dari terminal tidak menambah request tanpa diminta.
- **Kalibrasi bobot.** Setelah ada 50–100 lowongan nyata, bandingkan
  `laporan.md` dengan penilaian manual Anda, lalu sesuaikan `weights` di
  `config/profile.yaml`. Bisa dicoba lebih dulu dengan `--min-score 45`.
- **Perluas gazetteer** kalau banyak lokasi muncul sebagai "tidak dikenali"
  (lihat flag `lokasi kabur` di output). Titik tambahan ditaruh di
  `jobradar/gazetteer.py`.

#### D. Sisa kecil

- Auto-open dashboard sudah ada (`serve --open`); yang sudah diverifikasi lewat
  HTTP adalah route dan payload-nya, bukan render di browser — silakan cek
  tampilannya sekali dengan `python3 -m jobradar serve --open`.
- Dashboard kini memakai `data/out/jobs.json` bila ada, dan **jatuh ke riwayat
  job di SQLite** kalau file itu belum ada/dihapus — jadi ia tidak lagi menampilkan
  halaman kosong setelah `run --no-reports`.

---

## 8. Titik pusat & cakupan radius

Pusat: **Cawang** (`-6.2430, 106.8680`). Secara administratif Cawang ada di
Jakarta Timur, tetapi berbatasan langsung dengan Jakarta Selatan. Radius 12 km
mencakup:

| Jarak | Area |
|---|---|
| 0–3 km | Cawang, MT Haryono, Tebet, Kalibata, Pancoran, Jatinegara |
| 3–6 km | Kuningan, Setiabudi, Casablanca, Kramat Jati, Pasar Minggu, Otista, Cipinang, Halim, Makasar |
| 6–9 km | Sudirman, SCBD, Senayan, Menteng, Cempaka Putih, Pulogadung, Duren Sawit, Rawamangun, Cilandak, Kemayoran |
| 9–12 km | Matraman, Sunter, Kelapa Gading, Grogol, Tomang, Kalideres, Pondok Indah, Lebak Bulus, Ciracas, Cipayung |

Di luar radius (tetap terdeteksi, skornya jatuh): Cikarang 31,6 km, Bandara
Soekarno-Hatta 26,8 km, Bekasi, Depok, Tangerang, BSD.

Cek daftar lengkap kapan saja:

```bash
python3 -m jobradar areas --limit 60
```

---

## 9. Dashboard dinamis (login → upload CV → profil → lokasi → cek → crawl)

`python3 -m jobradar serve` menjalankan dashboard **multi-user**. Setiap user
punya akun, profil, cache, dan hasil crawl sendiri:

| Langkah | Endpoint | Yang terjadi |
|---|---|---|
| Akun | `POST /api/register`, `POST /api/login`, `POST /api/logout` | password di-hash `pbkdf2_hmac` (200k iterasi, salt acak); sesi disimpan di `data/users.db` dan dikirim sebagai cookie `jr_session` (HttpOnly, SameSite=Lax, 30 hari) |
| 1. Unggah CV | `POST /api/cv` (raw PDF/teks) | teks diekstrak (`pypdf`; fallback stdlib), lalu dipetakan ke draft profil |
| 2. Profil | `POST /api/profile` | draft diedit & disimpan sebagai `data/users/<id>/profile.yaml` |
| 3. Lokasi & radius | `POST /api/location`, `GET /api/areas` | nama area di-geocode lewat gazetteer offline; daftar area dalam radius dipratinjau |
| 4. Cek data | `POST /api/preflight` | checklist: profil lengkap, area dalam radius, portal aktif, penyimpanan; opsi probe portal (1 request/portal) |
| 5. Crawl | `POST /api/run`, `GET /api/run` | `run_pipeline` berjalan di thread latar belakang; UI memantau status lalu menampilkan hasil |

Isolasi data: saat workspace dibuat, `config/sources.yaml` disalin ke folder user
dan `app.cache_path` / `app.output_dir` **ditulis ulang** ke folder itu. Jadi
`load_config`, `report`, dan fallback riwayat SQLite semuanya otomatis bekerja
di dalam workspace masing-masing tanpa kode khusus.

Ekstraksi CV memakai `pypdf` bila ada. Di environment tanpa `pypdf` (mis.
installasi offline, seperti lingkungan pengembangan repo ini) `cvparse`
menjalankan ekstraktor stdlib: membaca content stream PDF, `zlib`-decompress,
mengambil operator teks (`Tj`/`TJ`), lalu mengoreksi offset font subset yang
umum (kode glyph = `ord(char) - 29`) secara otomatis. Hasilnya tetap perlu
diperiksa manusia — karena itu wizard selalu menampilkan draft yang bisa diedit
sebelum crawl.

Coba cepat:

```bash
python3 -m jobradar serve --open
# 1) Daftar  2) Unggah CV  3) Periksa profil  4) Atur Tebet radius 15 km
# 5) Cek data  6) Jalankan crawl
```

Mode lama tetap tersedia untuk single-user tanpa login:

```bash
python3 -m jobradar serve --no-auth
```

## 10. Platform multi-user (Next.js + FastAPI + Postgres)

Selain dashboard stdlib (bagian 9), repo ini menyertakan **platform** dengan
pemisahan frontend/backend dan database relasional:

```
web/       Next.js 16 (App Router, TypeScript) — UI + BFF, tidak menyimpan data
backend/   FastAPI + SQLAlchemy async — auth JWT, profil, antrean crawl, hasil
jobradar/  paket crawler/ranking yang dipakai backend apa adanya
```

### Kenapa BFF, bukan CORS

Browser hanya berbicara dengan origin Next.js. Route handler Next
(`app/api/auth/*`, `app/api/proxy/[...path]`) menyimpan JWT di cookie
**httpOnly** lalu meneruskan request ke FastAPI dengan header
`Authorization: Bearer`. Token tidak pernah terlihat oleh JavaScript klien, dan
upload multipart mengalir utuh lewat proxy.

### Database & antrean

Semua data platform disimpan di database relasional (**Postgres** di produksi
lewat `asyncpg`; SQLite `aiosqlite` untuk test/dev):

| Tabel | Isi |
|---|---|
| `users` | akun + `profile` (hasil parse CV) sebagai JSON |
| `crawl_jobs` | antrean + status + riwayat tiap crawl |
| `job_postings` | setiap lowongan yang sudah diskor, unik per `(user_id, job_id)`; kolom `passed_filter` memisahkan yang lolos filter dari **lowongan mentah** |

Antreannya sengaja **sederhana**: tabel `crawl_jobs` *adalah* antreannya, dan
satu worker asyncio mengambil baris `queued` tertua (satu crawl berjalan pada
satu waktu). Tanpa Redis/Celery, status tetap ada setelah restart, dan broker
bisa ditukar nanti tanpa mengubah API — hanya `enqueue()` dan `CrawlWorker`.

Data sementara per-crawl (cache HTTP, berkas laporan) tetap di
`data/users/<uuid>/` karena bersifat turunan.

### Menjalankan

```bash
# 1. Database (proses lokal; atau pakai Postgres terkelola)
docker compose up -d db

# 2. Backend
export DATABASE_URL="postgresql+asyncpg://jobradar:jobradar@127.0.0.1:5433/jobradar"
export JWT_SECRET="ganti-dengan-string-acak-panjang"
backend/.venv/bin/uvicorn app.main:app --reload --app-dir backend --port 8000
#    docs OpenAPI: http://127.0.0.1:8000/docs

# 3. Frontend
cd web && cp .env.example .env.local && npm install && npm run dev
#    http://localhost:3000  → daftar → unggah CV → profil → lokasi → cek → crawl
```

Tanpa Postgres, backend tetap jalan dengan SQLite:
`DATABASE_URL="sqlite+aiosqlite:///./data/platform.db"`.

### Verifikasi
- `cd backend && .venv/bin/python -m pytest -q` — 33 test (auth, profil/CV,
  antrean, isolasi antar-user, worker, opsi crawl, "skor milik profil yang
  menghasilkannya") di SQLite, tanpa jaringan.
- `cd web && npm run typecheck && npm run build` — lolos.
- Uji end-to-end lewat BFF (backend + `next start`): register `201`, unggah CV
asli → `pypdf` mengekstrak 4.950 karakter, simpan profil `200` (0 peringatan),
preflight `ok`, enqueue crawl `201`.

Dialek Postgres diverifikasi dengan mengompilasi DDL seluruh tabel untuk dialek
`postgresql`; server Postgres hidup tidak tersedia di lingkungan pengembangan
ini (daemon Docker mati, Postgres lokal butuh kredensial).

### Deployment

Artefak produksi sudah tersedia di repo:

| Berkas | Isi |
|---|---|
| `backend/Dockerfile` | image FastAPI + crawler (context = root repo) |
| `web/Dockerfile` | image Next.js multi-stage, `output: standalone` |
| `docker-compose.prod.yml` | stack **Postgres + API + web** (sederhana, satu stack) |
| `.env.docker.example` | template environment untuk compose (`cp` ke `.env`) |
| `deploy/` | stack **blue-green** (Caddy + 2 warna) untuk deploy **tanpa downtime** |
| `.github/workflows/ci.yml` | CI: tes backend + crawler + build web |
| `.github/workflows/deploy.yml` | CD: build image ke GHCR + deploy blue-green (manual) |

Jalur tercepat dari root repo:

```bash
cp .env.docker.example .env         # isi POSTGRES_PASSWORD & JWT_SECRET
docker compose -f docker-compose.prod.yml up -d --build
# Web  : http://localhost:3000
# API  : http://localhost:8000/docs
# DB   : postgresql://jobradar:<password>@127.0.0.1:5432/jobradar (untuk GUI)
```

Port host bisa diubah lewat `.env` (`API_PORT`, `WEB_PORT`, `DB_PORT`). Port DB
sengaja di-bind ke `127.0.0.1` agar tidak terekspos ke jaringan publik.

Panduan langkah demi langkah (instalasi, cara pakai, deployment per-environment,
checklist produksi, dan troubleshooting) ada di:

- **Backend** — [`backend/README.md`](backend/README.md)
- **Web** — [`web/README.md`](web/README.md)
- **CI/CD + blue-green (VPS, zero downtime)** — [`deploy/README.md`](deploy/README.md)

## 11. Lisensi & tanggung jawab

Tool ini untuk pemakaian pribadi dalam mencari kerja. Anda bertanggung jawab
mematuhi Terms of Service setiap portal, `robots.txt`, dan peraturan
perlindungan data yang berlaku. Data lowongan dapat berubah kapan saja —
**selalu verifikasi di portal aslinya sebelum melamar.**
