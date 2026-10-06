import { redirect } from "next/navigation";

import { Wordmark } from "@/components/Brand";
import LoginForm from "@/components/LoginForm";
import { authToken } from "@/lib/backend";

function Check() {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d="M20 6 9 17l-5-5" />
    </svg>
  );
}

export default async function LoginPage() {
  const token = await authToken();
  if (token) redirect("/dashboard");
  return (
    <main className="wrap">
      <div className="auth">
        <aside className="auth-aside">
          <Wordmark />
          <div>
            <h2>Temukan kerja yang dekat, dengan skor yang jujur.</h2>
            <p>Unggah CV sekali, lalu lacak lowongan dari portal Indonesia dengan jarak nyata.</p>
          </div>
          <ul>
            <li>
              <Check /> 6 portal Indonesia dalam satu alur
            </li>
            <li>
              <Check /> Skor yang bisa Anda telusuri
            </li>
            <li>
              <Check /> Profil &amp; hasil terpisah per akun
            </li>
          </ul>
        </aside>
        <div className="auth-form">
          <LoginForm />
        </div>
      </div>
    </main>
  );
}
