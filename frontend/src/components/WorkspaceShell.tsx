import { useState, type ReactNode } from 'react';
import { LiveCartPanel } from './LiveCartPanel';
import { TopNav } from './TopNav';

export function WorkspaceShell({
  children,
  showCart = true,
}: {
  children: ReactNode;
  showCart?: boolean;
}) {
  const [mobileCartOpen, setMobileCartOpen] = useState(false);

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <TopNav onOpenMobileCart={showCart ? () => setMobileCartOpen(true) : undefined} />

      <main className="mx-auto max-w-[1280px] px-4 py-6">
        {showCart ? (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div className="lg:col-span-8">{children}</div>
            <div className="hidden lg:col-span-4 lg:block">
              <div className="sticky top-20">
                <LiveCartPanel />
              </div>
            </div>
          </div>
        ) : (
          children
        )}
      </main>

      {showCart && mobileCartOpen && (
        <div
          role="dialog"
          aria-label="Mobile Cart Drawer"
          className="fixed inset-0 z-50 flex justify-end bg-slate-900/40 lg:hidden"
        >
          <div className="h-full w-full max-w-sm overflow-y-auto bg-slate-50 p-4 shadow-xl">
            <div className="mb-3 flex justify-end">
              <button
                type="button"
                onClick={() => setMobileCartOpen(false)}
                className="rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-semibold text-slate-700"
              >
                Close Cart
              </button>
            </div>
            <LiveCartPanel />
          </div>
        </div>
      )}
    </div>
  );
}
