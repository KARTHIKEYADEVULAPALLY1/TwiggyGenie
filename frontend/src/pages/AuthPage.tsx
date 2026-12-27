import { useState, type FormEvent } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import { ApiClientError } from '../api/client';
import { useAuth } from '../context/AuthContext';
import type { DietType } from '../types/api';

const CITIES = ['Bengaluru', 'Mumbai', 'Delhi', 'Hyderabad', 'Chennai', 'Pune'];
const ALLERGENS = ['peanut', 'tree_nut', 'dairy', 'gluten', 'soy', 'egg', 'shellfish'];
const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function validateEmail(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) {
    return 'Please enter your email address.';
  }
  if (!EMAIL_PATTERN.test(trimmed)) {
    return 'Please enter a valid email address (e.g. you@example.com).';
  }
  return null;
}

function validatePassword(raw: string, mode: 'login' | 'register'): string | null {
  if (!raw) {
    return 'Please enter your password.';
  }
  if (mode === 'register' && raw.length < 8) {
    return 'Password must be at least 8 characters long.';
  }
  return null;
}

function formatServerAuthError(err: unknown, mode: 'login' | 'register'): string {
  if (err instanceof ApiClientError) {
    const trimmed = err.message.trim();
    const isGenericHttp = /^Request failed with status \d+$/i.test(trimmed);
    if (err.status === 401) {
      return !isGenericHttp && trimmed
        ? trimmed
        : 'Invalid email or password. Please check your credentials and try again.';
    }
    if (err.status === 400 || err.status === 409 || err.status === 422) {
      if (!isGenericHttp && trimmed) {
        return trimmed;
      }
      return mode === 'login'
        ? 'Invalid login request. Please check your email and password.'
        : 'Could not create account. Please verify your details and try again.';
    }
    return trimmed || 'Authentication failed. Please try again.';
  }
  if (err instanceof Error && err.message.trim()) {
    return err.message;
  }
  return 'Authentication failed. Please try again.';
}

export function AuthPage() {
  const { user, login, register } = useAuth();
  const navigate = useNavigate();

  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [diet, setDiet] = useState<DietType>('veg');
  const [selectedAllergens, setSelectedAllergens] = useState<string[]>([]);
  const [city, setCity] = useState('Bengaluru');
  const [budgetText, setBudgetText] = useState('');
  const [deliveryAddress, setDeliveryAddress] = useState('');

  const [emailError, setEmailError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);
  const [budgetError, setBudgetError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const [forgotOpen, setForgotOpen] = useState(false);
  const [resetEmail, setResetEmail] = useState('');
  const [resetEmailError, setResetEmailError] = useState<string | null>(null);
  const [resetSubmittedEmail, setResetSubmittedEmail] = useState<string | null>(null);

  if (user) {
    return <Navigate to="/discover" replace />;
  }

  const switchMode = (nextMode: 'login' | 'register') => {
    setMode(nextMode);
    setError(null);
    setEmailError(null);
    setPasswordError(null);
    setBudgetError(null);
    setShowPassword(false);
    setForgotOpen(false);
    setResetEmailError(null);
    setResetSubmittedEmail(null);
  };

  const toggleAllergen = (alg: string) => {
    setSelectedAllergens((prev) =>
      prev.includes(alg) ? prev.filter((item) => item !== alg) : [...prev, alg],
    );
  };

  const handleOpenForgotPassword = () => {
    setForgotOpen((prev) => {
      const next = !prev;
      if (next) {
        setResetEmail((current) => current || email.trim());
        setResetEmailError(null);
        setResetSubmittedEmail(null);
      }
      return next;
    });
  };

  const handleResetSubmit = (e: FormEvent) => {
    e.preventDefault();
    const validationErr = validateEmail(resetEmail);
    if (validationErr) {
      setResetEmailError(validationErr);
      setResetSubmittedEmail(null);
      return;
    }
    setResetEmailError(null);
    setResetSubmittedEmail(resetEmail.trim());
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);

    const nextEmailError = validateEmail(email);
    const nextPasswordError = validatePassword(password, mode);

    let parsedBudget: number | null = null;
    let nextBudgetError: string | null = null;
    if (mode === 'register' && budgetText.trim() !== '') {
      parsedBudget = Number(budgetText.trim());
      if (!Number.isInteger(parsedBudget) || parsedBudget <= 0) {
        nextBudgetError =
          'Budget must be a positive whole number (INR), or left blank for no cap.';
      }
    }

    setEmailError(nextEmailError);
    setPasswordError(nextPasswordError);
    setBudgetError(nextBudgetError);

    if (nextEmailError || nextPasswordError || nextBudgetError) {
      return;
    }

    setSubmitting(true);
    try {
      if (mode === 'login') {
        await login(email.trim(), password);
      } else {
        await register({
          email: email.trim(),
          password,
          diet,
          allergens: selectedAllergens,
          city,
          budget: parsedBudget,
          delivery_address: deliveryAddress.trim() || null,
        });
      }
      navigate('/discover');
    } catch (err) {
      setError(formatServerAuthError(err, mode));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4 py-10">
      <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-6 text-center">
          <span className="inline-flex h-10 w-10 items-center justify-center rounded-lg bg-orange-600 text-sm font-bold text-white">
            TG
          </span>
          <h1 className="mt-2 text-xl font-bold text-slate-900">Twiggy Genie</h1>
          <p className="text-xs text-slate-500">
            Verified dietary &amp; allergen safe food ordering
          </p>
        </div>

        <div className="mb-5 grid grid-cols-2 rounded-lg bg-slate-100 p-1 text-xs font-semibold">
          <button
            type="button"
            onClick={() => switchMode('login')}
            className={`rounded-md py-2 ${
              mode === 'login' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600'
            }`}
          >
            Login
          </button>
          <button
            type="button"
            onClick={() => switchMode('register')}
            className={`rounded-md py-2 ${
              mode === 'register' ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600'
            }`}
          >
            Register
          </button>
        </div>

        {error && (
          <div
            role="alert"
            className="mb-4 rounded-md border border-red-300 bg-red-50 p-3 text-xs text-red-800"
          >
            {error}
          </div>
        )}

        <form noValidate onSubmit={(e) => void handleSubmit(e)} className="space-y-4">
          <div>
            <label htmlFor="auth-email" className="block text-xs font-medium text-slate-700">
              Email
            </label>
            <input
              id="auth-email"
              type="email"
              autoComplete="email"
              value={email}
              onChange={(e) => {
                setEmail(e.target.value);
                if (emailError) {
                  setEmailError(validateEmail(e.target.value));
                }
              }}
              aria-invalid={Boolean(emailError)}
              aria-describedby={emailError ? 'auth-email-error' : undefined}
              placeholder="you@example.com"
              className={`mt-1 w-full rounded-md border px-3 py-2 text-sm text-slate-900 focus:outline-none ${
                emailError
                  ? 'border-red-400 focus:border-red-500'
                  : 'border-slate-300 focus:border-orange-500'
              }`}
            />
            {emailError && (
              <p id="auth-email-error" role="alert" className="mt-1 text-xs text-red-600">
                {emailError}
              </p>
            )}
          </div>

          <div>
            <div className="flex items-center justify-between">
              <label htmlFor="auth-password" className="block text-xs font-medium text-slate-700">
                Password
              </label>
              {mode === 'login' && (
                <button
                  type="button"
                  onClick={handleOpenForgotPassword}
                  aria-expanded={forgotOpen}
                  className="text-xs font-medium text-orange-600 hover:text-orange-700 hover:underline focus:underline focus:outline-none"
                >
                  Forgot password?
                </button>
              )}
            </div>
            <div className="relative mt-1">
              <input
                id="auth-password"
                type={showPassword ? 'text' : 'password'}
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (passwordError) {
                    setPasswordError(validatePassword(e.target.value, mode));
                  }
                }}
                aria-invalid={Boolean(passwordError)}
                aria-describedby={passwordError ? 'auth-password-error' : undefined}
                placeholder={mode === 'register' ? 'Minimum 8 characters' : 'Password'}
                className={`w-full rounded-md border px-3 py-2 pr-10 text-sm text-slate-900 focus:outline-none ${
                  passwordError
                    ? 'border-red-400 focus:border-red-500'
                    : 'border-slate-300 focus:border-orange-500'
                }`}
              />
              <button
                type="button"
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? 'Hide password' : 'Show password'}
                aria-pressed={showPassword}
                className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-500 hover:text-slate-700 focus:text-orange-600 focus:outline-none"
              >
                {showPassword ? (
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    className="h-4 w-4"
                    aria-hidden="true"
                  >
                    <path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94" />
                    <path d="M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19" />
                    <line x1="1" y1="1" x2="23" y2="23" />
                    <path d="M14.12 14.12a3 3 0 1 1-4.24-4.24" />
                  </svg>
                ) : (
                  <svg
                    xmlns="http://www.w3.org/2000/svg"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    className="h-4 w-4"
                    aria-hidden="true"
                  >
                    <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                    <circle cx="12" cy="12" r="3" />
                  </svg>
                )}
              </button>
            </div>
            {passwordError && (
              <p id="auth-password-error" role="alert" className="mt-1 text-xs text-red-600">
                {passwordError}
              </p>
            )}
          </div>

          {mode === 'register' && (
            <>
              <div className="grid grid-cols-2 gap-3">
                <label className="block text-xs font-medium text-slate-700">
                  Dietary Profile
                  <select
                    value={diet}
                    onChange={(e) => setDiet(e.target.value as DietType)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
                  >
                    <option value="veg">Veg</option>
                    <option value="jain">Jain</option>
                    <option value="eggetarian">Eggetarian</option>
                    <option value="nonveg">Non-Veg</option>
                  </select>
                </label>

                <label className="block text-xs font-medium text-slate-700">
                  City
                  <select
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    className="mt-1 w-full rounded-md border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
                  >
                    {CITIES.map((c) => (
                      <option key={c} value={c}>
                        {c}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <fieldset>
                <legend className="text-xs font-medium text-slate-700">Allergens</legend>
                <div className="mt-1.5 flex flex-wrap gap-2">
                  {ALLERGENS.map((alg) => {
                    const checked = selectedAllergens.includes(alg);
                    return (
                      <label
                        key={alg}
                        className={`inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs ${
                          checked
                            ? 'border-red-300 bg-red-50 text-red-800'
                            : 'border-slate-200 bg-slate-50 text-slate-700'
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleAllergen(alg)}
                          className="sr-only"
                        />
                        {alg}
                      </label>
                    );
                  })}
                </div>
              </fieldset>

              <div>
                <label htmlFor="auth-budget" className="block text-xs font-medium text-slate-700">
                  Optional Budget Cap (INR, blank = none)
                </label>
                <input
                  id="auth-budget"
                  type="number"
                  value={budgetText}
                  onChange={(e) => {
                    setBudgetText(e.target.value);
                    if (budgetError) {
                      setBudgetError(null);
                    }
                  }}
                  aria-invalid={Boolean(budgetError)}
                  aria-describedby={budgetError ? 'auth-budget-error' : undefined}
                  placeholder="Leave blank for no cap"
                  className={`mt-1 w-full rounded-md border px-3 py-2 text-sm tabular-nums text-slate-900 focus:outline-none ${
                    budgetError
                      ? 'border-red-400 focus:border-red-500'
                      : 'border-slate-300 focus:border-orange-500'
                  }`}
                />
                {budgetError && (
                  <p id="auth-budget-error" role="alert" className="mt-1 text-xs text-red-600">
                    {budgetError}
                  </p>
                )}
              </div>

              <label className="block text-xs font-medium text-slate-700">
                Delivery Address (optional)
                <input
                  type="text"
                  value={deliveryAddress}
                  onChange={(e) => setDeliveryAddress(e.target.value)}
                  placeholder="Street, neighborhood..."
                  className="mt-1 w-full rounded-md border border-slate-300 px-3 py-2 text-sm text-slate-900 focus:border-orange-500 focus:outline-none"
                />
              </label>
            </>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full rounded-md bg-orange-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-orange-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {submitting
              ? mode === 'login'
                ? 'Signing in...'
                : 'Creating account...'
              : mode === 'login'
                ? 'Sign In'
                : 'Create Account'}
          </button>
        </form>

        {mode === 'login' && forgotOpen && (
          <div
            role="region"
            aria-label="Password reset"
            className="mt-5 rounded-lg border border-slate-200 bg-slate-50 p-4"
          >
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-xs font-semibold text-slate-900">Reset your password</h2>
              <button
                type="button"
                onClick={() => {
                  setForgotOpen(false);
                  setResetEmailError(null);
                  setResetSubmittedEmail(null);
                }}
                className="text-xs font-medium text-slate-500 hover:text-slate-800"
              >
                Close
              </button>
            </div>
            <p className="mb-3 text-xs text-slate-600">
              Enter your account email to preview password recovery instructions.
            </p>
            <form noValidate onSubmit={handleResetSubmit} className="space-y-3">
              <div>
                <label
                  htmlFor="reset-email"
                  className="block text-xs font-medium text-slate-700"
                >
                  Account Email
                </label>
                <input
                  id="reset-email"
                  type="email"
                  value={resetEmail}
                  onChange={(e) => {
                    setResetEmail(e.target.value);
                    if (resetEmailError) {
                      setResetEmailError(validateEmail(e.target.value));
                    }
                  }}
                  aria-invalid={Boolean(resetEmailError)}
                  aria-describedby={resetEmailError ? 'reset-email-error' : undefined}
                  placeholder="you@example.com"
                  className={`mt-1 w-full rounded-md border bg-white px-3 py-2 text-sm text-slate-900 focus:outline-none ${
                    resetEmailError
                      ? 'border-red-400 focus:border-red-500'
                      : 'border-slate-300 focus:border-orange-500'
                  }`}
                />
                {resetEmailError && (
                  <p id="reset-email-error" role="alert" className="mt-1 text-xs text-red-600">
                    {resetEmailError}
                  </p>
                )}
              </div>

              <button
                type="submit"
                className="w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-100"
              >
                Send reset instructions
              </button>
            </form>

            {resetSubmittedEmail && (
              <div
                role="status"
                className="mt-3 rounded-md border border-orange-200 bg-orange-50 p-3 text-xs text-orange-900"
              >
                <p className="font-semibold">
                  Reset notice prepared for {resetSubmittedEmail}
                </p>
                <p className="mt-1 text-orange-800">
                  Demo notice: Self-service email delivery is disabled in this MVP environment.
                  Please register a new account or contact your workspace administrator to reset
                  your credentials.
                </p>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
