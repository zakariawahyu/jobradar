import { NextRequest, NextResponse } from "next/server";

import { BACKEND_URL, authToken } from "@/lib/backend";

type Ctx = { params: Promise<{ path: string[] }> };

async function forward(req: NextRequest, ctx: Ctx): Promise<Response> {
  const token = await authToken();
  if (!token) {
    return NextResponse.json({ error: "perlu login" }, { status: 401 });
  }
  const { path } = await ctx.params;
  const target = `${BACKEND_URL}/api/${path.join("/")}${req.nextUrl.search}`;

  const headers = new Headers();
  headers.set("Authorization", `Bearer ${token}`);
  const contentType = req.headers.get("content-type");
  if (contentType) headers.set("Content-Type", contentType);

  const init: RequestInit = { method: req.method, headers, cache: "no-store" };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = await req.arrayBuffer();
  }

  const res = await fetch(target, init);
  const body = await res.arrayBuffer();
  return new NextResponse(body, {
    status: res.status,
    headers: { "Content-Type": res.headers.get("content-type") ?? "application/json" },
  });
}

export const GET = (req: NextRequest, ctx: Ctx) => forward(req, ctx);
export const POST = (req: NextRequest, ctx: Ctx) => forward(req, ctx);
export const PUT = (req: NextRequest, ctx: Ctx) => forward(req, ctx);
export const PATCH = (req: NextRequest, ctx: Ctx) => forward(req, ctx);
export const DELETE = (req: NextRequest, ctx: Ctx) => forward(req, ctx);
