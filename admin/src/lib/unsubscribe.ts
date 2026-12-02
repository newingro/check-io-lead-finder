import "server-only";
import { createAdminClient } from "@/lib/supabase/admin";

export const TOKEN = /^[0-9a-f]{64}$/;

/** Registra la disiscrizione dal link nell'email. Chi riceve non ha un account: si usa la chiave del server. */
export async function unsubscribeToken(token: string): Promise<boolean> {
  if (!TOKEN.test(token)) return false;
  try {
    const { data, error } = await createAdminClient().rpc("email_disiscrivi", { p_token: token });
    return !error && data === true;
  } catch {
    return false;
  }
}
