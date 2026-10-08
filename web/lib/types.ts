export type SkillGroup = { name: string; weight: number; terms: string[] };

export type Center = { label: string; lat: number; lon: number; radius_km: number };

export type Profile = {
  name: string;
  headline?: string;
  years_experience: number;
  seniority?: string;
  titles_primary: string[];
  titles_secondary: string[];
  titles_exclude: string[];
  keywords: string[];
  skill_groups: SkillGroup[];
  work_modes: string[];
  center: Center;
  weights?: Record<string, number>;
  [key: string]: unknown;
};

export type Warning = { level: string; field: string; message: string };

export type User = { id: string; email: string; name: string };

export type Me = {
  user: User;
  profile: Profile | null;
  warnings: Warning[];
};

export type Check = { id: string; label: string; status: string; detail: string };

export type Preflight = {
  ok: boolean;
  checks: Check[];
  sources: string[];
  error?: string | null;
};

export type Crawl = {
  id: string;
  status: "queued" | "running" | "done" | "error" | "cancelled";
  phase: string;
  result_count: number;
  notes: string[];
  error: string;
  seconds: number;
};

export type Job = {
  score: number;
  title: string;
  company?: string;
  area?: string;
  location_raw?: string;
  url?: string;
  distance_km?: number | null;
  posted_days?: number | null;
  posted_raw?: string;
  employment_type?: string;
  salary_raw?: string;
  work_mode?: string;
  source?: string;
  source_id?: string;
  also_on?: string[];
  description?: string;
  breakdown?: Record<string, number>;
  reasons?: string[];
  flags?: string[];
  years_required?: number | null;
  geo_confidence?: number;
  /** false = lowongan mentah yang tidak lolos filter radius/skor. */
  passed_filter?: boolean;
};

export type JobsResponse = {
  meta: {
    profile: string;
    center: string;
    radius_km: number;
    total_jobs: number;
    passed_jobs: number;
    weights: Record<string, number>;
    notes: string[];
    crawl_id?: string | null;
    /** Fingerprint of the profile the returned rows belong to. */
    profile_hash?: string;
    /** Rows stored for an earlier profile, hidden from this list. */
    stale_jobs?: number;
  };
  jobs: Job[];
};

export type Area = { label: string; distance_km: number };
export type AreasResponse = { center: Center; radius_km: number; areas: Area[] };
