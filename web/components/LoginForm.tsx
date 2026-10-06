"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";

export default function LoginForm() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const login = mode === "login";

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const res = await fetch(`/api/auth/${mode}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(login ? { email, password } : { email, password, name }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(data.error || data.detail || "Gagal masuk");
        return;
      }
      router.replace("/dashboard");
      router.refresh();
    } catch {
      setError("Tidak bisa menghubungi server");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="panel">
      <h2>{login ? "Masuk" : "Daftar"}</h2>
      <p className="hint">
        {login
          ? "Login untuk mengelola profil CV dan hasil crawl Anda sendiri."
          : "Setiap user punya profil, cache, dan hasil crawl sendiri."}
      </p>
      {error ? (
        <div className="alert err" role="alert">
          {error}
        </div>
      ) : null}
      <form onSubmit={submit}>
        {!login ? (
          <div className="field">
            <label htmlFor="login-name">Nama</label>
            <input
              id="login-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Nama lengkap"
              autoComplete="name"
            />
          </div>
        ) : null}
        <div className="field">
          <label htmlFor="login-email">Email</label>
          <input
            id="login-email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            placeholder="nama@email.com"
            autoComplete="email"
            autoFocus
          />
        </div>
        <div className="field">
          <label htmlFor="login-password">Password</label>
          <input
            id="login-password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            placeholder="minimal 6 karakter"
            autoComplete={login ? "current-password" : "new-password"}
          />
        </div>
        <div className="row">
          <button className="btn primary" type="submit" disabled={busy}>
            {busy ? "Memproses…" : login ? "Masuk" : "Daftar"}
          </button>
        </div>
      </form>
      <div className="muted" style={{ marginTop: 14, fontSize: 13 }}>
        {login ? "Belum punya akun? " : "Sudah punya akun? "}
        <a onClick={() => { setMode(login ? "register" : "login"); setError(""); }}>
          {login ? "Daftar" : "Masuk"}
        </a>
      </div>
    </div>
  );
}
