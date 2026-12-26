export function HomePage() {
  return (
    <main className="mx-auto max-w-5xl px-4 py-10">
      <section className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <span className="inline-flex items-center rounded-full bg-orange-100 px-2.5 py-0.5 text-xs font-medium text-orange-700">
          Phase 1 Foundation
        </span>
        <h1 className="mt-3 text-2xl font-semibold text-slate-900">Twiggy Genie</h1>
        <p className="mt-2 text-sm text-slate-600">
          Project foundation initialized. Authentication, catalog discovery, cart, confirmation
          state machine, MCP tools, and Genie UI will be added in subsequent phases.
        </p>
      </section>
    </main>
  );
}
