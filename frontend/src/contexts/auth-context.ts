import { createContext } from 'react';
import type { AuthUser, Credentials, InvitationAuthResponse } from '../types/auth';

export interface AuthContextValue {
  user: AuthUser | null;
  isLoading: boolean;
  authError: string | null;
  login: (credentials: Credentials) => Promise<void>;
  acceptInvitation: (token: string, password?: string) => Promise<InvitationAuthResponse>;
  logout: () => void;
}

export const AuthContext = createContext<AuthContextValue | null>(null);
