import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import {
  fetchProfile,
  loginUser,
  registerUser,
  updateProfile as updateProfileApi,
  type ProfilePatchPayload,
  type RegisterPayload,
} from '../api/client';
import type { ProfilePatchResponse, UserProfile } from '../types/api';

const TOKEN_STORAGE_KEY = 'twiggy_genie_bearer_token';

interface AuthContextValue {
  token: string | null;
  user: UserProfile | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (payload: RegisterPayload) => Promise<void>;
  logout: () => void;
  refreshProfile: () => Promise<void>;
  saveProfile: (payload: ProfilePatchPayload) => Promise<ProfilePatchResponse>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => {
    try {
      return window.localStorage.getItem(TOKEN_STORAGE_KEY);
    } catch {
      return null;
    }
  });
  const [user, setUser] = useState<UserProfile | null>(null);
  const [loading, setLoading] = useState<boolean>(Boolean(token));

  const persistToken = useCallback((nextToken: string | null) => {
    setToken(nextToken);
    try {
      if (nextToken) {
        window.localStorage.setItem(TOKEN_STORAGE_KEY, nextToken);
      } else {
        window.localStorage.removeItem(TOKEN_STORAGE_KEY);
      }
    } catch {
      // ignore storage errors in restricted contexts
    }
  }, []);

  const refreshProfile = useCallback(async () => {
    if (!token) {
      setUser(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const profile = await fetchProfile(token);
      setUser(profile);
    } catch {
      persistToken(null);
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, [persistToken, token]);

  useEffect(() => {
    void refreshProfile();
  }, [refreshProfile]);

  const login = useCallback(
    async (email: string, password: string) => {
      const res = await loginUser(email, password);
      persistToken(res.token);
      setUser(res.user);
    },
    [persistToken],
  );

  const register = useCallback(
    async (payload: RegisterPayload) => {
      const res = await registerUser(payload);
      persistToken(res.token);
      setUser(res.user);
    },
    [persistToken],
  );

  const logout = useCallback(() => {
    persistToken(null);
    setUser(null);
  }, [persistToken]);

  const saveProfile = useCallback(
    async (payload: ProfilePatchPayload): Promise<ProfilePatchResponse> => {
      if (!token) {
        throw new Error('Authentication required.');
      }
      const updated = await updateProfileApi(token, payload);
      setUser(updated);
      return updated;
    },
    [token],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      token,
      user,
      loading,
      login,
      register,
      logout,
      refreshProfile,
      saveProfile,
    }),
    [loading, login, logout, refreshProfile, register, saveProfile, token, user],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
