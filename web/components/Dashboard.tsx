"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState, type CSSProperties, type ReactNode } from "react";

import { Wordmark } from "@/components/Brand";
import type {
  Area,
  AreasResponse,
  Check,
  Crawl,
  Job,
  JobsResponse,
  Me,
  Preflight,
  Profile,
  SkillGroup,
  Warning,
} from "@/lib/types";

const STEPS = [
  { n: 1, t: "Unggah CV" },
  { n: 2, t: "Profil" },
  { n: 3, t: "Lokasi & radius" },
  { n: 4, t: "Cek data" },
  { n: 5, t: "Jalankan crawl" },
];

const COMPONENTS: [string, string][] = [
  ["title", "Judul"],
  ["skills", "Skill"],
  ["sector", "Sektor"],
  ["location", "Lokasi"],
  ["seniority", "Level"],
  ["freshness", "Kesegaran"],
];

/* Small inline icon set, replacing emoji chrome for cross-platform consistency. */
function Icon({ children }: { children: ReactNode }) {
  return (
    <svg
      className="icon"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
    >
      {children}
    </svg>
  );
}

const IconCompass = () => (
  <Icon>
    <circle cx="12" cy="12" r="9" />
    <path d="m15.5 8.5-2 5-5 2 2-5z" />
  </Icon>
);
const IconChart = () => (
  <Icon>
    <path d="M3 3v18h18" />
    <path d="M8 17v-5M13 17V8M18 17v-8" />
  </Icon>
);
const IconRocket = () => (
  <Icon>
    <path d="M5 13c-1.5 1.5-2 4-2 4s2.5-.5 4-2" />
    <path d="M9 15l-3-3c0-5 4-9 9-10 1 5-1 9-6 10z" />
    <circle cx="14" cy="7" r="1.3" />
  </Icon>
);
const IconDownload = () => (
  <Icon>
    <path d="M12 3v12" />
    <path d="m7 11 5 5 5-5" />
    <path d="M5 21h14" />
  </Icon>
);
const IconRefresh = () => (
  <Icon>
    <path d="M21 12a9 9 0 1 1-2.6-6.4" />
    <path d="M21 4v5h-5" />
  </Icon>
);
const IconUser = () => (
  <Icon>
    <circle cx="12" cy="8" r="4" />
    <path d="M4 20c1.5-3.5 4.5-5 8-5s6.5 1.5 8 5" />
  </Icon>
);
const IconClock = () => (
  <Icon>
    <circle cx="12" cy="12" r="9" />
    <path d="M12 7v5l3 2" />
  </Icon>
);
const IconCheck = () => (
  <Icon>
    <path d="M20 6 9 17l-5-5" />
  </Icon>
);
const IconAlert = () => (
  <Icon>
    <path d="M12 3 2 20h20z" />
    <path d="M12 9v5M12 17h.01" />
  </Icon>
);
const IconChevron = () => (
  <Icon>
    <path d="m9 6 6 6-6 6" />
  </Icon>
);

type CvOut = { text: string; chars: number; profile: Profile; source: string; warnings?: Warning[] };

function messageOf(data: unknown): string {
  if (!data || typeof data !== "object") return "Terjadi kesalahan";
  const detail = (data as { detail?: unknown; error?: unknown }).detail ?? (data as { error?: unknown }).error;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { msg?: string };
    return first?.msg ?? "Input tidak valid";
  }
  return "Terjadi kesalahan";
}

async function getJson<T>(path: string): Promise<T> {
  const res = await fetch(`/api/proxy${path}`, { cache: "no-store" });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(messageOf(data));
  return data as T;
}

async function sendJson<T>(path: string, method: string, body: unknown): Promise<T> {
  const res = await fetch(`/api/proxy${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(messageOf(data));
  return data as T;
}

const lines = (value: string) => value.split("\n").map((s) => s.trim()).filter(Boolean);

/**
 * A textarea for a list of strings, one per line.
 *
 * The field keeps the raw text the user typed in local state so that blank
 * lines and trailing spaces survive while editing — parsing straight into the
 * array on every keystroke would strip an Enter or a space before it shows up.
 */
function ListField({
  label,
  id,
  values,
  rows,
  onChange,
}: {
  label: string;
  id?: string;
  values: string[];
  rows?: number;
  onChange: (values: string[]) => void;
}) {
  const [text, setText] = useState(values.join("\n"));
  const incoming = values.join("\n");

  useEffect(() => {
    // Re-sync when the list changes from outside (CV parse, backend response),
    // but never clobber what the user is typing while it still parses to the
    // same list.
    setText((prev) => {
      const parsed = lines(prev).join("\n");
      return parsed === incoming ? prev : incoming;
    });
  }, [incoming]);

  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <textarea
        id={id}
        rows={rows}
        value={text}
        onChange={(e) => {
          setText(e.target.value);
          onChange(lines(e.target.value));
        }}
      />
    </div>
  );
}

/** A fresh user has no profile yet, so start them on the CV wizard. */
function blankProfile(name: string): Profile {
  return {
    name: name ?? "",
    headline: "",
    years_experience: 0,
    seniority: "mid",
    titles_primary: [],
    titles_secondary: [],
    titles_exclude: [],
    keywords: [],
    skill_groups: [],
    work_modes: ["onsite", "hybrid"],
    center: { label: "", lat: -6.243, lon: 106.868, radius_km: 12 },
    weights: {},
  };
}

export default function Dashboard() {
  const router = useRouter();
  const [me, setMe] = useState<Me | null>(null);
  const [tab, setTab] = useState<"wizard" | "results">("wizard");
  const [step, setStep] = useState(1);
  const [maxStep, setMaxStep] = useState(1);

  const [profile, setProfile] = useState<Profile | null>(null);
  const [warnings, setWarnings] = useState<Warning[]>([]);
  const [cv, setCv] = useState<CvOut | null>(null);
  const [areasData, setAreasData] = useState<AreasResponse | null>(null);
  const [checklist, setChecklist] = useState<Preflight | null>(null);
  const [crawl, setCrawl] = useState<Crawl | null>(null);
  const [jobs, setJobs] = useState<JobsResponse | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pollRef = useRef<number | null>(null);

  const unlock = useCallback((n: number) => setMaxStep((m) => Math.max(m, n)), []);

  // -- initial load ----------------------------------------------------
  useEffect(() => {
    (async () => {
      try {
        const data = await fetch("/api/me", { cache: "no-store" });
        if (data.status === 401) {
          router.replace("/login");
          return;
        }
        const body = (await data.json()) as Me;
        if (!data.ok || !body.user) {
          router.replace("/login");
          return;
        }
        setMe(body);
        if (body.profile) {
          setProfile(body.profile);
          setWarnings(body.warnings ?? []);
          setMaxStep(body.profile.titles_primary?.length ? 3 : 2);
        } else {
          // New account: no profile yet — render the wizard at step 1.
          setProfile(blankProfile(body.user.name));
          setWarnings([]);
          setMaxStep(1);
        }
        setStep(1);
      } catch {
        setError("Gagal memuat profil");
      }
    })();
  }, [router]);

  const loadJobs = useCallback(async () => {
    try {
      setJobs(await getJson<JobsResponse>("/jobs"));
    } catch (err) {
      setError((err as Error).message);
    }
  }, []);

  // -- crawl polling ---------------------------------------------------
  useEffect(() => {
    if (!crawl || (crawl.status !== "queued" && crawl.status !== "running")) {
      if (pollRef.current) window.clearInterval(pollRef.current);
      pollRef.current = null;
      return;
    }
    pollRef.current = window.setInterval(async () => {
      try {
        const next = await getJson<Crawl>(`/crawls/${crawl.id}`);
        setCrawl(next);
        if (next.status === "done") {
          await loadJobs();
          setTab("results");
        }
      } catch {
        /* keep polling */
      }
    }, 2000);
    return () => {
      if (pollRef.current) window.clearInterval(pollRef.current);
    };
  }, [crawl, loadJobs]);

  async function logout() {
    await fetch("/api/auth/logout", { method: "POST" });
    router.replace("/login");
    router.refresh();
  }

  function patchProfile(patch: Partial<Profile>) {
    setProfile((prev) => (prev ? { ...prev, ...patch } : prev));
  }

  // -- CV --------------------------------------------------------------
  async function uploadCv(file: File) {
    setError("");
    setBusy(true);
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await fetch("/api/proxy/cv", { method: "POST", body: form });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(messageOf(data));
      const parsed = data as CvOut;
      setCv(parsed);
      setProfile(parsed.profile);
      setWarnings(parsed.warnings ?? []);
      unlock(2);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function extractText(text: string) {
    const file = new File([text], "cv.txt", { type: "text/plain" });
    await uploadCv(file);
  }

  // -- profile ---------------------------------------------------------
  async function saveProfile() {
    if (!profile) return;
    setError("");
    setBusy(true);
    try {
      const res = await sendJson<{ profile: Profile; warnings: Warning[] }>(
        "/profile",
        "PUT",
        { profile },
      );
      setProfile(res.profile);
      setWarnings(res.warnings ?? []);
      const blockers = (res.warnings ?? []).filter((w) => w.level === "error");
      if (blockers.length) {
        setError(
          "Lengkapi dulu sebelum lanjut: " +
            blockers.map((w) => w.message).join(" "),
        );
        return;
      }
      unlock(3);
      setStep(3);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  // -- location --------------------------------------------------------
  async function checkAreas() {
    if (!profile) return;
    setError("");
    const c = profile.center;
    const params = new URLSearchParams({
      label: c.label || "",
      lat: String(c.lat),
      lon: String(c.lon),
      radius: String(c.radius_km),
    });
    try {
      const data = await getJson<AreasResponse>(`/areas?${params.toString()}`);
      setAreasData(data);
    } catch (err) {
      setError((err as Error).message);
    }
  }

  async function saveLocation() {
    if (!profile) return;
    setError("");
    setBusy(true);
    try {
      const res = await sendJson<{ profile: Profile; warnings: Warning[] }>(
        "/location",
        "POST",
        profile.center,
      );
      setProfile(res.profile);
      setWarnings(res.warnings ?? []);
      unlock(4);
      setStep(4);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  // -- preflight -------------------------------------------------------
  async function runPreflight(live: boolean) {
    setError("");
    setBusy(true);
    try {
      const data = await sendJson<Preflight>("/preflight", "POST", { live });
      setChecklist(data);
      if (data.ok) unlock(5);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  // -- crawl -----------------------------------------------------------
  async function startCrawl(options: Record<string, unknown>) {
    setError("");
    setBusy(true);
    try {
      // A crawl always runs against the *saved* profile, so persist the draft
      // the user is looking at first. Otherwise re-uploading a CV and hitting
      // "mulai crawl" would silently rank with the previous candidate.
      if (profile) {
        const saved = await sendJson<{ profile: Profile; warnings: Warning[] }>(
          "/profile",
          "PUT",
          { profile },
        );
        setProfile(saved.profile);
        setWarnings(saved.warnings ?? []);
      }
      const data = await sendJson<Crawl>("/crawls", "POST", options);
      setCrawl(data);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!me || !profile) {
    return (
      <main className="wrap">
        <div className="empty">{error || "Memuat…"}</div>
      </main>
    );
  }

  return (
    <>
      <header className="app-header">
        <div className="top">
          <div>
            <h1>
              <Wordmark small /> <span className="sub">· portal lowongan per user</span>
            </h1>
            <div className="meta">
              <span>
                profil: <b>{profile.name || "—"}</b>
              </span>
              <span>
                pusat: <b>{profile.center?.label || "—"}</b>
              </span>
              <span>
                radius: <b>{profile.center?.radius_km ?? "—"} km</b>
              </span>
            </div>
          </div>
          <div className="tabs" role="tablist" aria-label="Tampilan dashboard">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "wizard"}
              className={`tab ${tab === "wizard" ? "active" : ""}`}
              onClick={() => setTab("wizard")}
            >
              <IconCompass /> Wizard
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "results"}
              className={`tab ${tab === "results" ? "active" : ""}`}
              onClick={() => {
                setTab("results");
                // Always refresh: a profile/location change invalidates the
                // previous results server-side, so a cached list can be stale.
                loadJobs();
              }}
            >
              <IconChart /> Hasil
            </button>
          </div>
          <div className="who">
            <span>
              <IconUser /> {me.user.name || me.user.email}
            </span>
            <button className="btn" onClick={logout}>
              Keluar
            </button>
          </div>
        </div>
      </header>

      {tab === "wizard" ? (
        <main className="wrap">
          <div className="stepper">
            {STEPS.map((s) => (
              <button
                key={s.n}
                type="button"
                className={`step ${s.n === step ? "active" : ""} ${s.n < step ? "done" : ""} ${
                  s.n > maxStep ? "locked" : ""
                }`}
                onClick={() => s.n <= maxStep && setStep(s.n)}
                disabled={s.n > maxStep}
                aria-current={s.n === step ? "step" : undefined}
              >
                <div className="n">Langkah {s.n}</div>
                <div className="t">{s.t}</div>
              </button>
            ))}
          </div>
          {error ? (
            <div className="alert err" role="alert">
              {error}
            </div>
          ) : null}

          {step === 1 ? (
            <StepCv busy={busy} cv={cv} onUpload={uploadCv} onText={extractText} onNext={() => setStep(2)} />
          ) : null}
          {step === 2 ? (
            <StepProfile
              profile={profile}
              warnings={warnings}
              busy={busy}
              onPatch={patchProfile}
              onSkillChange={(groups: SkillGroup[]) => patchProfile({ skill_groups: groups })}
              onSave={saveProfile}
              onBack={() => setStep(1)}
            />
          ) : null}
          {step === 3 ? (
            <StepLocation
              profile={profile}
              areas={areasData}
              busy={busy}
              onPatch={patchProfile}
              onCheck={checkAreas}
              onSave={saveLocation}
              onBack={() => setStep(2)}
            />
          ) : null}
          {step === 4 ? (
            <StepPreflight
              checklist={checklist}
              busy={busy}
              onRun={runPreflight}
              onBack={() => setStep(3)}
              onNext={() => setStep(5)}
            />
          ) : null}
          {step === 5 ? (
            <StepRun busy={busy} crawl={crawl} onStart={startCrawl} onBack={() => setStep(4)} onView={() => { setTab("results"); loadJobs(); }} />
          ) : null}
        </main>
      ) : (
        <Results jobs={jobs} onReload={loadJobs} />
      )}
    </>
  );
}

/* =========================================================================
 * Wizard steps
 * ====================================================================== */
function StepCv({
  busy,
  cv,
  onUpload,
  onText,
  onNext,
}: {
  busy: boolean;
  cv: CvOut | null;
  onUpload: (file: File) => void;
  onText: (text: string) => void;
  onNext: () => void;
}) {
  const [text, setText] = useState("");
  const [file, setFile] = useState<File | null>(null);
  return (
    <div className="panel">
      <h2>1 · Unggah CV</h2>
      <p className="hint">
        CV (PDF) diubah menjadi profil: judul target, skill, keyword, dan pengalaman. Anda selalu bisa
        mengoreksinya di langkah berikutnya.
      </p>
      <div className="grid2">
        <div className="col">
          <label htmlFor="cv-file">Berkas CV (PDF atau .txt)</label>
          <input id="cv-file" type="file" accept=".pdf,.txt,application/pdf,text/plain" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <div className="row">
            <button className="btn primary" disabled={busy || !file} onClick={() => file && onUpload(file)}>
              Ekstrak dari berkas
            </button>
          </div>
        </div>
        <div className="col">
          <label htmlFor="cv-text">Atau tempel teks CV</label>
          <textarea id="cv-text" rows={5} value={text} onChange={(e) => setText(e.target.value)} placeholder="Tempel isi CV di sini..." />
          <div className="row">
            <button className="btn" disabled={busy || !text.trim()} onClick={() => onText(text)}>
              Ekstrak dari teks
            </button>
          </div>
        </div>
      </div>
      {cv ? (
        <>
          <div className="alert ok">
            Terbaca {cv.chars} karakter (sumber: {cv.source}). Lanjutkan untuk memeriksa profil.
          </div>
          <div className="row">
            <button className="btn primary" onClick={onNext}>
              Lanjut ke profil →
            </button>
          </div>
          <details style={{ marginTop: 10 }}>
            <summary className="muted">Lihat teks CV yang terbaca</summary>
            <pre className="cv">{cv.text}</pre>
          </details>
        </>
      ) : null}
    </div>
  );
}

function StepProfile({
  profile,
  warnings,
  busy,
  onPatch,
  onSkillChange,
  onSave,
  onBack,
}: {
  profile: Profile;
  warnings: Warning[];
  busy: boolean;
  onPatch: (patch: Partial<Profile>) => void;
  onSkillChange: (groups: SkillGroup[]) => void;
  onSave: () => void;
  onBack: () => void;
}) {
  const modes = ["onsite", "hybrid", "remote"];
  function updateGroup(index: number, patch: Partial<SkillGroup>) {
    const groups = profile.skill_groups.map((g, i) => (i === index ? { ...g, ...patch } : g));
    onSkillChange(groups);
  }
  return (
    <div className="panel">
      <h2>2 · Periksa & sunting profil</h2>
      <p className="hint">Profil inilah yang dipakai mesin ranking. Sesuaikan jika ada yang salah baca.</p>
      {warnings.length ? (
        <div className="list">
          {warnings.map((w) => (
            <div key={w.field} className={`chk ${w.level === "error" ? "fail" : "warn"}`}>
              <span className="badge">{w.level === "error" ? "error" : "perhatian"}</span>
              <span className="txt">
                <b>{w.field}</b> — {w.message}
              </span>
            </div>
          ))}
        </div>
      ) : null}
      <div className="grid2" style={{ marginTop: 12 }}>
        <div className="field">
          <label htmlFor="pf-name">Nama</label>
          <input id="pf-name" value={profile.name} onChange={(e) => onPatch({ name: e.target.value })} />
        </div>
        <div className="field">
          <label htmlFor="pf-headline">Headline</label>
          <input id="pf-headline" value={profile.headline ?? ""} onChange={(e) => onPatch({ headline: e.target.value })} />
        </div>
        <div className="field">
          <label htmlFor="pf-years">Pengalaman (tahun)</label>
          <input
            id="pf-years"
            type="number"
            step="0.1"
            min="0"
            value={profile.years_experience}
            onChange={(e) => onPatch({ years_experience: Number(e.target.value) })}
          />
        </div>
        <div className="field">
          <label htmlFor="pf-seniority">Seniority</label>
          <select id="pf-seniority" value={profile.seniority ?? "mid"} onChange={(e) => onPatch({ seniority: e.target.value })}>
            {["entry", "junior", "mid", "senior"].map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
      </div>
      <div className="grid2">
        <ListField
          id="pf-titles-primary"
          label="Judul target utama (satu per baris)"
          rows={5}
          values={profile.titles_primary}
          onChange={(v) => onPatch({ titles_primary: v })}
        />
        <ListField
          id="pf-titles-secondary"
          label="Judul sekunder (satu per baris)"
          rows={5}
          values={profile.titles_secondary}
          onChange={(v) => onPatch({ titles_secondary: v })}
        />
      </div>
      <ListField
        id="pf-titles-exclude"
        label="Judul yang dikecualikan (satu per baris)"
        rows={3}
        values={profile.titles_exclude}
        onChange={(v) => onPatch({ titles_exclude: v })}
      />
      <ListField
        id="pf-keywords"
        label="Keyword pencarian (satu per baris, dikirim ke portal)"
        rows={4}
        values={profile.keywords}
        onChange={(v) => onPatch({ keywords: v })}
      />
      <div className="field">
        <label>Kelompok skill</label>
        {profile.skill_groups.map((g, i) => (
          <div className="skillbox" key={i}>
            <div className="hd">
              <input
                className="nm"
                aria-label={`Nama kelompok skill ${i + 1}`}
                value={g.name}
                onChange={(e) => updateGroup(i, { name: e.target.value })}
              />
              <label className="inline" htmlFor={`sg-weight-${i}`} style={{ margin: 0 }}>
                bobot
              </label>
              <input
                id={`sg-weight-${i}`}
                type="number"
                step="0.5"
                min="0"
                value={g.weight}
                onChange={(e) => updateGroup(i, { weight: Number(e.target.value) })}
              />
            </div>
            <label htmlFor={`sg-terms-${i}`}>terms (pisahkan dengan koma)</label>
            <input
              id={`sg-terms-${i}`}
              value={g.terms.join(", ")}
              onChange={(e) => updateGroup(i, { terms: e.target.value.split(",").map((s) => s.trim()).filter(Boolean) })}
            />
          </div>
        ))}
      </div>
      <div className="field">
        <label>Sistem kerja</label>
        <div>
          {modes.map((m) => (
            <label className="inline" key={m} style={{ marginRight: 14 }}>
              <input
                type="checkbox"
                checked={profile.work_modes?.includes(m) ?? false}
                onChange={(e) => {
                  const set = new Set(profile.work_modes ?? []);
                  if (e.target.checked) set.add(m);
                  else set.delete(m);
                  onPatch({ work_modes: [...set] });
                }}
              />
              {m}
            </label>
          ))}
        </div>
      </div>
      <div className="row">
        <button className="btn primary" disabled={busy} onClick={onSave}>
          Simpan profil & lanjut →
        </button>
        <button className="btn" onClick={onBack}>
          ← Unggah CV
        </button>
      </div>
    </div>
  );
}

function StepLocation({
  profile,
  areas,
  busy,
  onPatch,
  onCheck,
  onSave,
  onBack,
}: {
  profile: Profile;
  areas: AreasResponse | null;
  busy: boolean;
  onPatch: (patch: Partial<Profile>) => void;
  onCheck: () => void;
  onSave: () => void;
  onBack: () => void;
}) {
  const center = profile.center;
  const setCenter = (patch: Partial<typeof center>) => onPatch({ center: { ...center, ...patch } });
  return (
    <div className="panel">
      <h2>3 · Lokasi & radius</h2>
      <p className="hint">
        Titik pusat & radius menentukan jarak maksimum lowongan. Ketik nama area (mis. &quot;Tebet&quot;)
        atau koordinat langsung; cek dulu area apa saja yang tercakup.
      </p>
      <div className="grid2">
        <div className="field">
          <label htmlFor="loc-label">Nama area / alamat titik pusat</label>
          <input id="loc-label" value={center.label} onChange={(e) => setCenter({ label: e.target.value })} />
        </div>
        <div className="field">
          <label htmlFor="loc-lat">Latitude</label>
          <input id="loc-lat" type="number" step="0.0001" value={center.lat} onChange={(e) => setCenter({ lat: Number(e.target.value) })} />
        </div>
        <div className="field">
          <label htmlFor="loc-lon">Longitude</label>
          <input id="loc-lon" type="number" step="0.0001" value={center.lon} onChange={(e) => setCenter({ lon: Number(e.target.value) })} />
        </div>
        <div className="field">
          <label htmlFor="loc-radius">
            Radius: <span className="val">{center.radius_km}</span> km
          </label>
          <input
            id="loc-radius"
            type="range"
            min="1"
            max="60"
            step="1"
            value={center.radius_km}
            onChange={(e) => setCenter({ radius_km: Number(e.target.value) })}
          />
        </div>
      </div>
      <div className="row">
        <button className="btn" onClick={onCheck}>
          Cek area dalam radius
        </button>
        <button className="btn primary" disabled={busy} onClick={onSave}>
          Simpan lokasi & lanjut →
        </button>
        <button className="btn" onClick={onBack}>
          ← Profil
        </button>
      </div>
      {areas ? (
        areas.areas.length ? (
          <>
            <div className="muted" style={{ marginTop: 12 }}>
              {areas.areas.length} area dalam {areas.radius_km} km:
            </div>
            <div className="areas">
              {areas.areas.map((a: Area) => (
                <span className="area" key={a.label}>
                  {a.label} <b>{a.distance_km} km</b>
                </span>
              ))}
            </div>
          </>
        ) : (
          <div className="alert err">Tidak ada area terdeteksi dalam radius ini. Perbesar radius atau ganti titik pusat.</div>
        )
      ) : null}
    </div>
  );
}

function StepPreflight({
  checklist,
  busy,
  onRun,
  onBack,
  onNext,
}: {
  checklist: Preflight | null;
  busy: boolean;
  onRun: (live: boolean) => void;
  onBack: () => void;
  onNext: () => void;
}) {
  const [live, setLive] = useState(false);
  return (
    <div className="panel">
      <h2>4 · Cek data per langkah</h2>
      <p className="hint">
        Pastikan semua lengkap sebelum crawl. Cek lokal selalu gratis; opsi probe mengirim satu request
        ringan ke tiap portal.
      </p>
      <div className="row">
        <label className="inline" htmlFor="pf-probe">
          <input id="pf-probe" type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} /> sertakan probe portal
        </label>
        <button className="btn primary" disabled={busy} onClick={() => onRun(live)}>
          Jalankan cek
        </button>
        <button className="btn" onClick={onBack}>
          ← Lokasi
        </button>
      </div>
      {checklist ? (
        <>
          <div className="list">
            {checklist.checks.map((c: Check) => (
              <div className={`chk ${c.status}`} key={c.id}>
                <span className="badge">{c.status}</span>
                <span className="txt">
                  <b>{c.label}</b> — {c.detail}
                </span>
              </div>
            ))}
          </div>
          {checklist.error ? <div className="alert err">{checklist.error}</div> : null}
          {checklist.ok ? (
            <>
              <div className="alert ok">Semua siap. Anda bisa menjalankan crawl.</div>
              <div className="row">
                <button className="btn primary" onClick={onNext}>
                  Lanjut ke crawl →
                </button>
              </div>
            </>
          ) : (
            <div className="alert err">Masih ada yang perlu diperbaiki sebelum crawl.</div>
          )}
        </>
      ) : null}
    </div>
  );
}

function StepRun({
  busy,
  crawl,
  onStart,
  onBack,
  onView,
}: {
  busy: boolean;
  crawl: Crawl | null;
  onStart: (options: Record<string, unknown>) => void;
  onBack: () => void;
  onView: () => void;
}) {
  const [maxKeywords, setMaxKeywords] = useState(5);
  const [maxPages, setMaxPages] = useState(1);
  const [minScore, setMinScore] = useState(0);
  const [enrich, setEnrich] = useState(20);
  const [refresh, setRefresh] = useState(false);
  const [risky, setRisky] = useState(false);
  const [far, setFar] = useState(false);

  const active = crawl && (crawl.status === "queued" || crawl.status === "running");
  return (
    <div className="panel">
      <h2>5 · Jalankan crawl</h2>
      <p className="hint">Crawl dikerjakan worker di latar belakang; halaman ini memantau sampai selesai.</p>
      <div className="grid2">
        <div className="field">
          <label htmlFor="run-keywords">Keyword per portal</label>
          <input id="run-keywords" type="number" min={1} max={20} value={maxKeywords} onChange={(e) => setMaxKeywords(Number(e.target.value))} />
        </div>
        <div className="field">
          <label htmlFor="run-pages">Halaman per keyword</label>
          <input id="run-pages" type="number" min={1} max={10} value={maxPages} onChange={(e) => setMaxPages(Number(e.target.value))} />
        </div>
        <div className="field">
          <label htmlFor="run-minscore">Skor minimum</label>
          <input id="run-minscore" type="number" min={0} max={100} value={minScore} onChange={(e) => setMinScore(Number(e.target.value))} />
        </div>
        <div className="field">
          <label htmlFor="run-enrich">Perbaiki deskripsi (N lowongan teratas)</label>
          <input id="run-enrich" type="number" min={0} max={100} value={enrich} onChange={(e) => setEnrich(Number(e.target.value))} />
        </div>
      </div>
      <p className="hint" style={{ marginTop: 0 }}>
        Sebagian portal (mis. Glints, JobStreet) tidak memuat isi lowongan di halaman daftar, sehingga
        skor skill dinilai dari judul saja. Nilai di atas menentukan berapa halaman detail yang dibuka
        untuk melengkapi lowongan skor tertinggi. Isi 0 untuk melewatinya.
      </p>
      <div className="row">
        <label className="inline" htmlFor="run-refresh">
          <input id="run-refresh" type="checkbox" checked={refresh} onChange={(e) => setRefresh(e.target.checked)} /> abaikan cache
        </label>
        <label className="inline" htmlFor="run-risky">
          <input id="run-risky" type="checkbox" checked={risky} onChange={(e) => setRisky(e.target.checked)} /> portal berisiko
        </label>
        <label className="inline" htmlFor="run-far">
          <input id="run-far" type="checkbox" checked={far} onChange={(e) => setFar(e.target.checked)} /> simpan di luar radius
        </label>
      </div>
      <div className="row" style={{ marginTop: 12 }}>
        <button
          className="btn primary"
          disabled={busy || !!active}
          onClick={() =>
            onStart({ max_keywords: maxKeywords, max_pages: maxPages, min_score: minScore, enrich, refresh, allow_risky: risky, include_far: far })
          }
        >
          <IconRocket /> Mulai crawl
        </button>
        <button className="btn" onClick={onBack}>
          ← Cek data
        </button>
      </div>
      {crawl ? (
        <div style={{ marginTop: 14 }} aria-live="polite">
          {crawl.status === "queued" || crawl.status === "running" ? (
            <>
              <div className="alert ok">
                <IconClock /> {crawl.phase || "berjalan"}… jangan tutup halaman.
              </div>
              <div className="progress" role="progressbar" aria-label="Crawl sedang berjalan">
                <i />
              </div>
            </>
          ) : crawl.status === "error" ? (
            <div className="alert err">
              <IconAlert /> Crawl gagal: {crawl.error}
            </div>
          ) : crawl.status === "cancelled" ? (
            <div className="alert err">
              <IconAlert /> Crawl dibatalkan.
            </div>
          ) : (
            <div className="alert ok">
              <IconCheck /> Selesai: {crawl.result_count} lowongan ({crawl.seconds.toFixed(1)}s).{" "}
              <a onClick={onView}>Lihat hasil →</a>
            </div>
          )}
          {crawl.status === "done" && crawl.notes?.length ? (
            <ul className="muted" style={{ marginTop: 8, fontSize: 13, paddingLeft: 18 }}>
              {crawl.notes.map((note, i) => (
                <li key={i}>{note}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

/* =========================================================================
 * Results
 * ====================================================================== */
function scoreClass(v: number) {
  return v >= 70 ? "s-good" : v >= 50 ? "s-mid" : "s-bad";
}
function fmtDist(v: number | null | undefined) {
  return v === null || v === undefined ? "—" : `${Number(v).toFixed(1)} km`;
}
function dropReason(j: Job, radius: number) {
  if (j.distance_km !== null && j.distance_km !== undefined && radius > 0 && j.distance_km > radius) {
    return `di luar radius (${Number(j.distance_km).toFixed(1)} km)`;
  }
  if ((j.flags ?? []).length) return (j.flags ?? []).join(", ");
  return "di bawah skor minimum";
}
function fmtPosted(j: Job) {
  if (j.posted_days !== null && j.posted_days !== undefined) {
    const d = Number(j.posted_days);
    if (d < 1) return "hari ini";
    if (d < 30) return `${Math.round(d)} hari lalu`;
    return `${Math.round(d / 30)} bln lalu`;
  }
  return j.posted_raw || "—";
}

function ResultsSkeleton() {
  return (
    <main className="wrap" aria-busy="true" aria-label="Memuat hasil">
      <div className="cards">
        {[0, 1, 2, 3].map((i) => (
          <div className="card" key={i}>
            <div className="skeleton" style={{ height: 11, width: "55%" }} />
            <div className="skeleton" style={{ height: 22, width: "40%", marginTop: 8 }} />
          </div>
        ))}
      </div>
      <div className="skeleton" style={{ height: 62, borderRadius: 10, marginBottom: 18 }} />
      <div style={{ display: "grid", gap: 10 }}>
        {[0, 1, 2, 3, 4, 5].map((i) => (
          <div className="skeleton" key={i} style={{ height: 44, borderRadius: 8 }} />
        ))}
      </div>
    </main>
  );
}

function Results({ jobs, onReload }: { jobs: JobsResponse | null; onReload: () => void }) {
  const [q, setQ] = useState("");
  const [source, setSource] = useState("");
  const [minScore, setMinScore] = useState(0);
  const [maxDist, setMaxDist] = useState(60);
  const [sort, setSort] = useState("score");
  const [open, setOpen] = useState<Set<string>>(new Set());

  const rows = jobs?.jobs ?? [];
  const passedRows = rows.filter((j) => j.passed_filter !== false);
  const droppedRows = rows.filter((j) => j.passed_filter === false);
  const sources = [...new Set(passedRows.map((j) => j.source).filter(Boolean))] as string[];

  const visible = passedRows
    .filter((j) => {
      if (j.score < minScore) return false;
      if (source && j.source !== source) return false;
      const d = j.distance_km;
      if (d === null || d === undefined) {
        if (maxDist < 60) return false;
      } else if (d > maxDist) return false;
      if (q) {
        const hay = `${j.title} ${j.company ?? ""} ${j.area ?? ""} ${j.location_raw ?? ""} ${j.description ?? ""}`.toLowerCase();
        if (!hay.includes(q.toLowerCase())) return false;
      }
      return true;
    })
    .sort((a, b) => {
      if (sort === "score") return b.score - a.score;
      if (sort === "dist") return (a.distance_km ?? 1e9) - (b.distance_km ?? 1e9);
      if (sort === "fresh") return (a.posted_days ?? 1e9) - (b.posted_days ?? 1e9);
      return (a.title || "").localeCompare(b.title || "");
    });

  function toggle(key: string) {
    setOpen((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  function exportCsv() {
    const cols = ["score", "title", "company", "area", "distance_km", "posted_days", "employment_type", "salary_raw", "source", "url", "reasons"];
    const head = ["Skor", "Judul", "Perusahaan", "Area", "Jarak_km", "Umur_hari", "Tipe", "Gaji", "Portal", "URL", "Alasan"];
    const quote = (v: unknown) => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const lines = [head.map(quote).join(",")];
    visible.forEach((j) => {
      lines.push(
        cols
          .map((c) => {
            const value = c === "reasons" ? (j.reasons ?? []).join(" | ") : (j as unknown as Record<string, unknown>)[c];
            return quote(value);
          })
          .join(","),
      );
    });
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "jobradar-filtered.csv";
    a.click();
    URL.revokeObjectURL(a.href);
  }

  if (!jobs) return <ResultsSkeleton />;

  const avg = visible.length ? visible.reduce((a, r) => a + r.score, 0) / visible.length : 0;
  const dists = visible.map((r) => r.distance_km).filter((v): v is number => v !== null && v !== undefined);

  return (
    <main className="wrap">
      <div className="cards">
        <div className="card">
          <div className="k">Lowongan</div>
          <div className="v">
            {visible.length}
            <small> / {passedRows.length}</small>
          </div>
        </div>
        <div className="card">
          <div className="k">Skor rata-rata</div>
          <div className="v">{avg.toFixed(1)}</div>
        </div>
        <div className="card">
          <div className="k">Terdekat</div>
          <div className="v">{dists.length ? `${Math.min(...dists).toFixed(1)} km` : "—"}</div>
        </div>
        <div className="card">
          <div className="k">Profil</div>
          <div className="v" style={{ fontSize: 14 }}>
            {jobs.meta.profile || "—"}
          </div>
        </div>
        {droppedRows.length ? (
          <div className="card">
            <div className="k">Mentah (luar filter)</div>
            <div className="v">
              {droppedRows.length}
              <small> / {rows.length}</small>
            </div>
          </div>
        ) : null}
      </div>

      <div className="controls">
        <div>
          <label htmlFor="f-q">Cari</label>
          <input id="f-q" value={q} onChange={(e) => setQ(e.target.value)} placeholder="judul / perusahaan / area" />
        </div>
        <div>
          <label htmlFor="f-source">Portal</label>
          <select id="f-source" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">semua portal</option>
            {sources.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </div>
        <div>
          <label htmlFor="f-minscore">Skor minimum: {minScore}</label>
          <input id="f-minscore" type="range" min={0} max={100} value={minScore} onChange={(e) => setMinScore(Number(e.target.value))} />
        </div>
        <div>
          <label htmlFor="f-maxdist">Jarak maksimum: {maxDist >= 60 ? "semua" : `${maxDist} km`}</label>
          <input id="f-maxdist" type="range" min={1} max={60} value={maxDist} onChange={(e) => setMaxDist(Number(e.target.value))} />
        </div>
        <div>
          <label htmlFor="f-sort">Urutkan</label>
          <select id="f-sort" value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="score">Skor tertinggi</option>
            <option value="dist">Jarak terdekat</option>
            <option value="fresh">Paling baru</option>
            <option value="title">Judul A→Z</option>
          </select>
        </div>
        <div className="controls-actions">
          <div className="row">
            <button className="btn" onClick={exportCsv}>
              <IconDownload /> CSV
            </button>
            <button className="btn" onClick={onReload}>
              <IconRefresh /> Muat ulang
            </button>
          </div>
        </div>
      </div>

      {visible.length === 0 ? (
        <div className="empty">
          Belum ada lowongan yang lolos filter.
          <div className="empty-act">
            <a className="btn" href="/dashboard">
              Jalankan crawl dari tab Wizard
            </a>
          </div>
        </div>
      ) : (
        <div className="joblist">
          {visible.map((j, i) => {
            const key = `${j.source}-${j.source_id || i}`;
            const isOpen = open.has(key);
            const cls = scoreClass(j.score);
            const detailId = `detail-${key}`;
            const pct = Math.min(100, Math.max(0, j.score));
            return (
              <article className="jobcard" key={key}>
                <div className="jobcard-head">
                  <div className={`jobscore ${cls}`} style={{ "--p": pct } as CSSProperties} aria-hidden="true">
                    <span>{j.score.toFixed(0)}</span>
                  </div>
                  <div className="jobcard-main">
                    <div className="jobcard-title">
                      {j.url ? (
                        <a href={j.url} target="_blank" rel="noopener noreferrer">
                          {j.title}
                        </a>
                      ) : (
                        j.title
                      )}
                    </div>
                    <div className="jobcard-company">{j.company || "perusahaan tidak diketahui"}</div>
                    <div className="jobcard-meta">
                      {j.area || j.location_raw ? <span className="chip">{j.area || j.location_raw}</span> : null}
                      {j.distance_km !== null && j.distance_km !== undefined ? (
                        <span className="chip near">{fmtDist(j.distance_km)}</span>
                      ) : null}
                      <span className="chip fresh">{fmtPosted(j)}</span>
                      {j.employment_type ? <span className="chip">{j.employment_type}</span> : null}
                      {j.salary_raw ? <span className="chip salary">{j.salary_raw}</span> : null}
                      {[j.source, ...(j.also_on ?? [])].filter(Boolean).map((s) => (
                        <span className="chip src" key={s}>
                          {s}
                        </span>
                      ))}
                    </div>
                    {(j.reasons ?? []).length ? (
                      <ul className="jobcard-reasons">
                        {(j.reasons ?? []).slice(0, 3).map((r, idx) => (
                          <li key={idx}>{r}</li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                </div>
                <div className="jobcard-foot">
                  <button
                    type="button"
                    className="btn btn-sm"
                    aria-expanded={isOpen}
                    aria-controls={detailId}
                    onClick={() => toggle(key)}
                  >
                    {isOpen ? "Tutup rincian" : "Lihat rincian skor"}
                  </button>
                  {j.url ? (
                    <a className="btn btn-sm" href={j.url} target="_blank" rel="noopener noreferrer">
                      Buka lowongan ↗
                    </a>
                  ) : (
                    <span className="pill" style={{ color: "var(--bad)", background: "var(--bad-soft)", borderColor: "var(--bad-line)" }}>
                      link tidak tersedia
                    </span>
                  )}
                </div>
                {isOpen ? (
                  <div className="jobcard-detail" id={detailId}>
                    <JobDetail job={j} weights={jobs.meta.weights} />
                  </div>
                ) : null}
              </article>
            );
          })}
        </div>
      )}
      <div className="legend">
        Buka rincian untuk melihat deskripsi, pecahan skor per komponen, gaji, tipe kerja, dan link asli lowongan.
      </div>

      {droppedRows.length ? (
        <div style={{ marginTop: 28 }}>
          <h2 style={{ marginBottom: 4 }}>Lowongan mentah — di luar filter ({droppedRows.length})</h2>
          <p className="hint" style={{ marginTop: 0 }}>
            Ditemukan portal tetapi tidak lolos radius {jobs.meta.radius_km ? `${jobs.meta.radius_km} km` : "yang ditentukan"} atau
            skor minimum. Tetap ditampilkan agar Anda bisa menilai sendiri.
          </p>
          <div className="joblist">
            {[...droppedRows]
              .sort((a, b) => b.score - a.score)
              .map((j, i) => {
                const key = `raw-${j.source}-${j.source_id || i}`;
                const pct = Math.min(100, Math.max(0, j.score));
                return (
                  <article className="jobcard" key={key}>
                    <div className="jobcard-head">
                      <div className={`jobscore ${scoreClass(j.score)}`} style={{ "--p": pct } as CSSProperties} aria-hidden="true">
                        <span>{j.score.toFixed(0)}</span>
                      </div>
                      <div className="jobcard-main">
                        <div className="jobcard-title">
                          {j.url ? (
                            <a href={j.url} target="_blank" rel="noopener noreferrer">
                              {j.title}
                            </a>
                          ) : (
                            j.title
                          )}
                        </div>
                        <div className="jobcard-company">{j.company || "perusahaan tidak diketahui"}</div>
                        <div className="jobcard-meta">
                          {j.area || j.location_raw ? <span className="chip">{j.area || j.location_raw}</span> : null}
                          {j.distance_km !== null && j.distance_km !== undefined ? <span className="chip">{fmtDist(j.distance_km)}</span> : null}
                          {[j.source, ...(j.also_on ?? [])].filter(Boolean).map((s) => (
                            <span className="chip src" key={s}>
                              {s}
                            </span>
                          ))}
                          <span className="chip">{dropReason(j, jobs.meta.radius_km)}</span>
                        </div>
                      </div>
                    </div>
                  </article>
                );
              })}
          </div>
        </div>
      ) : null}
    </main>
  );
}

function JobDetail({ job, weights }: { job: Job; weights: Record<string, number> }) {
  const breakdown = job.breakdown ?? {};
  return (
    <div className="detailBox">
      <div>
        <h4>Deskripsi</h4>
        {job.description ? (
          <div className="desc">{job.description}</div>
        ) : (
          <div className="co">Deskripsi tidak tersedia dari portal ini.</div>
        )}
        <h4 style={{ marginTop: 14 }}>Kenapa cocok</h4>
        {(job.reasons ?? []).length ? (
          <ul className="reasons">
            {(job.reasons ?? []).map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        ) : (
          <div className="co">Tidak ada alasan tercatat.</div>
        )}
      </div>
      <div>
        <h4>Rincian skor (0–100)</h4>
        <div className="comp">
          {COMPONENTS.map(([key, label]) => {
            const v = breakdown[key];
            if (v === undefined || v === null) return null;
            const pct = Math.max(0, Math.min(100, v * 100));
            const w = weights[key] ? ` · bobot ${Math.round(weights[key] * 100)}%` : "";
            return (
              <div className="row" key={key}>
                <span className="lab">
                  {label}
                  {w}
                </span>
                <span className="track">
                  <i style={{ width: `${pct}%` }} />
                </span>
                <span className="pc">{pct.toFixed(0)}</span>
              </div>
            );
          })}
        </div>
        <h4 style={{ marginTop: 14 }}>Detail lowongan</h4>
        <div className="kv">
          <div className="k">Gaji</div>
          <div>{job.salary_raw || "—"}</div>
          <div className="k">Tipe kerja</div>
          <div>{job.employment_type || "—"}</div>
          <div className="k">Sistem kerja</div>
          <div>{job.work_mode || "—"}</div>
          <div className="k">Lokasi asli</div>
          <div>{job.location_raw || "—"}</div>
          <div className="k">Jarak</div>
          <div>{fmtDist(job.distance_km)}</div>
          <div className="k">Diposting</div>
          <div>{fmtPosted(job)}</div>
          <div className="k">Portal</div>
          <div>{[job.source, ...(job.also_on ?? [])].filter(Boolean).join(", ")}</div>
        </div>
        {job.url ? (
          <div className="actions">
            <a className="btn" href={job.url} target="_blank" rel="noopener noreferrer">
              ↗ Buka lowongan
            </a>
          </div>
        ) : (
          <div className="actions">
            <span className="pill" style={{ color: "var(--bad)", background: "var(--bad-soft)", borderColor: "var(--bad-line)" }}>
              link tidak tersedia
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
