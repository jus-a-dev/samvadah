import Link from "next/link";

export function Wordmark() {
  return (
    <span className="flex items-baseline gap-2">
      <span className="text-xl font-semibold tracking-tight">Samvadah</span>
      <span lang="sa" className="text-muted">
        संवादः
      </span>
    </span>
  );
}

export function SiteHeader() {
  return (
    <header className="border-b border-line">
      <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-x-6 gap-y-1 px-5 py-3">
        <Link href="/">
          <Wordmark />
        </Link>
        <nav aria-label="Main" className="flex gap-5">
          <Link href="/new" className="py-2 underline-offset-4 hover:underline">
            New interview
          </Link>
          <Link href="/history" className="py-2 underline-offset-4 hover:underline">
            History
          </Link>
        </nav>
      </div>
    </header>
  );
}

export function Page({ children, narrow = false }: { children: React.ReactNode; narrow?: boolean }) {
  return (
    <>
      <SiteHeader />
      <main id="main" className={`mx-auto px-5 pt-10 pb-20 ${narrow ? "max-w-3xl" : "max-w-5xl"}`}>
        {children}
      </main>
    </>
  );
}
