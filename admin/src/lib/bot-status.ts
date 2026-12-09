/** Stato del bot dal suo segnale di vita (ogni 5 minuti): oltre 15 minuti di silenzio è spento. */
export const BOT_SILENCE_MINUTES = 15;

export type BotStatus = { kind: "acceso"; minutes: number } | { kind: "spento"; since: string } | { kind: "sconosciuto" };

export function botStatus(seenAt: string | null | undefined, now: Date = new Date()): BotStatus {
  if (!seenAt) return { kind: "sconosciuto" };
  const minutes = Math.max(0, Math.floor((now.getTime() - new Date(seenAt).getTime()) / 60000));
  return minutes <= BOT_SILENCE_MINUTES ? { kind: "acceso", minutes } : { kind: "spento", since: seenAt };
}
