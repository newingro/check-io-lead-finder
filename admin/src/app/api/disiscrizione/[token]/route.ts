import { NextResponse } from "next/server";
import { unsubscribeToken } from "@/lib/unsubscribe";

type Context = { params: Promise<{ token: string }> };

/** Disiscrizione con un clic dal pulsante del programma di posta (intestazione List-Unsubscribe-Post). */
export async function POST(_request: Request, { params }: Context) {
  const { token } = await params;
  const ok = await unsubscribeToken(token);
  return new NextResponse(ok ? "Disiscrizione registrata." : "Link non valido.", {
    status: ok ? 200 : 404,
    headers: { "content-type": "text/plain; charset=utf-8" },
  });
}

/** Aperto dal browser: si mostra la pagina con la conferma. */
export async function GET(request: Request, { params }: Context) {
  const { token } = await params;
  return NextResponse.redirect(new URL(`/disiscrizione/${encodeURIComponent(token)}`, request.url));
}
