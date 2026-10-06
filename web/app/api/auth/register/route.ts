import { NextRequest, NextResponse } from "next/server";

import { BACKEND_URL, TOKEN_COOKIE, tokenCookieOptions } from "@/lib/backend";

export async function POST(req: NextRequest) {
  const body = await req.json().catch(() => ({}));
  const res = await fetch(`${BACKEND_URL}/api/auth/register`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    cache: "no-store",
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    return NextResponse.json({ error: data?.detail ?? "Registrasi gagal" }, { status: res.status });
  }
  const out = NextResponse.json({ user: data.user }, { status: 201 });
  out.cookies.set(TOKEN_COOKIE, data.access_token, tokenCookieOptions());
  return out;
}
