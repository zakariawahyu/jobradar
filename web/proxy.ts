import { NextRequest, NextResponse } from "next/server";

const TOKEN_COOKIE = "jr_token";

/**
 * Route guard for /dashboard. Next.js 16 renamed middleware to proxy.
 * This is a cheap cookie-presence check; real verification happens on the
 * backend for every API call.
 */
export function proxy(req: NextRequest) {
  if (req.nextUrl.pathname.startsWith("/dashboard")) {
    const token = req.cookies.get(TOKEN_COOKIE)?.value;
    if (!token) {
      return NextResponse.redirect(new URL("/login", req.url));
    }
  }
  return NextResponse.next();
}

export const config = { matcher: ["/dashboard/:path*"] };
