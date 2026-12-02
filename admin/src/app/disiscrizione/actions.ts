"use server";

import { redirect } from "next/navigation";
import { TOKEN, unsubscribeToken } from "@/lib/unsubscribe";

export async function unsubscribe(formData: FormData) {
  const token = String(formData.get("token") ?? "");
  if (!TOKEN.test(token)) redirect("/disiscrizione/non-valido?errore=1");
  const ok = await unsubscribeToken(token);
  redirect(`/disiscrizione/${token}?${ok ? "fatto=1" : "errore=1"}`);
}
