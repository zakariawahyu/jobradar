import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";

import { BrandMark, Wordmark } from "@/components/Brand";
import { authToken } from "@/lib/backend";

function FIcon({ children }: { children: ReactNode }) {
  return (
    <span className="feature-ico">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
        {children}
      </svg>
    </span>
  );
}

function Check() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M20 6 9 17l-5-5" />
    </svg>
  );
}

const STEPS: [string, string, string][] = [
  ["01", "Unggah CV", "PDF atau tempel teks. JobRadar mengekstrak judul target, skill, dan pengalaman Anda."],
  ["02", "Periksa profil", "Draft profil yang dihasilkan bisa Anda sunting sebelum dipakai mesin ranking."],
  ["03", "Lokasi & radius", "Tentukan titik pusat dan radius; lihat area apa saja yang tercakup."],
  ["04", "Cek data", "Checklist kesiapan sebelum crawl, dengan opsi probe portal."],
  ["05", "Jalankan crawl", "Worker latar belakang menyisir portal, memberi skor, lalu menyusun peringkat."],
];

const WEIGHTS: [string, number][] = [
  ["Judul", 28],
  ["Skill", 24],
  ["Lokasi", 20],
  ["Sektor", 12],
  ["Level", 8],
  ["Kesegaran", 8],
];

const PORTALS = ["Kalibrr", "JobStreet", "Glints", "Dealls", "Tech in Asia", "Talentics"];

const PREVIEW: { score: number; cls: string; title: string; company: string; dist: string; salary: string }[] = [
  { score: 98, cls: "s-good", title: "Staff Export Import", company: "PT Logistik Nusantara · Cawang", dist: "0,8 km", salary: "Rp 6,0 jt" },
  { score: 88, cls: "s-good", title: "Shipping Officer", company: "PT Samudra Ekspor · MT Haryono", dist: "0,9 km", salary: "Rp 5,5 jt" },
  { score: 72, cls: "s-mid", title: "PPJK & Kepabeanan", company: "EMKL Nusantara Jaya · Tebet", dist: "2,1 km", salary: "—" },
];

export default async function Home() {
  const token = await authToken();
  const authed = Boolean(token);
  const primaryHref = authed ? "/dashboard" : "/login";
  const primaryLabel = authed ? "Buka dashboard" : "Mulai gratis";

  return (
    <>
      <header className="site-nav">
        <div className="nav-inner">
          <Wordmark />
          <nav className="nav-links" aria-label="Navigasi utama">
            <a href="#cara-kerja">Cara kerja</a>
            <a href="#fitur">Fitur</a>
            <a href="#skor">Skor</a>
            <a href="#portal">Portal</a>
          </nav>
          <div className="nav-cta">
            {!authed ? (
              <Link className="btn" href="/login">
                Masuk
              </Link>
            ) : null}
            <Link className="btn primary" href={primaryHref}>
              {primaryLabel}
            </Link>
          </div>
        </div>
      </header>

      <main>
        <section className="hero">
          <div className="hero-inner">
            <div>
              <span className="eyebrow">
                <BrandMark /> Radar lowongan kerja Indonesia
              </span>
              <h1>
                Kerja yang <em>benar-benar dekat</em>, tanpa scroll ratusan lowongan.
              </h1>
              <p className="lead">
                Unggah CV Anda. JobRadar menyusun profil, menghitung jarak tiap lowongan dari
                titik Anda, lalu memberi skor yang bisa Anda telusuri — bukan kotak hitam.
              </p>
              <div className="hero-actions">
                <Link className="btn primary btn-lg" href={primaryHref}>
                  {primaryLabel}
                </Link>
                <a className="btn btn-lg" href="#cara-kerja">
                  Lihat cara kerja
                </a>
              </div>
              <p className="hero-note">
                <Check /> Gratis · profil, cache, dan hasil terpisah untuk tiap akun.
              </p>
            </div>

            <div className="preview" aria-hidden="true">
              <div className="preview-top">
                <BrandMark />
                <span className="t">Hasil untuk Anda</span>
                <span className="p">Cawang · 12 km</span>
              </div>
              <div className="preview-list">
                {PREVIEW.map((p) => (
                  <div className="prow" key={p.title}>
                    <div className={`pring ${p.cls}`} style={{ "--p": p.score } as CSSProperties}>
                      <span>{p.score}</span>
                    </div>
                    <div className="job">
                      <div className="t">{p.title}</div>
                      <div className="c">{p.company}</div>
                    </div>
                    <div className="side">
                      <span className="chip near">{p.dist}</span>
                    </div>
                  </div>
                ))}
              </div>
              <div className="preview-foot">
                <span className="m">Contoh hasil · skor &amp; jarak</span>
                <span className="chip salary">Gaji tampil bila tersedia</span>
              </div>
            </div>
          </div>
        </section>

        <section className="trust" aria-label="Ringkasan">
          <div className="trust-inner">
            <div className="trust-item">
              <span className="n">6</span>
              <span className="l">
                <b>Portal Indonesia</b>Kalibrr, JobStreet, Glints, Dealls, Tech in Asia, Talentics.
              </span>
            </div>
            <div className="trust-item">
              <span className="n">6</span>
              <span className="l">
                <b>Komponen skor</b>Judul, skill, sektor, lokasi, level, kesegaran.
              </span>
            </div>
            <div className="trust-item">
              <span className="n">12<span style={{ fontSize: 16 }}>km</span></span>
              <span className="l">
                <b>Radius default</b>Diukur haversine dari titik pusat Anda.
              </span>
            </div>
            <div className="trust-item">
              <span className="n">1</span>
              <span className="l">
                <b>Profil per akun</b>Tidak ada data yang dibagi antar pengguna.
              </span>
            </div>
          </div>
        </section>

        <section className="section" id="cara-kerja">
          <div className="section-inner">
            <p className="kicker">Cara kerja</p>
            <h2>Lima langkah, dari CV ke daftar pendek.</h2>
            <p className="sub">
              Alur yang sama di mana pun Anda bekerja — di dashboard web, atau lewat CLI untuk
              yang suka mengotomatisasi.
            </p>
            <div className="steps">
              {STEPS.map(([num, title, body]) => (
                <div className="step-card" key={num}>
                  <div className="num">{num}</div>
                  <h3>{title}</h3>
                  <p>{body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="section" id="fitur">
          <div className="section-inner">
            <p className="kicker">Fitur</p>
            <h2>Dibuat untuk pencarian yang jujur.</h2>
            <p className="sub">
              Bukan sekadar mengumpulkan lowongan — tetapi membantu Anda memutuskan mana yang
              layak dilamar lebih dulu.
            </p>
            <div className="features">
              <div className="feature">
                <FIcon>
                  <circle cx="12" cy="12" r="8" />
                  <circle cx="12" cy="12" r="3" />
                  <path d="M12 4V2M12 22v-2M4 12H2M22 12h-2" />
                </FIcon>
                <h3>Skor yang bisa dijelaskan</h3>
                <p>
                  Setiap lowongan dinilai dari enam komponen berbobot, dan Anda bisa membuka
                  rincian serta alasan di balik angkanya.
                </p>
              </div>
              <div className="feature">
                <FIcon>
                  <path d="M12 21s7-5.2 7-11a7 7 0 1 0-14 0c0 5.8 7 11 7 11z" />
                  <circle cx="12" cy="10" r="2.6" />
                </FIcon>
                <h3>Jarak yang nyata</h3>
                <p>
                  Dihitung dengan haversine dari titik pusat Anda. Lowongan di luar radius tetap
                  ditampilkan, lengkap dengan alasan tersaringnya.
                </p>
              </div>
              <div className="feature">
                <FIcon>
                  <path d="M12 3 3 8l9 5 9-5-9-5z" />
                  <path d="M3 13l9 5 9-5" />
                </FIcon>
                <h3>Banyak portal, satu tempat</h3>
                <p>
                  Menyisir Kalibrr, JobStreet, Glints, Dealls, Tech in Asia, dan Talentics —
                  lalu menggabungkan hasil dan membuang duplikat.
                </p>
              </div>
              <div className="feature">
                <FIcon>
                  <path d="M12 3l7 3v5c0 5-3.5 8-7 10-3.5-2-7-5-7-10V6l7-3z" />
                  <path d="m9 12 2 2 4-4" />
                </FIcon>
                <h3>Hemat &amp; sopan</h3>
                <p>
                  Cache response, jeda adaptif per domain, dan menghormati Retry-After — supaya
                  crawl Anda tidak berakhir di blokir.
                </p>
              </div>
              <div className="feature">
                <FIcon>
                  <rect x="4" y="10" width="16" height="11" rx="2" />
                  <path d="M8 10V7a4 4 0 0 1 8 0v3" />
                </FIcon>
                <h3>Data Anda, milik Anda</h3>
                <p>
                  Tiap akun punya profil, cache, dan riwayat hasil sendiri. Tidak ada data yang
                  dibagi antar pengguna.
                </p>
              </div>
              <div className="feature">
                <FIcon>
                  <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z" />
                  <circle cx="12" cy="12" r="3" />
                </FIcon>
                <h3>Transparan, bukan kotak hitam</h3>
                <p>
                  Lowongan yang tidak lolos filter tetap terlihat di bagian tersendiri, agar Anda
                  bisa menilai sendiri sebelum melamar.
                </p>
              </div>
            </div>
          </div>
        </section>

        <section className="section" id="skor">
          <div className="section-inner">
            <div className="explain">
              <div>
                <p className="kicker">Model ranking</p>
                <h2>Enam komponen, bobot yang jelas.</h2>
                <p className="sub">
                  Tidak ada skor misterius. Setiap angka bisa dibuka, bobotnya bisa Anda sesuaikan,
                  dan alasannya selalu ditulis.
                </p>
                <div className="hero-actions" style={{ marginTop: 24 }}>
                  <Link className="btn primary" href={primaryHref}>
                    {primaryLabel}
                  </Link>
                </div>
              </div>
              <div className="weights">
                {WEIGHTS.map(([label, pct]) => (
                  <div className="w" key={label}>
                    <span className="lab">{label}</span>
                    <span className="track">
                      <i style={{ width: `${pct * 3}%` }} />
                    </span>
                    <span className="pc">{pct}%</span>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </section>

        <section className="section" id="portal">
          <div className="section-inner">
            <p className="kicker">Sumber</p>
            <h2>Portal yang paling sering dipakai pelamar Indonesia.</h2>
            <p className="sub">
              LinkedIn dan Indeed sengaja dinonaktifkan secara bawaan karena batasan layanan dan
              ToS; keduanya bisa diaktifkan dengan risiko Anda sendiri.
            </p>
            <div className="portals">
              {PORTALS.map((p) => (
                <span className="portal" key={p}>
                  {p}
                </span>
              ))}
            </div>
          </div>
        </section>

        <section className="cta-band">
          <div className="cta-inner">
            <div>
              <h2>Siap menemukan yang terdekat?</h2>
              <p>
                Buat akun, unggah CV, atur radius — hasil pertama biasanya Anda lihat dalam
                beberapa menit.
              </p>
            </div>
            <div className="hero-actions">
              <Link className="btn primary btn-lg" href={primaryHref}>
                {primaryLabel}
              </Link>
              <a className="btn ghost btn-lg" href="#cara-kerja">
                Pelajari dulu
              </a>
            </div>
          </div>
        </section>
      </main>

      <footer className="site-footer">
        <div className="footer-inner">
          <div>
            <Wordmark />
            <p>
              Untuk pemakaian pribadi dalam mencari kerja. Data lowongan dapat berubah kapan saja —
              selalu verifikasi di portal aslinya sebelum melamar.
            </p>
          </div>
          <div className="footer-col">
            <h4>Produk</h4>
            <a href="#cara-kerja">Cara kerja</a>
            <a href="#fitur">Fitur</a>
            <a href="#skor">Skor</a>
            <Link href="/login">Masuk</Link>
          </div>
          <div className="footer-col">
            <h4>Sumber</h4>
            {PORTALS.map((p) => (
              <span key={p} style={{ display: "block", color: "var(--muted)", fontSize: 14, marginBottom: 9 }}>
                {p}
              </span>
            ))}
          </div>
        </div>
        <div className="footer-base">
          <div className="in">
            <span>© {new Date().getFullYear()} JobRadar</span>
            <span>Dibuat untuk pencari kerja di Indonesia.</span>
          </div>
        </div>
      </footer>
    </>
  );
}
