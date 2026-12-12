import api from './api';
import type { AuthResponse, AuthUser, Credentials, InvitationAuthResponse, OrganizationSignup } from '../types/auth';

export const authService = {
  registerOrganization: async (fields: OrganizationSignup): Promise<{ email_configured: boolean }> =>
    (await api.post<{ email_configured: boolean }>('/auth/register/organization', fields)).data,

  acceptInvitation: async (token: string, password?: string): Promise<InvitationAuthResponse> =>
    (await api.post<InvitationAuthResponse>('/auth/invitations/accept', { token, password })).data,

  login: async (credentials: Credentials): Promise<AuthResponse> => {
    const response = await api.post<AuthResponse>('/auth/login', credentials);
    return response.data;
  },

  refresh: async (): Promise<AuthResponse> => {
    const response = await api.post<AuthResponse>('/auth/refresh');
    return response.data;
  },

  logout: async (): Promise<void> => {
    await api.post('/auth/logout');
  },

  getCurrentUser: async (): Promise<AuthUser> => {
    const response = await api.get<AuthUser>('/auth/me');
    return response.data;
  },
};
