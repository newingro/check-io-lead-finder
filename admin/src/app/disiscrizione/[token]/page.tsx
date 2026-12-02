import type { Metadata } from "next";
import Image from "next/image";
import { unsubscribe } from "@/app/disiscrizione/actions";
import { TOKEN } from "@/lib/unsubscribe";

export const metadata: Metadata = { title: "Disiscrizione", robots: { index: false, follow: false } };

/** Pagina pubblica del link «clicca qui» nelle email: chiede conferma (i controlli antispam aprono i link da soli). */
export default async function UnsubscribePage({
  params,
  searchParams,
}: {
  params: Promise<{ token: string }>;
  searchParams: Promise<{ fatto?: string; errore?: string }>;
}) {
  const { token } = await params;
  const { fatto, errore } = await searchParams;
  const valid = TOKEN.test(token);
  return (
    <main className="flex min-h-svh items-center justify-center bg-navy-950 px-4 py-12">
      <div className="w-full max-w-md">
        <div className="mb-8 flex justify-center">
          <Image src="/brand/logo-wordmark-white.png" alt="CHECK-iO" width={1337} height={309} className="h-auto w-40" priority />
        </div>
        <div className="card p-6 sm:p-8">
          {fatto ? (
            <>
              <h1 className="text-xl font-semibold text-navy-900">Fatto: non ti scriveremo più</h1>
              <p className="mt-3 text-sm text-slate">
                Il tuo indirizzo è nell&apos;elenco di chi non vuole essere contattato da CHECK-iO. Scusa il disturbo.
              </p>
            </>
          ) : errore || !valid ? (
            <>
              <h1 className="text-xl font-semibold text-navy-900">Link non valido</h1>
              <p className="mt-3 text-sm text-slate">
                Non riusciamo a riconoscere questo link. Scrivi a{" "}
                <a href="mailto:info@check-io.it?subject=Disiscrizione" className="underline underline-offset-4">info@check-io.it</a>{" "}
                con oggetto «Disiscrizione» e ti togliamo noi dall&apos;elenco.
              </p>
            </>
          ) : (
            <>
              <h1 className="text-xl font-semibold text-navy-900">Non vuoi più ricevere le nostre email?</h1>
              <p className="mt-3 text-sm text-slate">Conferma con il pulsante: non ti contatteremo più, né via email né in altro modo.</p>
              <form action={unsubscribe} className="mt-6">
                <input type="hidden" name="token" value={token} />
                <button type="submit" className="inline-flex min-h-11 w-full items-center justify-center rounded-md bg-navy-900 px-4 text-sm font-semibold text-white hover:bg-navy-700">
                  Non voglio più ricevere email
                </button>
              </form>
            </>
          )}
        </div>
      </div>
    </main>
  );
}
