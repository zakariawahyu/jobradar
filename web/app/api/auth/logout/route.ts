import { NextResponse } from "next/server";

import { TOKEN_COOKIE, tokenCookieOptions } from "@/lib/backend";

export async function POST() {
  const out = NextResponse.json({ ok: true });
  out.cookies.set(TOKEN_COOKIE, "", { ...tokenCookieOptions(), maxAge: 0 });
  return out;
}
