import { Link, NavLink } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import { useCart } from '../context/CartContext';

export function TopNav({ onOpenMobileCart }: { onOpenMobileCart?: () => void }) {
  const { user, logout } = useAuth();
  const { cart } = useCart();
  const itemCount = cart.items.reduce((sum, item) => sum + item.quantity, 0);

  const navClass = ({ isActive }: { isActive: boolean }) =>
    `rounded-md px-3 py-1.5 text-sm font-medium transition-colors ${
      isActive
        ? 'bg-orange-50 text-orange-700'
        : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
    }`;

  return (
    <header className="sticky top-0 z-30 border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-[1280px] flex-wrap items-center justify-between gap-3 px-4 py-3">
        <div className="flex items-center gap-4">
          <Link to="/discover" className="flex items-center gap-2">
            <span className="inline-flex h-8 w-8 items-center justify-center rounded-lg bg-orange-600 text-sm font-bold text-white">
              TG
            </span>
            <span className="text-base font-semibold tracking-tight text-slate-900">
              Twiggy Genie
            </span>
          </Link>

          {user && (
            <nav aria-label="Primary" className="hidden items-center gap-1 md:flex">
              <NavLink to="/discover" className={navClass}>
                Discover
              </NavLink>
              <NavLink to="/genie" className={navClass}>
                Genie
              </NavLink>
              <NavLink to="/orders" className={navClass}>
                Orders
              </NavLink>
              <NavLink to="/profile" className={navClass}>
                Profile
              </NavLink>
            </nav>
          )}
        </div>

        {user && (
          <div className="flex flex-wrap items-center gap-2">
            <Link
              to="/profile"
              className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
              title="Active safety profile"
            >
              <span className="uppercase">{user.diet}</span>
              <span aria-hidden="true">·</span>
              <span>{user.city}</span>
              <span aria-hidden="true">·</span>
              <span>
                Allergens: {user.allergens.length > 0 ? user.allergens.join(', ') : 'none'}
              </span>
            </Link>

            {onOpenMobileCart && (
              <button
                type="button"
                onClick={onOpenMobileCart}
                className="rounded-md border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 lg:hidden"
              >
                Cart (<span className="tabular-nums">{itemCount}</span>)
              </button>
            )}

            <button
              type="button"
              onClick={logout}
              className="rounded-md border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-100 hover:text-slate-900"
            >
              Logout
            </button>
          </div>
        )}
      </div>

      {user && (
        <nav
          aria-label="Mobile Navigation"
          className="flex items-center gap-1 overflow-x-auto border-t border-slate-100 px-4 py-2 md:hidden"
        >
          <NavLink to="/discover" className={navClass}>
            Discover
          </NavLink>
          <NavLink to="/genie" className={navClass}>
            Genie
          </NavLink>
          <NavLink to="/orders" className={navClass}>
            Orders
          </NavLink>
          <NavLink to="/profile" className={navClass}>
            Profile
          </NavLink>
        </nav>
      )}
    </header>
  );
}
