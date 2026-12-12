import axios from 'axios';
import { useCallback, useEffect, useState, type ReactNode } from 'react';

import { AuthContext } from './auth-context';
import { authService } from '../services/authService';
import type { AuthUser, Credentials } from '../types/auth';

const TOKEN_STORAGE_KEY = 'aiin_access_token';

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [authError, setAuthError] = useState<string | null>(null);

  const logout = useCallback(() => {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    setUser(null);
    void authService.logout().catch(() => undefined);
  }, []);

  useEffect(() => {
    const handleExpiredAuthentication = () => {
      logout();
      setAuthError('Your session expired. Please sign in again.');
    };

    window.addEventListener('aiin:auth-expired', handleExpiredAuthentication);
    return () => {
      window.removeEventListener('aiin:auth-expired', handleExpiredAuthentication);
    };
  }, [logout]);

  useEffect(() => {
    const accessToken = localStorage.getItem(TOKEN_STORAGE_KEY);
    const restoreSession = accessToken
      ? authService.getCurrentUser()
      : authService.refresh().then((response) => {
          localStorage.setItem(TOKEN_STORAGE_KEY, response.access_token);
          return response.user;
        });

    restoreSession
      .then(setUser)
      .catch((error: unknown) => {
        if (axios.isAxiosError(error) && error.response?.status === 401) {
          localStorage.removeItem(TOKEN_STORAGE_KEY);
          return;
        }
        if (accessToken) {
          setAuthError('Unable to validate your session. Check your connection and try again.');
        }
      })
      .finally(() => setIsLoading(false));
  }, []);

  const acceptAuthResponse = (response: Awaited<ReturnType<typeof authService.login>>) => {
    localStorage.setItem(TOKEN_STORAGE_KEY, response.access_token);
    setUser(response.user);
    setAuthError(null);
  };

  const login = async (credentials: Credentials) => {
    acceptAuthResponse(await authService.login(credentials));
  };

  const acceptInvitation = async (token: string, password?: string) => {
    const response = await authService.acceptInvitation(token, password);
    acceptAuthResponse(response);
    return response;
  };

  return (
    <AuthContext.Provider
      value={{ user, isLoading, authError, login, acceptInvitation, logout }}
    >
      {children}
    </AuthContext.Provider>
  );
}
