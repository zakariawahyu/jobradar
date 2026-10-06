import { NextResponse } from "next/server";

import { authToken, backendJson } from "@/lib/backend";
import type { Me } from "@/lib/types";

export async function GET() {
  const token = await authToken();
  if (!token) {
    return NextResponse.json({ user: null }, { status: 401 });
  }
  const { status, data } = await backendJson<Me>("/api/auth/me", {}, token);
  return NextResponse.json(data, { status });
}
